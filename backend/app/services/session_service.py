"""会话业务。所有查询都带 user_id，保证数据隔离。"""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.db.pagination import paginate
from app.models import ChatMessage, ChatSession, User
from app.schemas.session import SessionCreate, SessionUpdate

class SessionService:
    """会话业务。所有查询都带 user_id，保证数据隔离。"""

    def __init__(self, db: AsyncSession, user: User) -> None:
        self.db = db
        self.user = user
    
    async def get(self, session_id: int) -> ChatSession:
        """获取会话"""
        
        session = await self.db.scalar(
            select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == self.user.id)
        )
        if session is None:
            # 别人的会话也返回 404，不暴露“这个 id 存在”
            raise NotFoundError("会话不存在")
        return session
    
    async def list(self, mode: str, page: int, page_size: int) -> dict:
        """分页获取会话列表"""
        
        stmt = (
            select(ChatSession)
            .where(ChatSession.user_id == self.user.id, ChatSession.mode == mode)
            .order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
        )
        return await paginate(self.db, stmt, page, page_size)
    
    async def create(self, data: SessionCreate) -> ChatSession:
        """创建会话"""
        
        session = ChatSession(user_id=self.user.id, mode=data.mode, title=data.title.strip())
        self.db.add(session)
        await self.db.commit()
        await self.db.refresh(session)
        return session
    
    async def update(self, session_id: int, data: SessionUpdate) -> ChatSession:
        """更新会话"""
        
        session = await self.get(session_id)
        # 只更新标题，其他字段不允许修改
        session.title = data.title.strip()
        await self.db.commit()
        await self.db.refresh(session)
        return session

    async def delete(self, session_id: int) -> None:
        """删除会话"""
        
        await self.get(session_id)  # 先校验归属
        # 消息由外键 ON DELETE CASCADE 自动删除
        await self.db.execute(delete(ChatSession).where(ChatSession.id == session_id))
        await self.db.commit()
        
    async def list_messages(self, session_id: int, before_id: int | None, limit: int) -> dict:
        """分页获取消息列表"""
        
        await self.get(session_id)  # 先校验归属
        stmt = select(ChatMessage).where(ChatMessage.session_id == session_id)
        if before_id:
            stmt = stmt.where(ChatMessage.id < before_id)
        # 多查 1 条，用来判断还有没有更早的消息（比再执行一次 count 便宜）
        rows = list(await self.db.scalars(stmt.order_by(ChatMessage.id.desc()).limit(limit + 1)))
        has_more = len(rows) > limit
        rows = rows[:limit]
        rows.reverse()  # 倒序查出最新的 N 条，再翻转成正序，前端直接按顺序渲染
        return {"items": rows, "has_more": has_more, "next_before_id": rows[0].id if has_more else None}
        