"""ORM 基类与通用字段 Mixin。"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Identity, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# 约束/索引命名规则：PG 的索引名在整个 schema 内唯一，统一带上表名，避免撞名
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

class Base(DeclarativeBase):
    """ORM 基类。"""
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

class IdMixin:
    """BIGINT 自增主键（SQL 标准 IDENTITY 写法）。"""
    
    # sort_order 控制建表时的列顺序：id 排最前，时间戳排最后（默认 Mixin 的列会排在子类后面）
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, sort_order=-100)
    
class TimestampMixin:
    """创建/更新时间：timestamptz，由数据库生成，避免各服务器时钟不一致。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="创建时间", sort_order=100
    )
    
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="更新时间",
        sort_order=101,
    )