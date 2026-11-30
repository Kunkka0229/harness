"""过期资源清理：先删数据库记录，事务提交后再删对象存储里的文件。"""

from datetime import UTC, datetime

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Resource
from app.services.storage import storage

async def cleanup_expired_resources(db: AsyncSession, batch_size: int = 200) -> dict[str, int]:
    """分批删除已过期的资源记录及其对象存储文件；Celery 定时任务和测试都会调用。返回删除/失败计数。"""
    
    deleted = failed = 0
    # 循环分批处理，直到没有过期数据；每批一个短事务，行锁持有时间短
    while True:
        rows = list(
            await db.scalars(
                select(Resource)
                # expire_at 为 NULL 表示永久保留；用带时区的 UTC 时间和 timestamptz 比较，避免差 8 小时
                .where(Resource.expire_at.is_not(None), Resource.expire_at <= datetime.now(UTC))
                .order_by(Resource.id)
                .limit(batch_size)
                # 多个 worker 同时清理时，各自跳过别人已经锁住的行
                .with_for_update(skip_locked=True)
            )
        )
        
        if not rows:
            break
        
        # commit 前先记下对象 key，后面删文件要用
        keys = [r.object_key for r in rows]
        for r in rows:
            await db.delete(r)
        await db.commit()  # 提交后行锁释放
        
        for key in keys:
            # 单个文件删除失败不影响其他文件：记日志计数后继续（最多留下孤儿文件）
            try:
                await storage.remove(key)
                deleted += 1
            except Exception:
                failed += 1
                logger.exception("删除对象失败: {}", key)
        
        # 这一批不满，说明已经没有更多过期数据，省掉一次空查询
        if len(rows) < batch_size:
            break
        
    logger.info("过期资源清理完成 deleted={} failed={}", deleted, failed)
    return {"deleted": deleted, "failed": failed}
        