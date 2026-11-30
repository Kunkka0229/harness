"""统一响应结构。"""

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")

class ApiResponse(BaseModel, Generic[T]):
    """成功响应：{"code": 0, "message": "ok", "data": ...}"""

    code: int = 0
    message: str = "ok"
    data: T | None = None
    
class ErrorResponse(BaseModel):
    """失败响应。"""

    code: int
    error: str
    message: str
    request_id: str
    details: Any = None
    
class PageResult(BaseModel, Generic[T]):
    """分页结果（第 06 课用）。"""

    items: list[T]
    total: int
    page: int
    page_size: int


class ORMModel(BaseModel):
    """可以直接从 ORM 对象构造的响应模型基类：Model.model_validate(orm_obj)。"""

    model_config = ConfigDict(from_attributes=True)


def ok(data: Any = None, message: str = "ok") -> dict[str, Any]:
    """路由里 return ok(data)。返回 dict，由 response_model=ApiResponse[X] 负责校验和序列化。"""
    
    return {"code": 0, "message": message, "data": data}