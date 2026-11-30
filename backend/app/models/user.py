"""用户表。"""

from sqlalchemy import String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = {"comment": "用户表"}
    
    username: Mapped[str] = mapped_column(String(32), unique=True, comment="登录名")
    password_hash: Mapped[str] = mapped_column(String(255), comment="密码哈希，绝不存明文")
    nickname: Mapped[str | None] = mapped_column(String(64), comment="昵称")
    avatar: Mapped[str | None] = mapped_column(String(512), comment="头像对象存储路径")
    # PG 有真正的 boolean；server_default 让已有数据在加字段时也有值
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"), comment="是否启用")
    # 默认 False：管理员只能通过运维脚本（scripts/set_admin.py）设置，注册接口无法自己成为管理员
    is_superuser: Mapped[bool] = mapped_column(default=False, server_default=text("false"), comment="是否管理员")
    
