"""清理类定时任务。"""

import asyncio

from app.services.cleanup_service import cleanup_expired_resources
from app.worker.celery_app import celery_app
from app.worker.db import task_session

async def _run() -> dict[str, int]:
    """任务的异步主体：打开 worker 专用会话后调用清理 service。"""
    
    async with task_session() as db:
        return await cleanup_expired_resources(db)

@celery_app.task(name="cleanup.expired_resources")
def expired_resources() -> dict[str, int]:
    """Celery 任务是同步函数：用 asyncio.run 执行异步逻辑。返回值会存入 result backend。"""
    # 每次调用都新建并关闭一个事件循环，所以 _run 里必须用 task_session 而不是全局 engine
    return asyncio.run(_run())
