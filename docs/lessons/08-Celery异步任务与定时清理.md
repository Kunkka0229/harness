# 第 08 课：Celery 异步任务队列 + 定时清理过期文件

> 预计用时：75 分钟

---

## 🎯 本课目标

- 理解什么时候需要任务队列
- 用 **Celery + Redis** 搭建 worker（执行任务）和 beat（定时调度）
- 实现“每天凌晨 3 点清理过期文件”的定时任务
- 学会 PG 的 `FOR UPDATE SKIP LOCKED`：多个 worker 并发处理时不会重复执行

---

## 📖 概念

### 1. 为什么需要任务队列？

| 场景 | 放在接口里同步做的问题 |
|---|---|
| 上传简历后解析 + 向量化（第 13 课） | 一份 PDF 要处理 10~60 秒，HTTP 请求会超时 |
| 每天凌晨清理过期文件 | 接口不会自己定时触发 |
| 发邮件、发短信 | 第三方服务很慢或者失败时需要重试 |

```
FastAPI ──投递任务──→ Redis（消息队列）──→ Celery Worker（可部署多台）
                                  ↑
Celery Beat（定时器）──到点投递任务──┘
```

> 为什么不用 FastAPI 自带的 `BackgroundTasks`？它在 Web 进程里运行：服务一重启任务就丢了，不能重试，不能单独扩容，也不能定时执行。

### 2. Celery 是同步框架，怎么调用我们的异步代码？

Celery 的任务函数是同步的。在任务里用 `asyncio.run(协程)` 执行异步代码：每次都会**新建一个事件循环**。

⚠️ 坑：`app/db/session.py` 里的全局 engine，其连接池绑定在**创建连接时的事件循环**上。第二个任务新建了事件循环，再复用旧连接就会报错。解决办法：**worker 中每个任务使用独立的、不带连接池的 engine**。

### 3. `FOR UPDATE SKIP LOCKED`

```sql
SELECT * FROM resources WHERE expire_at <= now() LIMIT 100 FOR UPDATE SKIP LOCKED;
```

- `FOR UPDATE`：锁住查出来的行
- `SKIP LOCKED`：**跳过**已被其他事务锁住的行，而不是等待

两个 worker 同时执行清理任务，会各自拿到不同的行，既不会重复删除，也不会互相阻塞。这是 PG 实现“数据库队列”的经典写法。

---

## 🛠 动手步骤

### 第 1 步：安装 Celery

```bash
uv add celery
```

### 第 2 步：配置

在 `app/core/config.py` 的 `Settings` 类中，对象存储那一段**之后**追加：

```python
    # ---------- Celery ----------
    celery_broker_url: str = "redis://127.0.0.1:6379/1"  # 和缓存用不同的库，互不影响
    # 任务返回值存放的位置，同样单独用一个 Redis 库
    celery_result_backend: str = "redis://127.0.0.1:6379/2"
    # 下面的时区决定 beat 里 crontab 按哪个时区的钟点触发
    timezone: str = "Asia/Shanghai"
```

### 第 3 步：清理业务（写成 service，方便测试和复用）

**📄 app/services/cleanup_service.py**

```python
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
```

| 代码 | 讲解 |
|---|---|
| 分批处理 | 一次性查出 10 万行会占满内存，也会让事务时间过长 |
| `.with_for_update(skip_locked=True)` | SQLAlchemy 中 `FOR UPDATE SKIP LOCKED` 的写法 |
| 先 commit 再删文件 | 和第 07 课的原则一样：宁可留下孤儿文件，也不留坏记录 |

### 第 4 步：Celery 应用

```bash
mkdir -p app/worker/tasks && touch app/worker/__init__.py app/worker/tasks/__init__.py
```

**📄 app/worker/celery_app.py**

```python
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
    include=["app.worker.tasks.cleanup"],  # 启动时导入这些模块，注册其中的任务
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
)

# 定时任务表（由 beat 进程负责按时投递）
celery_app.conf.beat_schedule = {
    "cleanup-expired-resources": {
        "task": "cleanup.expired_resources",  # 对应 @celery_app.task(name=...) 里的任务名
        "schedule": crontab(hour=3, minute=0),  # 每天 03:00（按上面的 timezone）
    },
}
```

| 配置 | 讲解 |
|---|---|
| `include` | 告诉 worker 去哪些模块找任务 |
| `task_acks_late` | 默认是“取到任务就确认”，worker 崩溃时任务就丢了；改成执行完再确认，代价是任务可能被执行两次，所以**任务必须是幂等的** |
| `worker_prefetch_multiplier=1` | 默认会预取 4 个任务，对 RAG 解析这种长任务不友好 |
| `crontab(hour=3, minute=0)` | 和 Linux crontab 语义一样 |

