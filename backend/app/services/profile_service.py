"""用户画像业务。"""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User, UserProfile
from app.schemas.profile import ProfileIn

class ProfileService:
    """用户画像服务，所有操作都限定在当前用户名下。"""
    
    def __init__(self, db: AsyncSession, user: User) -> None:
        """传入请求级 db 会话和当前登录用户。"""
        self.db = db
        self.user = user
        
    async def get(self) -> UserProfile | None:
        """查当前用户的画像；还没填过时返回 None（不是 404，前端据此显示空表单）。"""
        
        return await self.db.scalar(select(UserProfile).where(UserProfile.user_id == self.user.id))

    async def upsert(self, data: ProfileIn) -> UserProfile:
        """保存画像：不存在则插入，已存在则整体更新，一条 SQL 完成，并发提交也不会插出两行。"""
        
        values = data.model_dump()  # Pydantic 模型 → dict，键名与表字段一一对应
        stmt = (
            insert(UserProfile)  # 注意是 postgresql 方言的 insert，才有 on_conflict_do_update
            .values(user_id=self.user.id, **values)
            .on_conflict_do_update(
                index_elements=[UserProfile.user_id],  # 冲突目标：user_id 唯一约束
                set_={**values, "updated_at": func.now()},  # 不含 user_id：冲突行的 user_id 本来就相同
            )
            .returning(UserProfile)  # PG 的 RETURNING：一次往返就拿回最新的整行数据
        )
        # 带 returning(实体) 的语句用 scalar 执行，直接得到一个 UserProfile 对象
        profile = await self.db.scalar(stmt)
        await self.db.commit()
        return profile
    