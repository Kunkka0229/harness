"""对话请求模型。"""

from pydantic import BaseModel, Field

class ChatRequest(BaseModel):
    """对话请求体。"""
    
    # max_length 限制单条输入长度：防止用户一次贴几十万字把 token 费用打爆
    content: str = Field(min_length=1, max_length=8000, description="用户输入")
    attachment_ids: list[int] = Field(default_factory=list, max_length=5, description="附件资源 ID（第 14 课使用）")
    