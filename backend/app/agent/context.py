"""组装系统提示词：模板管理(11) + 用户画像(12) + 知识库检索(14)。"""

from dataclasses import dataclass, field

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.agents import AGENTS, MODE_AGENT
from app.agent.prompt_render import profile_variables, render_template, wrap_user_data
from app.agent.prompts import DEFAULT_SYSTEM_PROMPTS
from app.core.redis import redis_client
from app.models import ChatSession, User
from app.rag import retriever
from app.services.profile_service import ProfileService
from app.services.prompt_service import PromptService

@dataclass
class PromptBundle:
    """build_system_prompt 的返回值：系统提示词 + 引用来源列表。"""

    system: str
    # 可变默认值必须用 default_factory，否则所有实例会共享同一个列表
    sources: list[dict] = field(default_factory=list)  # 引用来源，回传给前端展示

def _format_knowledge(hits: list[retriever.Hit]) -> str:
    """把命中片段格式化成带编号的 <knowledge> 块，并附上引用规则说明。"""
    
    # 编号从 1 开始，和 sources 里的 index 对应，模型回答里的 [1] 前端才能对上来源
    blocks = "\n".join(f"[{i}] 来源：{h.file_name}\n{h.content}" for i, h in enumerate(hits, start=1))
    return (
        f"<knowledge>\n{blocks}\n</knowledge>\n"
        "请优先依据 <knowledge> 中的资料回答，引用时用 [编号] 标注来源；资料中没有的内容要如实说明，不要编造。"
    )

async def _retrieve(db: AsyncSession, user: User, query: str, resource_ids: list[int]) -> list[retriever.Hit]:
    """检索失败（如 Embedding 服务不可用）时降级为不使用知识库，不影响正常对话。"""
    
    try:
        # SAVEPOINT：检索中途出错只回滚这一小段。
        # 不能用 db.rollback()：它会让会话里所有 ORM 对象（包括刚写入的消息）失效，
        # 之后再访问 ai_msg.id 会触发隐式查询，在异步模式下直接报错
        async with db.begin_nested():
            if not await retriever.has_knowledge(db, user.id):
                return []
            # 空列表转成 None：表示“不限定文件”，在全部知识库中检索
            return await retriever.search(db, user.id, query, top_k=5, resource_ids=resource_ids or None)
    # 故意捕获所有异常：检索只是锦上添花，任何错误都不能让整个对话失败
    except Exception:
        logger.exception("知识库检索失败，降级为无知识库对话")
        return []

async def build_system_prompt(
    db: AsyncSession, 
    user: User, 
    session: ChatSession, 
    user_input: str, 
    resource_ids: list[int] | None = None
) -> PromptBundle:
    """按“模板 → 用户画像 → 知识库”的顺序拼出系统提示词；ChatService.prepare 调用。"""
    
    agent = MODE_AGENT.get(session.mode, "study_tutor")  # 会话模式 → 智能体，未知模式回退到学习导师
    # 这里没有走依赖注入，直接用全局 redis_client：本函数在业务层被调用，拿不到 request
    template = await PromptService(db, redis_client).render(agent, AGENTS[agent]["scene"])
    # 数据库里没有配置模板时，回退到代码内置的默认提示词
    template = template or DEFAULT_SYSTEM_PROMPTS.get(session.mode, DEFAULT_SYSTEM_PROMPTS["study"])

    variables = profile_variables(await ProfileService(db, user).get())
    parts = [render_template(template, variables), wrap_user_data(variables)]

    # 用本轮用户输入作为检索词；指定了附件时只在这些文件里检索
    hits = await _retrieve(db, user, user_input, resource_ids or [])
    if hits:
        parts.append(_format_knowledge(hits))
    
    # 只回传元数据（不含片段全文），减小 SSE 事件和 meta 字段的体积
    sources = [
        {
            "index": i, 
            "file_name": h.file_name, 
            "resource_id": h.resource_id, 
            "score": h.score
        }
        for i, h in enumerate(hits, start=1)
    ]
    return PromptBundle(system="\n\n".join(parts), sources=sources)

