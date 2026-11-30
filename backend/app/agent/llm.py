"""模型层：只负责“创建模型实例”，不关心提示词和业务。"""

from functools import lru_cache

from langchain_openai import ChatOpenAI

from app.core.config import settings
from app.core.exceptions import ServiceUnavailableError
from app.core.tracing import get_langfuse_handler

@lru_cache(maxsize=8)
def get_chat_model(model: str | None = None, temperature: float | None = None) -> ChatOpenAI:
    """按 (model, temperature) 缓存实例：复用底层 HTTP 连接池，避免每次请求都重新建连。"""
    
    # 抛异常不会被 lru_cache 缓存，所以配置好 Key 后下次调用就能正常创建
    if not settings.llm_api_key:
        raise ServiceUnavailableError("未配置大模型 API Key", error="LLM_NOT_CONFIGURED")

    handler = get_langfuse_handler()
    
    # ChatOpenAI 只是“按 OpenAI 协议发请求”的客户端，base_url 指向谁就调用谁家的模型
    return ChatOpenAI(
        model=model or settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        # 用 is None 判断而不是 or：temperature=0 是合法值，用 or 会被当成“没传”
        temperature=settings.llm_temperature if temperature is None else temperature,
        max_tokens=settings.llm_max_tokens,
        timeout=settings.llm_timeout,
        max_retries=2,  # 网络抖动、429 限流时自动重试（指数退避）
        stream_usage=True,  # 流式输出时也返回 token 用量，Langfuse 才能统计到流式调用的消耗
        callbacks=[handler] if handler else None,  # 所有通过这个实例的调用都会上报 Langfuse
    )
    