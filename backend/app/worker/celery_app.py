"""Celery 应用：worker 和 beat 都从这里启动。"""

from celery import Celery
from celery.schedules import crontab

from app.core.config import settings
from app.core.logging import setup_logging

setup_logging()  # worker 进程也使用统一的 loguru 日志

celery_app = Celery(
    "harness",  # 应用名，会作为自动生成任务名的前缀
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    # worker 启动时导入这些模块来注册任务；新增任务模块（这里的 rag）必须加进来，否则 worker 不认识
    include=["app.worker.tasks.cleanup", "app.worker.tasks.rag"],
)

celery_app.conf.update(
    timezone=settings.timezone,
    enable_utc=True,  # 内部时间统一按 UTC 处理，crontab 再按 timezone 换算成本地钟点
    # 只用 JSON 序列化：pickle 反序列化不可信消息可执行任意代码，有安全风险
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    result_expires=3600,  # 任务结果保留 1 小时
    task_acks_late=True,  # 任务执行完才确认：worker 中途崩溃时任务会被重新投递
    task_reject_on_worker_lost=True,  # 配合 acks_late：worker 进程被杀时把任务退回队列，而不是标记失败
    worker_prefetch_multiplier=1,  # 每个 worker 一次只预取 1 个任务，长任务不会被积压在某一个 worker 上
    broker_connection_retry_on_startup=True,  # 启动时 Redis 还没就绪就自动重试连接，而不是直接退出
    # 不同z类型的任务走不同的队列：RAG 任务又慢又吃 CPU，不能堵住清理这类轻量任务
    task_routes={"rag.*": {"queue": "rag"}},
)

# 定时任务表（由 beat 进程负责按时投递）
celery_app.conf.beat_schedule = {
    "cleanup-expired-resources": {
        "task": "cleanup.expired_resources",  # 对应 @celery_app.task(name=...) 里的任务名
        "schedule": crontab(hour=3, minute=0),  # 每天 03:00（按上面的 timezone）
    },
}