### 第 5 步：worker 专用的数据库会话

**📄 app/worker/db.py**

```python
"""worker 专用的数据库会话：每个任务一个独立的、无连接池的 engine。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings


@asynccontextmanager
async def task_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Celery 任务里每次 asyncio.run 都是新的事件循环，
    而连接池里的连接绑定在旧循环上 → 用 NullPool（不缓存连接），任务结束就 dispose。
    """
    # NullPool：每次用完连接就真正关闭，不留到下一个事件循环里复用
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        # async_sessionmaker(...) 得到工厂，紧跟的 () 立即创建一个 Session
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session
    finally:
        # 无论任务成功还是失败都释放 engine，防止连接泄漏
        await engine.dispose()
```

### 第 6 步：任务

**📄 app/worker/tasks/cleanup.py**

```python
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
```

> 显式给任务起名 `name="cleanup.expired_resources"`：默认名字是模块路径，以后挪动文件位置时，队列里积压的旧任务就找不到对应的函数了。

### 第 7 步：运行

开三个终端（都在 `backend/` 目录下）：

```bash
# 终端 1：worker（macOS 上推荐 --pool=solo 或 threads，默认的 prefork 与部分库存在兼容问题）
uv run celery -A app.worker.celery_app worker -l info --pool=solo

# 终端 2：beat（定时调度器；生产环境只能运行一个实例，否则会重复投递）
uv run celery -A app.worker.celery_app beat -l info

# 终端 3：手动投递一次任务，看看效果
uv run python -c "
from app.worker.tasks.cleanup import expired_resources
r = expired_resources.delay()
print('task id:', r.id)
print('result:', r.get(timeout=30))
"
```

在 worker 的终端里能看到 `Task cleanup.expired_resources[...] succeeded`。

> 💡 生产环境可以加上 Flower（`uv add flower` 后执行 `celery -A app.worker.celery_app flower`）在网页上监控任务。

### 第 8 步：测试

测试直接调用 service 函数，不需要启动 Celery：

**📄 tests/test_cleanup.py**

```python
"""过期清理测试。"""

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import update

from app.db.session import SessionLocal
from app.models import Resource
from app.services.cleanup_service import cleanup_expired_resources
from app.services.storage import storage


async def test_cleanup_expired(auth_client: AsyncClient) -> None:
    """上传一个长期文件和一个临时文件，把临时文件改成已过期后清理：只删掉过期的那个。"""
    # 测试环境的桶可能还不存在，先确保创建好
    await storage.ensure_bucket()
    keep = (await auth_client.post("/api/v1/files", files={"file": ("keep.txt", b"keep")})).json()["data"]["file"]
    gone = (await auth_client.post(
        "/api/v1/files", files={"file": ("gone.txt", b"gone")}, data={"retention": "temporary"}
    )).json()["data"]["file"]

    async with SessionLocal() as db:
        # 把 gone 的过期时间改到过去
        await db.execute(
            update(Resource).where(Resource.id == gone["id"]).values(expire_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()
        # 直接调用 service，不经过 Celery，测试更快也更稳定
        result = await cleanup_expired_resources(db)

    # 只有 gone 过期，所以恰好删除 1 个、失败 0 个
    assert result == {"deleted": 1, "failed": 0}
    assert (await auth_client.get(f"/api/v1/files/{gone['id']}")).status_code == 404
    assert (await auth_client.get(f"/api/v1/files/{keep['id']}")).status_code == 200
```

---

## ✅ 验收标准

1. `uv run pytest -v` 全部通过
2. 启动 worker，上传一个 `retention=temporary` 的文件，在 psql 中把它的 `expire_at` 改到过去，手动投递任务后：worker 日志显示 `deleted=1`，RustFS 控制台中对应的对象也消失了
3. 查看 Redis 中的队列：`docker exec -it harness-redis redis-cli -n 1 keys "*"`
4. 临时把 beat 的 crontab 改成 `crontab(minute="*")`（每分钟执行），观察 beat 每分钟投递一次，验证完再改回来

---

## 🤔 思考题

1. 设置 `task_acks_late=True` 后，任务可能被执行两次。清理任务执行两次会出问题吗？什么样的任务执行两次会出问题？
2. 部署了两个 beat 实例会怎样？
3. 第 06 课的思考题：删除会话时如何清理附件文件？结合本课，你会怎么设计？
