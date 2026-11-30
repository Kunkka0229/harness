"""文本向量化：调用 OpenAI 兼容的 Embedding 接口（默认阿里百炼 text-embedding-v4）。"""

from openai import AsyncOpenAI

from app.core.config import settings

BATCH_SIZE = 10  # 百炼 text-embedding-v4 单次最多 10 条

# 客户端懒加载：第一次用到时才创建，避免 import 时就读配置、建连接池（测试中替换掉 embed_texts 时完全不会创建）
_client: AsyncOpenAI | None = None

def _get_client() -> AsyncOpenAI:
    """获取（必要时创建）全局复用的 Embedding 客户端，复用底层 HTTP 连接池。"""

    global _client
    if _client is None:
        _client = AsyncOpenAI(
            # `or`：配置为空字符串时回退到大模型的 Key / 地址，同一家厂商只需配一套
            api_key=settings.embedding_api_key or settings.llm_api_key,
            base_url=settings.embedding_base_url or settings.llm_base_url,
            timeout=30,  # 单次请求超时（秒）
            max_retries=2,  # SDK 内置重试：连接错误、429、5xx 会自动退避重试
        )
    return _client

async def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量向量化：按 BATCH_SIZE 分批调用接口，返回顺序与输入 texts 一一对应。入库流水线调用。"""
    
    # 收集所有切片的向量：外层 list 每个元素对应一个切片，内层 list[float] 就是这个切片的向量（1024 个浮点数）
    # 例：texts = ["熟悉 FastAPI", "了解 Redis"] → vectors = [[0.12, -0.03, ...], [0.08, 0.41, ...]]
    # 按批次依次 extend 进来，所以 vectors[i] 始终对应 texts[i]，入库时靠下标把文本和向量配对
    vectors: list[list[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        resp = await _get_client().embeddings.create(
            model=settings.embedding_model,
            input=texts[i : i + BATCH_SIZE],  # 切片越界不会报错，最后一批不足 10 条也没问题
            dimensions=settings.embedding_dims,  # 让模型输出指定维度，必须和数据库列维度一致
            encoding_format="float",  # 要浮点数组；默认可能返回 base64 编码
        )
        # 按 index 排序，保证向量和输入文本一一对应
        vectors.extend(item.embedding for item in sorted(resp.data, key=lambda d: d.index))
    return vectors

async def embed_query(text: str) -> list[float]:
    """把单条检索问题转成向量（第 14 课检索时调用）。"""
    
    return (await embed_texts([text]))[0]
