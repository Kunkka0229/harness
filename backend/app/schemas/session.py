"""会话与消息模型。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel

# 会话模式：学习 / 面试 / 笔记
SessionMode = Literal["study", "interview", "note"]

class SessionCreate(BaseModel):
    """创建会话的请求体。"""
    
    mode: SessionMode
    title: str = Field(default="新对话", min_length=1, max_length=255)

class SessionUpdate(BaseModel):
    """更新会话的请求体。"""
    
    title: str = Field(min_length=1, max_length=255)

class SessionOut(ORMModel):
    """会话的响应体。"""
    
    id: int # 主键
    mode: str # 会话模式：学习 / 面试 / 笔记
    title: str # 会话标题，一般取第一条消息的前几十个字
    created_at: datetime # 创建时间
    updated_at: datetime # 更新时间
    
class MessageOut(ORMModel):
    """消息的响应体。"""
    
    id: int # 主键
    role: str # 消息角色：user / assistant / system
    content: str # 消息内容
    attachments: list[dict] # 附件列表
    status: int # 消息状态
    meta: dict # 元数据
    created_at: datetime # 创建时间

class MessageCursorPage(BaseModel):
    """游标分页结果：items 按时间正序，next_before_id 用于加载更早的消息。"""

    items: list[MessageOut] # 当前页消息列表，按时间正序排列
    has_more: bool # 是否还有更早的消息
    next_before_id: int | None # 下一页的游标：取 items 里最早消息的 id，传给 before_id 参数即可加载更早的消息
