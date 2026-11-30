"""用户相关的请求/响应模型。"""

import re
from datetime import datetime

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

from app.schemas.common import ORMModel
from app.services.storage import storage

# 常见弱密码黑名单（用 set 是为了 O(1) 查找）
_WEAK_PASSWORDS = {"12345678", "123456789", "password", "password1", "qwerty123", "11111111", "abc12345"}

class UserCreate(BaseModel):
    """注册请求体。"""
    
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$", description="字母、数字、下划线")
    password: str = Field(min_length=8, max_length=128)
    nickname: str | None = Field(default=None, max_length=64)
    
    @field_validator("password")
    @classmethod
    def check_strength(cls, v: str) -> str:
        if v.lower() in _WEAK_PASSWORDS:
            raise ValueError("密码过于常见")
        if not (re.search(r"[A-Za-z]", v) and re.search(r"\d", v)):
            raise ValueError("密码必须同时包含字母和数字")
        return v

    @model_validator(mode="after")
    def password_not_contain_username(self) -> "UserCreate":
        if self.username.lower() in self.password.lower():
            raise ValueError("密码不能包含用户名")
        return self

class UserUpdate(BaseModel):
    """修改个人资料的请求体。"""
    
    nickname: str | None = Field(default=None, max_length=64)

class UserOut(ORMModel):
    """返回给前端的用户信息：注意没有 password_hash。"""
    
    id: int
    username: str
    nickname: str | None
    avatar: str | None
    is_active: bool
    created_at: datetime
    avatar: str | None = Field(default=None, exclude=True)  # 数据库里存的是 object_key
    
    @computed_field
    @property
    def avatar_url(self) -> str | None:
        """把数据库里的头像 object_key 转成预签名 URL；没设置头像时返回 None。"""
        return storage.presigned_url(self.avatar) if self.avatar else None
    
