"""日志：loguru 统一接管（含 uvicorn / sqlalchemy 的标准库日志），每行自动带 request_id。"""

import inspect
import logging
import sys

from loguru import logger

from app.core.config import BASE_DIR, settings
from app.core.context import get_request_id

LOG_DIR = BASE_DIR / "logs"

# 日志格式：开发环境和生产环境不同
_DEV_FORMAT = (
    "<green>{time:HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | "
    "<magenta>{extra[request_id]}</magenta> | <cyan>{name}:{line}</cyan> - <level>{message}</level>"
)

# 生产环境日志格式：带日期，方便按天切割
_FILE_FORMAT = "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {extra[request_id]} | {name}:{function}:{line} - {message}"

class InterceptHandler(logging.Handler):
    """把标准库 logging 的日志转发给 loguru（loguru 官方文档给出的写法）。"""
    
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        # 跳过 logging 模块自身的调用栈，让 loguru 显示真正打日志的位置
        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())

def _patch_request_id(record) -> None:
    """每条日志输出前自动注入当前请求的 request_id。"""
    
    record["extra"].setdefault("request_id", get_request_id())

def setup_logging() -> None:
    """初始化日志：loguru + 标准库 logging。"""
    
    # 1. loguru 自己的日志
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.remove()
    # 开发环境：输出到控制台，带颜色
    logger.configure(patcher=_patch_request_id)
    
    if settings.is_production:
        # 生产：一行一个 JSON，方便 ELK / Loki 采集和检索
        logger.add(sys.stdout, level=settings.log_level, serialize=True)
    else:
        logger.add(sys.stderr, level=settings.log_level, format=_DEV_FORMAT, colorize=True)
    
    # 文件：主日志 7 天，错误日志 30 天，按 20MB 切割并压缩
    logger.add(LOG_DIR / "app.log", level="INFO", format=_FILE_FORMAT,
            rotation="20 MB", retention="7 days", compression="zip", encoding="utf-8", enqueue=True)
    
    # 标准库 logging 的日志（uvicorn、sqlalchemy 等）也交给 loguru 处理
    logger.add(LOG_DIR / "error.log", level="ERROR", format=_FILE_FORMAT, backtrace=True,
            diagnose=not settings.is_production,  # 生产环境不打印变量值，防止泄露敏感信息
            rotation="20 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=True)

    # 接管标准库日志：uvicorn、sqlalchemy 等第三方库都用 logging 打日志
    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy.engine"):
        lg = logging.getLogger(name)
        lg.handlers = [InterceptHandler()]
        lg.propagate = False
    # 访问日志由我们自己的中间件打印（带耗时和 request_id），关掉 uvicorn 自带的
    logging.getLogger("uvicorn.access").disabled = True