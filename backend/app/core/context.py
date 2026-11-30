"""请求级上下文：用 ContextVar 在同一个请求的所有协程间共享 request_id。"""

from contextvars import ContextVar

# 默认值 "-"：不在请求里（如启动日志、后台任务）时显示为 -
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

def get_request_id() -> str:
    return request_id_ctx.get()
