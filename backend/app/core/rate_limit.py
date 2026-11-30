"""基于 Redis 的固定窗口限流，作为 FastAPI 依赖使用。

固定窗口：把时间切成等长的格子（如每 60 秒一格），每格每个 IP 一个计数器，超过上限就拒绝。
优点是实现简单、Redis 只占一个 key；缺点是窗口交界处可能瞬间放过 2 倍请求（59 秒打 5 次 + 61 秒再打 5 次）。
对登录、注册防暴力破解足够用；要更平滑可换滑动窗口或令牌桶。
"""

import time

from fastapi import Request
from redis.asyncio import Redis

from app.core.exceptions import TooManyRequestsError

class RateLimiter:
    """用法：dependencies=[Depends(RateLimiter(times=5, seconds=60, scope="login"))]

    “可调用的类”：__init__ 在定义路由时执行一次，存好配置；
    __call__ 在每次请求时由 FastAPI 调用，真正做限流检查。
    """

    def __init__(self, times: int, seconds: int, scope: str) -> None:
        self.times = times  # 单位时间内允许的最大请求次数
        self.seconds = seconds  # 单位时间（秒），也就是一个窗口的长度
        self.scope = scope  # 限流场景名，如 "login"、"register"：写进 key，不同接口各算各的，互不影响

    # __call__ 让实例可以像函数一样被调用：limiter(request) 等价于 limiter.__call__(request)
    # Depends 需要的是“可调用对象”，所以 Depends(RateLimiter(...)) 每次请求都会执行这里
    # 参数 request: Request 同样由 FastAPI 自动注入
    async def __call__(self, request: Request) -> None:
        # 部署在 Nginx 后面时，需要 uvicorn --proxy-headers 才能拿到真实 IP
        ip = request.client.host if request.client else "unknown"
        now = int(time.time())
        window = now // self.seconds  # 当前处于第几个窗口（整除：同一窗口内的请求算出的值相同）
        # 窗口编号写进 key：进入下一个窗口自动换新 key，计数从 0 开始，不需要手动清零
        key = f"ratelimit:{self.scope}:{ip}:{window}"

        redis: Redis = request.app.state.redis  # lifespan 启动时创建、挂在 app.state 上的连接

        # pipeline(transaction=True)：两条命令打包成 MULTI/EXEC 一次发送，原子执行
        # INCR：key 不存在时视为 0 再加 1，返回加完后的值；EXPIRE：给 key 设过期时间，窗口结束后自动删除
        # 不能拆成两次调用：INCR 成功后进程崩溃，EXPIRE 没执行，这个 key 就永远留在 Redis 里
        async with redis.pipeline(transaction=True) as pipe:
            count, _ = await pipe.incr(key).expire(key, self.seconds).execute()  # 返回两条命令各自的结果

        if count > self.times:
            # 距离当前窗口结束还有几秒，前端可据此显示“请 N 秒后重试”
            retry_after = self.seconds - now % self.seconds
            raise TooManyRequestsError(details={"retry_after": retry_after})
        # 没超限：什么都不返回，FastAPI 继续执行路由函数
