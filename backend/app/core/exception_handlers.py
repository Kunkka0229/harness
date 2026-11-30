"""全局异常处理器：把各类异常统一转换成 ErrorResponse。"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from loguru import logger
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import get_request_id
from app.core.exceptions import AppError

_VALIDATION_MESSAGES = {
    "missing": "必填",
    "string_too_short": "长度太短",
    "string_too_long": "长度太长",
    "int_parsing": "必须是整数",
    "greater_than": "必须大于限定值",
    "greater_than_equal": "必须大于等于限定值",
    "less_than_equal": "必须小于等于限定值",
    "json_invalid": "JSON 格式错误",
    "value_error": "格式不正确",
}

_HTTP_ERRORS = {
    400: "BAD_REQUEST", 
    401: "UNAUTHORIZED", 
    403: "FORBIDDEN", 
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED", 
    413: "PAYLOAD_TOO_LARGE", 
    429: "TOO_MANY_REQUESTS"
}

def _resp(status: int, error: str, message: str, details: Any = None) -> JSONResponse:
    """构造统一的错误响应。"""
    
    body = {
        "code": status, 
        "error": error, 
        "message": message, 
        "request_id": get_request_id(), 
        "details": details
    }
    return JSONResponse(status_code=status, content=body)

def register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常处理器。"""
    
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        # 业务异常是“预期内”的（如用户名重复），记 WARNING，不需要堆栈
        logger.warning("业务异常 {} {}: {}", exc.status_code, exc.error, exc.message)
        return _resp(exc.status_code, exc.error, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # 请求参数校验失败，记 WARNING，不需要堆栈
        errors = []
        for e in exc.errors():
            # 自定义校验器 raise ValueError("中文提示") 时，原始异常在 ctx["error"] 里，优先用它
            custom = e.get("ctx", {}).get("error")
            errors.append({
                # loc 形如 ("body", "username")，去掉 body/query 前缀
                "field": ".".join(str(x) for x in e["loc"][1:]) or str(e["loc"][0]),
                "message": str(custom) if custom else _VALIDATION_MESSAGES.get(e["type"], e["msg"]),
                "type": e["type"],
            })
            
        logger.warning("参数校验失败: {}", errors)
        return _resp(422, "VALIDATION_ERROR", "请求参数校验失败", errors)
    
    # 注册 Starlette 的 HTTPException：路由不存在(404)、方法不允许(405) 也会被统一格式
    @app.exception_handler(StarletteHTTPException)
    async def handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _resp(exc.status_code, _HTTP_ERRORS.get(exc.status_code, "HTTP_ERROR"), str(exc.detail))
    
    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # 真正的 bug：记录完整堆栈，但不把内部细节返回给前端
        logger.opt(exception=exc).error("未处理异常: {}", type(exc).__name__)
        return _resp(500, "INTERNAL_ERROR", "系统开小差了，请稍后再试")