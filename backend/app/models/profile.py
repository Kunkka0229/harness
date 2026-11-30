"""用户画像（与 users 一对一）。"""

from sqlalchemy import BigInteger, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

class UserProfile(IdMixin, TimestampMixin, Base):
    """用户求职画像：每个用户最多一行，对话时注入到系统提示词的变量里。"""
    
    __tablename__ = "user_profiles"
    __table_args__ = {"comment": "用户画像"}
    
    # unique=True 保证一对一，同时也是 upsert 中 ON CONFLICT 的冲突目标
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    target_job: Mapped[str | None] = mapped_column(String(64), comment="目标岗位")
    years_experience: Mapped[str | None] = mapped_column(String(32), comment="工作年限")
    target_level: Mapped[str | None] = mapped_column(String(32), comment="目标级别：初级/中级/高级")
    # 标签列表直接存 JSONB 数组：不需要单独建标签表，读出来就是 Python list
    target_skills: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    weak_topics: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    