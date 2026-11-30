"""worker 专用的数据库会话：每个任务一个独立的、无连接池的 engine。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

@asynccontextmanager
async def task_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Celery 任务里每次 asyncio.run 都是新的事件循环，
    而连接池里的连接绑定在旧循环上 → 用 NullPool（不缓存连接），任务结束就 dispose。
    """
    
    # NullPool：每次用完连接就真正关闭，不留到下一个事件循环里复用
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        # async_sessionmaker(...) 得到工厂，紧跟的 () 立即创建一个 Session
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session
    finally:
        # 无论任务成功还是失败都释放 engine，防止连接泄漏
        await engine.dispose()
        