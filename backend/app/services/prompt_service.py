"""提示词模板：版本管理 + Redis 旁路缓存。"""

import json

from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.models import PromptTemplate, User
from app.schemas.prompt import PromptCreate

CACHE_TTL = 3600  # 有数据：1 小时
EMPTY_TTL = 60  # 空结果：1 分钟（防缓存穿透，又不至于新建模板后很久才生效）
_EMPTY = "__EMPTY__"  # 空结果的占位值：和“缓存里没有这个 key”（get 返回 None）区分开

def _cache_key(agent_name: str | None, scene: str) -> str:
    """生成缓存 key，如 prompt:active:interview_host:interview；公共模板的 agent_name 用 __common__ 代替。"""
    
    # 冒号分隔是 Redis key 的命名惯例，redis-cli 和可视化工具会按冒号分组显示
    return f"prompt:active:{agent_name or '__common__'}:{scene}"

class PromptService:
    """提示词模板服务：读走 Redis 缓存（对话时调用），写操作管理版本并删除缓存（管理后台调用）。"""
    
    def __init__(self, db: AsyncSession, redis: Redis) -> None:
        """传入请求级的 db 会话和全局 Redis 客户端。"""
        self.db = db
        self.redis = redis
    
    # ==================== 读（对话时调用，走缓存） ====================
    async def get_active_content(self, agent_name: str | None, scene: str) -> str | None:
        """Cache-Aside 读取某个 (agent, scene) 当前生效模板的正文；没有生效模板返回 None。"""
        
        key = _cache_key(agent_name, scene)
        cached = await self.redis.get(key)
        # 用 is not None 判断：命中的可能是 _EMPTY 占位值，这时也算命中，直接返回 None，不再查库
        if cached is not None:
            return None if cached == _EMPTY else json.loads(cached)["content"]

        tpl = await self.db.scalar(
            select(PromptTemplate).where(
                PromptTemplate.agent_name.is_(None) if agent_name is None else PromptTemplate.agent_name == agent_name,
                PromptTemplate.scene == scene,
                PromptTemplate.is_active,  # 布尔列直接作为条件，等价于 WHERE is_active
            )
        )
        
        if tpl is None:
            # 缓存空结果（防穿透）；ex 是过期秒数，相当于 SET key value EX 60
            await self.redis.set(key, _EMPTY, ex=EMPTY_TTL)
            return None
        # 除正文外顺带缓存 id 和 version：排查问题时能直接看出线上用的是哪个版本
        await self.redis.set(key, json.dumps({"id": tpl.id, "version": tpl.version, "content": tpl.content}), ex=CACHE_TTL)
        return tpl.content
    
    async def render(self, agent_name: str, scene: str) -> str | None:
        """公共模板（通用规则）+ 私有模板（角色指令）。私有模板不存在时返回 None，由调用方兜底。"""
        
        private = await self.get_active_content(agent_name, scene)
        if private is None:
            return None
        
        common = await self.get_active_content(None, scene)
        # 公共规则在前、角色指令在后，中间用 Markdown 分隔线隔开，方便模型区分两部分
        return f"{common}\n\n---\n\n{private}" if common else private
    
    # ==================== 写（管理后台调用） ====================
    async def list_versions(self, agent_name: str | None, scene: str) -> list[PromptTemplate]:
        """列出某个 (agent, scene) 的全部版本，新版本在前。管理后台直接查库，不走缓存。"""
        
        stmt = select(PromptTemplate).where(
            PromptTemplate.agent_name.is_(None) if agent_name is None else PromptTemplate.agent_name == agent_name,
            PromptTemplate.scene == scene,
        )
        
        return list(await self.db.scalars(stmt.order_by(PromptTemplate.version.desc())))
    
    async def create(self, data: PromptCreate, operator: User) -> PromptTemplate:
        """新建一个版本（版本号 = 当前最大版本号 + 1），可选立即激活。operator 记为创建人。"""
        
        # 先查最大版本号再 +1：两个管理员同时创建会算出同一个版本号，由 (agent, scene, version) 唯一约束兜底
        max_version = await self.db.scalar(
            select(func.max(PromptTemplate.version)).where(
                PromptTemplate.agent_name.is_(None) if data.agent_name is None else PromptTemplate.agent_name == data.agent_name,
                PromptTemplate.scene == data.scene,
            )
        )
        tpl = PromptTemplate(
            agent_name=data.agent_name, 
            scene=data.scene, 
            version=(max_version or 0) + 1,
            content=data.content, 
            variables=data.variables, 
            description=data.description,
            created_by=operator.id,
        )
        self.db.add(tpl)
        try:
            await self.db.flush()  # 拿到 id，同时让唯一约束尽早检查
        except IntegrityError:
            await self.db.rollback()
            # from None：不把底层 IntegrityError 链到异常上，日志更干净，也避免把 SQL 细节带给前端
            raise ConflictError("版本号冲突，请重试", error="PROMPT_VERSION_CONFLICT") from None

        if data.activate:
            await self._activate(tpl)
        await self.db.commit()
        await self.db.refresh(tpl)
        return tpl
    
    async def activate(self, template_id: int) -> PromptTemplate:
        """发布 / 回滚：都是“让某个版本生效”。"""
        
        tpl = await self.db.get(PromptTemplate, template_id)  # db.get：按主键查询的快捷写法
        if tpl is None:
            raise NotFoundError("模板不存在")
        await self._activate(tpl)
        await self.db.commit()
        await self.db.refresh(tpl)
        return tpl
    
    async def _activate(self, tpl: PromptTemplate) -> None:
        """在当前事务中把 tpl 设为生效版本（不提交，由调用方 commit），并删除对应缓存。"""
        
        # 同一个事务里：先把当前生效的版本置为 false，再激活目标版本。
        # 顺序反了会违反部分唯一索引 —— 数据库在帮我们兜底
        await self.db.execute(
            update(PromptTemplate)
            .where(
                PromptTemplate.agent_name.is_(None) if tpl.agent_name is None else PromptTemplate.agent_name == tpl.agent_name,
                PromptTemplate.scene == tpl.scene,
                PromptTemplate.is_active,
                PromptTemplate.id != tpl.id,
            )
            .values(is_active=False)
        )
        
        tpl.is_active = True
        # 立即 flush：让部分唯一索引现在就检查，有冲突在这里报错，而不是拖到 commit
        await self.db.flush()
        await self.redis.delete(_cache_key(tpl.agent_name, tpl.scene))  # 写操作：删除缓存
        
