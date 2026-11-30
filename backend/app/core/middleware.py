"""请求上下文中间件（纯 ASGI 实现）：生成 request_id、打印访问日志、回写响应头。"""

import time
import uuid

from loguru import logger
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.context import request_id_ctx

REQUEST_ID_HEADER = "x-request-id"

class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
    
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # websocket / lifespan 直接放行
            await self.app(scope, receive, send)
            return
        
        # 上游网关（Nginx/网关）传了就沿用，实现跨服务追踪；没有就自己生成
        headers = dict(scope["headers"])
        request_id = headers.get(REQUEST_ID_HEADER.encode(), b"").decode() or uuid.uuid4().hex
        token = request_id_ctx.set(request_id)
        # 记录请求开始时间，方便计算耗时
        start = time.perf_counter()
        status_code = 500
        
        async def send_wrapper(message: Message) -> None:
            # 回写响应头：x-request-id
            nonlocal status_code
            # 只在响应开始时回写，避免重复写入
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message.setdefault("headers", [])
                message["headers"].append((REQUEST_ID_HEADER.encode(), request_id.encode()))
            await send(message)
            
        try:
            # 继续处理请求
            await self.app(scope, receive, send_wrapper)
        finally:
            # 打印访问日志：请求方法、路径、状态码、耗时
            cost_ms = (time.perf_counter() - start) * 1000
            logger.info("{} {} -> {} ({:.1f}ms)", scope["method"], scope["path"], status_code, cost_ms)
            # 清理 request_id_ctx，避免内存泄漏
            request_id_ctx.reset(token)