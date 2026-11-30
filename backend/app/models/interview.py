"""模拟面试记录。图的完整运行状态在 LangGraph 的 checkpoint 表里，这里存业务层需要查询和展示的数据。"""

from sqlalchemy import BigInteger, ForeignKey, SmallInteger, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

class Interview(IdMixin, TimestampMixin, Base):
    """一场模拟面试的业务记录：前端查询进度、展示问答和报告都读这张表。"""
    
    __tablename__ = "interviews"
    __table_args__ = {"comment": "模拟面试"}
    
    # ondelete="CASCADE"：删用户或删会话时，数据库自动删掉对应的面试记录
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    # 业务表与 LangGraph checkpoint 表之间的关联键：用它找回图的运行状态
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, comment="LangGraph 线程 ID")
    status: Mapped[str] = mapped_column(String(16), default="ongoing", comment="ongoing / finished")
    num_questions: Mapped[int] = mapped_column(SmallInteger)  # 计划出几道题（1~10），SmallInteger 足够
    current_question: Mapped[str | None] = mapped_column(Text)  # 正在等待回答的问题，结束后置空
    # default 是 Python 端插入时的默认值，server_default 是写进表结构的数据库默认值，两者都设更稳妥
    qa: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    report: Mapped[dict | None] = mapped_column(JSONB)  # 面试结束后才有的最终报告
    