"""LangGraph 状态持久化到 PostgreSQL（使用 psycopg 连接池）。"""

from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import settings

@asynccontextmanager
async def postgres_checkpointer() -> AsyncGenerator[AsyncPostgresSaver, None]:
    """创建基于 PG 的 checkpointer，在 lifespan 里用 async with 包住整个应用运行期，退出时关闭连接池。"""
    
    # SQLAlchemy 的连接串带有 +asyncpg 驱动标记，psycopg 需要的是标准 postgresql:// 格式
    conninfo = settings.database_url.replace("+asyncpg", "")
    async with AsyncConnectionPool(
        conninfo=conninfo,
        max_size=10,  # 这个池是独立于 SQLAlchemy 连接池的，计算 PG 总连接数时别忘了它
        # 这三个参数是 LangGraph 官方文档要求的
        # autocommit：每次写 checkpoint 立即生效；prepare_threshold=0：关闭预编译语句，兼容 PgBouncer 等连接池
        # row_factory=dict_row：查询结果按列名返回 dict，LangGraph 内部按列名取值
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        # open=False：构造时不立即建连，交给 async with 在事件循环中打开
        # （psycopg_pool 已弃用“在构造函数里打开异步连接池”，显式传 open=True 会发出弃用警告）
        open=False,
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()  # 首次运行时自动创建 checkpoint 相关的表（幂等）
        yield saver
        