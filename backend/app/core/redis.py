"""全局 Redis 客户端（异步）。客户端内部自带连接池，整个进程共用一个实例。"""

from redis.asyncio import Redis

from app.core.config import settings

# decode_responses=True：读出来的是 str 而不是 bytes
redis_client: Redis = Redis.from_url(settings.redis_url, decode_responses=True)

async def get_redis() -> Redis:
    """FastAPI 依赖。写成函数而不是直接 import，测试时可以用 dependency_overrides 替换。"""
    return redis_client