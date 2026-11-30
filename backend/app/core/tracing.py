"""Langfuse 链路追踪：配置了 Key 才启用，否则返回 None（不影响任何功能）。"""

from functools import lru_cache

from langfuse import Langfuse
from langfuse.langchain import CallbackHandler

from app.core.config import settings

# lru_cache(maxsize=1)：整个进程只初始化一次 Langfuse 客户端（相当于惰性单例）
@lru_cache(maxsize=1)
def get_langfuse_handler() -> CallbackHandler | None:
    """返回 LangChain 回调处理器，挂到模型上后每次调用都会自动上报；未配置 Key 时返回 None。"""
    
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return None
    
    # Langfuse SDK 默认只读 os.environ；我们的配置在 pydantic-settings 里，所以显式初始化客户端
    Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        base_url=settings.langfuse_base_url,
        environment=settings.app_env,  # 在 Langfuse 中按环境筛选
    )
    
    # 传 public_key：让回调处理器找到上面按这个 Key 初始化的客户端
    return CallbackHandler(public_key=settings.langfuse_public_key)
    