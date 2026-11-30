"""提示词模板（版本化）。"""

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

# IdMixin 提供自增主键 id；TimestampMixin 提供 created_at / updated_at
class PromptTemplate(IdMixin, TimestampMixin, Base):
    """提示词模板：每次修改都插入新行（version + 1），旧版本保留，用于回滚和追溯。"""

    __tablename__ = "prompt_templates"
    # __table_args__：表级配置（约束、索引、表注释），元组形式时最后一项可以是 dict 选项
    __table_args__ = (
        # 同一 (agent, scene) 下版本号唯一；并发创建同一版本号时由它兜底
        # nulls_not_distinct（PG15+）：让公共模板（agent_name 为 NULL）之间也参与唯一判断，默认 NULL ≠ NULL 会漏判
        UniqueConstraint("agent_name", "scene", "version", postgresql_nulls_not_distinct=True),
        # ★ 部分唯一索引：同一 (agent, scene) 最多一个生效版本
        Index(
            "uq_prompt_templates_active",  # 索引名：激活/切换版本冲突时，报错信息里会出现这个名字
            "agent_name",
            "scene",
            unique=True,  # 唯一索引：被索引的行里 (agent_name, scene) 不能重复
            postgresql_where=text("is_active"),  # 生成 WHERE is_active：只有生效的行进入索引
            postgresql_nulls_not_distinct=True,  # 同上：公共模板也只能有一个生效版本
        ),
        {"comment": "提示词模板（版本化）"},  # 表注释，写进数据库，在 DBeaver 等工具里能看到
    )

    # 定位一组模板的两个维度：(agent_name, scene)；同一组下面有多个 version
    agent_name: Mapped[str | None] = mapped_column(String(64), comment="智能体名；NULL 表示该场景的公共模板")
    scene: Mapped[str] = mapped_column(String(64), comment="业务场景")
    version: Mapped[int] = mapped_column(Integer)  # 同一 (agent, scene) 下从 1 开始递增
    content: Mapped[str] = mapped_column(Text, comment="模板正文，可包含 {变量} 占位符")  # Text：不限长度，提示词可能很长
    # 模板里用到的变量名列表，如 ["target_job"]；default=list 传函数而不是 []，避免所有实例共享同一个列表
    # server_default：直接写 SQL 插入（不经过 ORM）时，数据库也会填 []
    variables: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    description: Mapped[str | None] = mapped_column(String(255), comment="版本说明")  # 如“语气更温和”，方便回滚时挑版本
    # default 是 ORM 插入时的默认值，server_default 是数据库层面的默认值，两边保持一致
    is_active: Mapped[bool] = mapped_column(default=False, server_default=text("false"))  # 新版本默认不生效，需显式激活
    # 创建人（管理员）；用户被删时置 NULL 而不是连带删除模板：模板是共享资产，不该跟着人走
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
