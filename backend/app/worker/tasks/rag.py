"""RAG 入库任务。"""

import asyncio

import openai
from loguru import logger

from app.rag.pipeline import ingest_resource
from app.worker.celery_app import celery_app
from app.worker.db import task_session

# 只有“临时性”错误才值得重试：网络抖动、限流、超时。解析失败重试多少次都没用
RETRYABLE = (openai.APIConnectionError, openai.APITimeoutError, openai.RateLimitError, openai.InternalServerError)

async def _run(resource_id: int) -> int:
    """在任务专用的数据库会话里执行入库流水线。"""
    
    async with task_session() as db:
        return await ingest_resource(db, resource_id)

@celery_app.task(
    # 显式命名：不依赖模块路径，task_routes 里的 "rag.*" 就是按这个名字匹配的
    name="rag.ingest_resource",
    autoretry_for=RETRYABLE,  # 只有抛出这些异常才自动重试，其他异常直接标记任务失败
    retry_backoff=True,  # 指数退避：1s, 2s, 4s ...
    retry_backoff_max=60,  # 退避间隔上限（秒）
    retry_jitter=True,  # 加入随机抖动，避免大量任务在同一时刻重试
    max_retries=3,  # 最多重试 3 次（总共最多执行 4 次）
)
def ingest_resource_task(resource_id: int) -> int:
    """Celery 任务入口（在 worker 进程中执行）：参数只传 id，worker 自己去库里查最新数据。"""
    
    # Celery 任务函数是同步的，用 asyncio.run 为每次任务新建事件循环来跑异步代码
    return asyncio.run(_run(resource_id))

def enqueue_ingest(resource_id: int) -> None:
    """投递入库任务。单独封装成函数：测试中可以替换成不连接 Redis 的版本。"""

    # delay() 只是把任务消息推进 Redis 队列就返回，不等待执行结果
    ingest_resource_task.delay(resource_id)
    logger.info("已投递入库任务 resource={}", resource_id)
    