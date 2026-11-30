"""Alembic 运行环境（异步版）：数据库地址读项目配置，表结构读 ORM 模型。"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

import app.models  # noqa: F401  导入所有模型，让表注册到 Base.metadata
from app.core.config import settings
from app.db.base import Base

# alembic.ini 对应的配置对象
config = context.config
# configparser 会把 % 当作插值符号，密码里有 % 时需要转义成 %%
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

# 按 alembic.ini 里的 [loggers] 配置初始化日志
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# autogenerate 拿它和数据库现状做对比，算出需要的迁移
target_metadata = Base.metadata

# 不归 Alembic 管理的表：LangGraph checkpointer 自己建表、自己迁移
EXCLUDED_TABLES = {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    """Alembic 对比数据库时的过滤钩子：返回 False 的对象会被完全忽略（不建、不删、不改）。"""
    if type_ == "table":
        return name not in EXCLUDED_TABLES
    # 表下面的索引、列、约束也要一起排除，否则仍会生成删除索引之类的迁移
    if type_ in ("index", "column", "unique_constraint", "foreign_key_constraint"):
        return parent_names.get("table_name") not in EXCLUDED_TABLES
    return True  # schema 等其他类型照常处理


def run_migrations_offline() -> None:
    """离线模式：不连数据库，只输出 SQL（alembic upgrade head --sql），给 DBA 审核用。"""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,  # 把参数直接渲染进 SQL 文本，输出的脚本可以直接执行
        compare_type=True,  # 检测列类型变化（如 String(32) → String(64)）
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """在线模式下真正执行迁移；Alembic 的 API 是同步的，由 run_sync 在同步上下文中调用。"""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_name=include_name,  # 在线模式也要排除，autogenerate 走的就是这里
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """创建异步引擎并连接数据库，把同步的迁移逻辑交给 run_sync 执行。"""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,  # 迁移是一次性任务，不需要连接池，用完即关
    )
    async with connectable.connect() as connection:
        # run_sync：在异步连接上以同步方式运行回调，桥接 Alembic 的同步 API
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """在线模式：连接真实数据库执行迁移（alembic upgrade head 默认走这里）。"""
    asyncio.run(run_async_migrations())


# alembic 命令加载本文件时直接执行：根据是否带 --sql 选择离线或在线模式
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()