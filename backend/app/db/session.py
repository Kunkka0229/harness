"""异步数据库引擎与会话。"""

from collections.abc import AsyncGenerator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.core.config import settings

# SQLAlchemy 异步引擎，连接池配置见 settings.py
engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,  # 常驻连接数
    max_overflow=settings.db_max_overflow,  # 高峰期额外允许的连接数
    pool_pre_ping=True,  # 取连接前先探活，自动丢弃已断开的连接
    pool_recycle=1800,  # 连接最多用 30 分钟就重建，防止被防火墙/数据库静默断开
    echo=settings.db_echo,
)

# SessionLocal 是一个异步上下文管理器，使用 async with 时会自动创建和关闭 Session。
SessionLocal = async_sessionmaker(
    engine,
    expire_on_commit=False,  # 异步模式必须关：否则 commit 后访问属性会触发隐式 IO 而报错
    autoflush=False,
)

# FastAPI 依赖注入：每个请求一个 Session，请求结束自动关闭（连接还回池里）。
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖：每个请求一个 Session，请求结束自动关闭（连接还回池里）。"""
    async with SessionLocal() as session:
        yield session