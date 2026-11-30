"""开发环境启动脚本：uv run python run.py"""

import uvicorn  # ASGI 服务器，真正负责监听端口

from app.core.config import settings

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",  # 用字符串指定，reload 模式下子进程才能重新 import
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
    )