"""业务异常体系：业务层只管 raise，怎么变成 HTTP 响应交给全局处理器。

用法：
    raise NotFoundError("用户不存在")
    raise ConflictError("用户名已被占用", error="USERNAME_TAKEN")
    raise UnauthorizedError(error="TOKEN_EXPIRED")   # 不传 message 则用 default_message

全局处理器（exception_handlers.py）捕获后统一转成：
    HTTP {status_code}  {"code": status_code, "error": error, "message": message, "request_id": ..., "details": details}
"""

from typing import Any

class AppError(Exception):
    """所有业务异常的基类。子类只需要改 status_code 和 error 两个类属性。"""

    # ---- 类属性：作为每种异常的默认值，子类覆盖即可 ----
    status_code: int = 400            # 返回的 HTTP 状态码
    error: str = "BAD_REQUEST"        # 机器可读的错误码，前端用它做分支判断（比 message 稳定）
    default_message: str = "请求错误"  # 没传 message 时给用户看的提示

    # * 之后的参数只能用关键字传：error=...、details=...，避免位置参数传错
    def __init__(self, message: str | None = None, *, error: str | None = None, details: Any = None) -> None:
        self.message = message or self.default_message  # 优先用调用方传的提示，否则用默认提示
        if error:
            self.error = error  # 允许针对具体场景覆盖错误码，如 TOKEN_EXPIRED
        self.details = details  # 附加信息（如字段错误列表），原样放进响应体
        super().__init__(self.message)  # 交给 Exception 保存，str(e) 和日志里才能看到 message

# ---- 常用子类：一行写完三个类属性（元组解包赋值） ----

class BadRequestError(AppError):
    """400：参数合法但业务上不接受，如旧密码错误、文件类型不支持。"""
    status_code, error, default_message = 400, "BAD_REQUEST", "请求参数错误"


class UnauthorizedError(AppError):
    """401：没登录或令牌无效/过期，前端收到后应跳登录页或刷新令牌。"""
    status_code, error, default_message = 401, "UNAUTHORIZED", "未登录或登录已过期"


class ForbiddenError(AppError):
    """403：已登录但没权限，如账号被禁用。"""
    status_code, error, default_message = 403, "FORBIDDEN", "没有权限"


class NotFoundError(AppError):
    """404：资源不存在。访问别人的资源也返回它，不暴露资源是否存在（防越权探测）。"""
    status_code, error, default_message = 404, "NOT_FOUND", "资源不存在"


class ConflictError(AppError):
    """409：和现有数据冲突，如用户名已被占用。"""
    status_code, error, default_message = 409, "CONFLICT", "资源冲突"


class PayloadTooLargeError(AppError):
    """413：上传文件或请求内容超过大小限制。"""
    status_code, error, default_message = 413, "PAYLOAD_TOO_LARGE", "内容过大"


class TooManyRequestsError(AppError):
    """429：触发限流，前端应提示稍后重试。"""
    status_code, error, default_message = 429, "TOO_MANY_REQUESTS", "请求过于频繁，请稍后再试"


class ServiceUnavailableError(AppError):
    """503：依赖的外部服务（数据库、Redis、大模型等）暂时不可用。"""
    status_code, error, default_message = 503, "SERVICE_UNAVAILABLE", "依赖服务不可用，请稍后再试"
