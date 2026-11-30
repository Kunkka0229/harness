"""会话与消息。

关系：users 1 ── N chat_sessions 1 ── N chat_messages
id / created_at / updated_at 来自 IdMixin、TimestampMixin，这里只写各表自己的字段。
Mapped[int] / Mapped[str] 不带 "| None" → 列为 NOT NULL；带 "| None" 才允许为空。
"""

from sqlalchemy import BigInteger, ForeignKey, Index, SmallInteger, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

class ChatSession(IdMixin, TimestampMixin, Base):
    """会话：一次学习 / 面试 / 笔记对话，消息列表的容器。"""

    __tablename__ = "chat_sessions"
    # 表级配置：多列索引、约束只能写在这里；最后一个元素是 dict，放表选项（如表注释）
    __table_args__ = (
        # 会话列表的查询条件：user_id + mode，按 updated_at 倒序。复合索引的列顺序要和查询一致
        # 第一个参数 None：不手动起名，由 NAMING_CONVENTION 生成 ix_chat_sessions_user_id_mode_updated_at
        # 第一列是 user_id，同时充当外键索引（PG 不会自动给外键建索引），级联删除时不用全表扫描
        Index(None, "user_id", "mode", "updated_at"),
        {"comment": "会话"},
    )

    # ondelete="CASCADE"：删除用户时，由数据库自动删除他的所有会话
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    # 用短字符串而不是数字枚举：数据库里一眼能看懂；comment 会写进数据库的列注释
    mode: Mapped[str] = mapped_column(String(16), comment="study 学习 / interview 面试 / note 笔记")
    title: Mapped[str] = mapped_column(String(255))  # 会话标题，一般取第一条消息的前几十个字

class ChatMessage(IdMixin, TimestampMixin, Base):
    """消息：一行一条，按 id 递增即为对话顺序。"""

    __tablename__ = "chat_messages"
    __table_args__ = (
        # 游标分页：WHERE session_id=? AND id<? ORDER BY id DESC
        # 用 id 而不是 created_at 排序：id 自增且唯一，同一毫秒的两条消息也不会顺序错乱
        # 第一列 session_id 同时充当外键索引，删除会话时级联删除消息走索引
        Index(None, "session_id", "id"),
        {"comment": "消息：一行一条，role 区分用户/助手"},
    )

    # 删除会话时，数据库自动删除会话下的所有消息
    session_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat_sessions.id", ondelete="CASCADE"))
    # 冗余字段（反范式）：通过 session 也能查到用户，冗余一份是为了权限校验、按用户统计时不用联表
    # 一致性靠 service 层保证：创建消息时一律取 session.user_id，绝不信任前端传入
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    # 和大模型的消息角色一一对应，组装历史对话时可直接映射成 HumanMessage / AIMessage / SystemMessage
    role: Mapped[str] = mapped_column(String(16), comment="user / assistant / system")
    # MySQL 的 MEDIUMTEXT（16MB）在 PG 中直接用 TEXT：没有长度上限，性能和 VARCHAR 相同
    # default 是 Python 端插入时的默认值；server_default 写进表结构（DDL），直接写 SQL 插入时也生效
    content: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 附件：[{"type": "file", "resource_id": 1, "name": "简历.pdf"}]
    # default=list 传的是函数而不是 []：每次插入都调用 list() 生成新列表，避免所有行共用同一个可变对象
    # server_default 要写成 SQL 表达式，所以用 text() 包一层，'[]'::jsonb 表示把字符串转成 jsonb 类型
    attachments: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    # 状态：0 完成 / 1 生成中 / 2 失败（第 10 课流式输出时使用）
    # SmallInteger 占 2 字节，存几个状态值足够；server_default 是 SQL 字面量，所以写字符串 "0"
    status: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    # 元数据：模型名、token 用量、耗时……结构不固定，用 JSONB
    # 不能叫 metadata：它是 Base 上的保留属性（存放所有表结构），重名会直接报错
    meta: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
