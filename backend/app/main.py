"""FastAPI 应用入口：应用工厂 + 生命周期管理。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from app.agent.checkpointer import postgres_checkpointer
from app.agent.interview.graph import set_checkpointer
from app.api.router import api_router
from app.api.routes import health
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import redis_client
from app.db.session import engine
from app.services.storage import storage

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # ---- 启动时 ----
    app.state.redis = redis_client
    # 启动时就建好 bucket：存储配置错了（密钥、地址）会立刻启动失败，而不是等第一次上传才报错
    await storage.ensure_bucket()            # ← 新增
    # yield 放在 async with 里面：整个应用运行期间连接池保持打开，应用关闭时自动关闭
    async with postgres_checkpointer() as saver:
        set_checkpointer(saver)  # 面试图使用 PG 持久化状态
        logger.info("应用启动: env={}", settings.app_env)
        yield
    # ---- 关闭时：释放连接池，避免数据库上残留连接 ----
    await redis_client.aclose()
    await engine.dispose()
    logger.info("应用已关闭")
    
def create_app() -> FastAPI:
    """创建 FastAPI 应用。"""
    setup_logging()
    
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        # 生产环境关闭接口文档，避免暴露接口清单
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
    )
    app.state.redis = redis_client  # 测试中不触发 lifespan 时也能拿到
    
     # 中间件：后添加的在外层。RequestContext 放最外层，保证 CORS 预检请求也有 request_id
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list, # 允许跨域的域名列表，生产环境请配置为前端域名
        allow_credentials=True, # 允许携带 Cookie
        allow_methods=["*"], # 允许的请求方法，* 表示允许所有
        allow_headers=["*"], # 允许的请求头，* 表示允许所有
        expose_headers=["x-request-id"],
    )
    
    # 中间件：请求上下文（request_id）、访问日志、回写响应头
    app.add_middleware(RequestContextMiddleware)
    # 注册全局异常处理器，必须在路由注册之前
    register_exception_handlers(app)
    
    app.include_router(health.router)  # 健康检查不带版本前缀：/health/live
    app.include_router(api_router, prefix=settings.api_prefix)  # 业务接口：/api/v1/...
    return app

app = create_app()