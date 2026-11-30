# 第 05 课：登录鉴权 — JWT 双令牌、令牌轮换与吊销、Redis 限流

> 预计用时：90 分钟（本课是整个后端的安全基石，值得多花时间）

---

## 🎯 本课目标

- `POST /auth/login`：登录，返回 access_token + refresh_token
- `POST /auth/refresh`：用 refresh_token 换一对新令牌（**旧的立即作废**）
- `POST /auth/logout`：登出，让当前令牌立即失效
- `GET/PATCH /users/me`：需要登录才能访问的接口
- 基于 Redis 的接口限流（登录接口每个 IP 每分钟最多 5 次）

---

## 📖 概念

### 1. 为什么要两个令牌？

| | access_token | refresh_token |
|---|---|---|
| 用途 | 每次请求都放在 `Authorization: Bearer xxx` 中 | 只用来换新令牌 |
| 有效期 | **短**（30 分钟） | **长**（7 天） |
| 泄露后的风险 | 最多被利用 30 分钟 | 风险大，所以要能吊销 |

用户的感受是 7 天内不用重新登录，而被盗用的 access_token 最多只能用 30 分钟。

### 2. JWT 本身是“无状态”的，怎么让它提前失效？

JWT 签发后，在过期之前服务端无法收回。企业的标准做法是**借助 Redis 补上“状态”**：

```
登录    → 签发 refresh(jti=R1)，Redis 写入 auth:refresh:R1（TTL 7 天）
刷新    → GETDEL auth:refresh:R1 → 存在就签发新的一对(R2)，不存在就拒绝
            ↑ 原子操作“取出并删除”：同一个 refresh 只能用一次 = 令牌轮换
登出    → 删除 auth:refresh:Rx；access 的 jti 加入黑名单 auth:blacklist:A1（TTL = 剩余有效期）
鉴权    → 校验签名 + 检查黑名单
```

**令牌轮换的价值**：攻击者偷到了 refresh token，攻击者和真实用户谁后刷新，谁就会失败，异常能被及时发现。

### 3. 固定窗口限流

```
key = ratelimit:login:{IP}:{当前分钟序号}
INCR key → 返回当前计数；EXPIRE key 60
计数 > 5 → 429
```

用 Redis 而不是进程内存：服务部署多个实例时，所有实例共享同一份计数。

---

## 🛠 动手步骤

### 第 1 步：加 Redis 服务

**📄 docker-compose.yml**

```yaml
name: harness

services:
  postgres:
    image: pgvector/pgvector:pg17
    container_name: harness-postgres
    environment:
      POSTGRES_USER: harness
      POSTGRES_PASSWORD: harness
      POSTGRES_DB: harness
    ports:
      - "5433:5432" # 本机 5433 → 容器 5432，避开 langfuse 占用的 5432
    volumes:
      - pgdata:/var/lib/postgresql/data
    restart: unless-stopped

  redis:
    image: redis:7
    container_name: harness-redis
    command: ["redis-server", "--appendonly", "yes"] # 开启 AOF 持久化，重启后 refresh token 不丢
    ports:
      - "6379:6379"
    volumes:
      - redisdata:/data
    restart: unless-stopped

volumes:
  pgdata:
  redisdata:
```

```bash
# 只启动 redis 这一个服务（postgres 之前已经在跑）
docker compose up -d redis
docker exec -it harness-redis redis-cli ping    # PONG
# redis：官方 Python 客户端（自带 asyncio 版本）；pyjwt：签发/校验 JWT
uv add redis pyjwt
```

### 第 2 步：配置

**📄 app/core/config.py**

```python
"""应用配置：按 APP_ENV 分层读取 .env 文件，再被系统环境变量覆盖。"""

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录（app 的上一级），保证无论从哪里启动都能找到 .env
BASE_DIR = Path(__file__).resolve().parents[2]
APP_ENV = os.getenv("APP_ENV", "development")


class Settings(BaseSettings):
    """全局配置：字段名不区分大小写地对应环境变量（如 redis_url ← REDIS_URL）。"""

    model_config = SettingsConfigDict(
        # 后面的文件覆盖前面的；系统环境变量优先级最高
        env_file=(BASE_DIR / ".env", BASE_DIR / f".env.{APP_ENV}"),
        env_file_encoding="utf-8",
        extra="ignore",  # .env 里有本类没声明的键时忽略，不报错
    )

    # ---------- 基础 ----------
    app_name: str = "AI 面试学习助手"
    app_env: str = APP_ENV
    debug: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173"  # 逗号分隔
    api_prefix: str = "/api/v1"

    # ---------- 数据库 ----------
    database_url: str  # 必填，没配置启动即报错
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False  # True 会打印每条 SQL，调试时很有用

    # ---------- Redis ----------
    # 格式 redis://主机:端口/库号，末尾数字是逻辑库编号（0~15），测试用 15 号库隔离
    redis_url: str = "redis://127.0.0.1:6379/0"

    # ---------- JWT ----------
    jwt_secret: str  # 必填，生产环境至少 32 位随机字符串
    jwt_algorithm: str = "HS256"  # 对称签名：签发和校验用同一个密钥
    access_token_expire_minutes: int = 30  # 单位：分钟
    # refresh 有效期，单位：天
    refresh_token_expire_days: int = 7

    @property
    def cors_origin_list(self) -> list[str]:
        """把逗号分隔的字符串拆成列表，给 CORSMiddleware 用。"""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        """是否生产环境：生产环境会关闭 /docs 等调试功能。"""
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    """进程内单例：第一次调用时加载，之后复用。"""
    return Settings()


settings = get_settings()
```

在 `.env` 中追加（密钥用 `openssl rand -hex 32` 生成）：

```dotenv
REDIS_URL=redis://127.0.0.1:6379/0
JWT_SECRET=把这里换成openssl生成的64位十六进制串
```

在 `.env.testing` 中追加（测试使用 Redis 的 15 号库，和开发数据隔离）：

```dotenv
REDIS_URL=redis://127.0.0.1:6379/15
JWT_SECRET=test-secret-not-for-production-0123456789
```

### 第 3 步：Redis 客户端

**📄 app/core/redis.py**

```python
"""全局 Redis 客户端（异步）。客户端内部自带连接池，整个进程共用一个实例。"""

from redis.asyncio import Redis

from app.core.config import settings

# decode_responses=True：读出来的是 str 而不是 bytes
redis_client: Redis = Redis.from_url(settings.redis_url, decode_responses=True)


async def get_redis() -> Redis:
    """FastAPI 依赖。写成函数而不是直接 import，测试时可以用 dependency_overrides 替换。"""
    return redis_client
```

### 第 4 步：JWT 工具

**📄 app/core/security.py**

```python
"""安全相关工具：密码哈希 + JWT。"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi.concurrency import run_in_threadpool
from pwdlib import PasswordHash

from app.core.config import settings
from app.core.exceptions import UnauthorizedError

# ==================== 密码 ====================
# recommended() = Argon2id + 推荐参数
_password_hash = PasswordHash.recommended()
# 用户不存在时也做一次哈希校验，让“用户不存在”和“密码错误”耗时一致，防止通过响应时间探测用户名
DUMMY_HASH = _password_hash.hash("dummy-password-for-timing-attack")


async def hash_password(password: str) -> str:
    """把明文密码哈希成 Argon2 字符串，注册/改密码时调用。"""
    # Argon2 是 CPU 密集型计算，放到线程池执行，不阻塞事件循环
    return await run_in_threadpool(_password_hash.hash, password)


async def verify_password(password: str, hashed: str) -> bool:
    """校验明文密码和哈希是否匹配，登录时调用。"""
    # 哈希串里自带盐和参数，verify 会按同样参数重算后比较
    return await run_in_threadpool(_password_hash.verify, password, hashed)


# ==================== JWT ====================
# 写进 payload["type"]，用来区分两种令牌，防止混用
TOKEN_ACCESS = "access"
TOKEN_REFRESH = "refresh"


def _create_token(user_id: int, token_type: str, expires: timedelta) -> tuple[str, str]:
    """签发令牌，返回 (token, jti)。"""
    now = datetime.now(UTC)
    jti = uuid.uuid4().hex  # 令牌唯一 ID：吊销、轮换都靠它
    payload = {
        "sub": str(user_id),  # JWT 规范要求 sub 是字符串
        "type": token_type,
        "jti": jti,
        "iat": now,  # 签发时间（issued at）
        "exp": now + expires,  # 过期时间；pyjwt 会把 datetime 自动转成时间戳秒数
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), jti


def create_access_token(user_id: int) -> tuple[str, str]:
    """签发短期 access_token（默认 30 分钟），每次请求放在 Authorization 头里。"""
    return _create_token(user_id, TOKEN_ACCESS, timedelta(minutes=settings.access_token_expire_minutes))


def create_refresh_token(user_id: int) -> tuple[str, str]:
    """签发长期 refresh_token（默认 7 天），只用来换新令牌。"""
    return _create_token(user_id, TOKEN_REFRESH, timedelta(days=settings.refresh_token_expire_days))


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    """校验签名、过期时间和令牌类型；失败时抛出带具体错误码的 401。"""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],  # 必须显式指定，防止 alg=none 攻击
            options={"require": ["exp", "sub", "jti", "type"]},  # 缺任何一个字段都视为无效令牌
        )
    # ExpiredSignatureError 是 InvalidTokenError 的子类，必须写在前面，否则会被后者先捕获
    # from None：不把 pyjwt 的原始异常链带进日志/响应
    except jwt.ExpiredSignatureError:
        raise UnauthorizedError("登录已过期", error="TOKEN_EXPIRED") from None
    except jwt.InvalidTokenError:
        raise UnauthorizedError("令牌无效", error="TOKEN_INVALID") from None
    if payload["type"] != expected_type:
        # 防止拿 refresh token 当 access token 用
        raise UnauthorizedError("令牌类型错误", error="TOKEN_INVALID")
    return payload
```

| 代码 | 讲解 |
|---|---|
| `DUMMY_HASH` | **时序攻击防护**：用户不存在时如果直接返回，响应只要 1ms；存在时校验密码要 50ms。攻击者对比耗时就能知道哪些用户名已被注册 |
| `jti` | JWT ID。Redis 里存的是 jti，不是整个 token |
| `algorithms=[...]` | 必须指定。历史上有漏洞是攻击者把 header 改成 `alg: none` 来绕过签名校验 |
| `TOKEN_EXPIRED` 和 `TOKEN_INVALID` 分开 | 前端收到 `TOKEN_EXPIRED` 就自动刷新；收到 `TOKEN_INVALID` 就直接跳登录页 |

### 第 5 步：Schema

**📄 app/schemas/auth.py**

```python
"""认证相关模型。"""

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    """POST /auth/login 的请求体。"""

    # 只限制长度不校验强度；max_length 防止超长密码拖慢 Argon2 哈希
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    """POST /auth/refresh 的请求体。"""

    refresh_token: str


class LogoutRequest(BaseModel):
    """POST /auth/logout 的请求体；refresh_token 可选，带上就一起吊销。"""

    refresh_token: str | None = None


class TokenPair(BaseModel):
    """登录/刷新成功后返回给前端的一对令牌。"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # OAuth2 约定的类型名，前端拼成 "Bearer <token>"
    expires_in: int  # access_token 有效秒数，前端可以据此提前刷新
```

> 登录时**不要**套用注册时的强度校验：老用户的密码可能是在规则变严之前设置的。

### 第 6 步：AuthService

**📄 app/services/auth_service.py**

```python
"""认证业务：登录、刷新（令牌轮换）、登出（吊销）。"""

import time

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import (
    DUMMY_HASH,
    TOKEN_REFRESH,
    create_access_token,
    create_refresh_token,
    decode_token,
    verify_password,
)
from app.schemas.auth import TokenPair
from app.services.user_service import UserService


# Redis key 统一用 “业务:用途:id” 的冒号分层命名，方便 redis-cli 里按前缀查看和排查
def refresh_key(jti: str) -> str:
    """有效 refresh 令牌的 key，值是 user_id；key 存在 = 这个 refresh 还能用。"""
    return f"auth:refresh:{jti}"


def blacklist_key(jti: str) -> str:
    """已登出 access 令牌的黑名单 key；key 存在 = 这个 access 已被吊销。"""
    return f"auth:blacklist:{jti}"


class AuthService:
    """认证业务服务，由路由函数按请求创建，依赖数据库会话和 Redis。"""

    def __init__(self, db: AsyncSession, redis: Redis) -> None:
        """注入依赖，不在这里做任何 IO。"""
        self.db = db
        self.redis = redis

    async def login(self, username: str, password: str) -> TokenPair:
        """校验用户名密码，成功后签发一对令牌。"""
        user = await UserService(self.db).get_by_username(username)
        if user is None:
            await verify_password(password, DUMMY_HASH)  # 耗时对齐，防时序攻击
            raise UnauthorizedError("用户名或密码错误", error="BAD_CREDENTIALS")
        # 用户不存在和密码错误返回完全相同的提示，不给攻击者区分的机会
        if not await verify_password(password, user.password_hash):
            raise UnauthorizedError("用户名或密码错误", error="BAD_CREDENTIALS")
        # 先校验密码再判断禁用：没有密码的人无法得知某账号是否被禁用
        if not user.is_active:
            raise ForbiddenError("账号已被禁用", error="USER_DISABLED")
        return await self._issue(user.id)

    async def refresh(self, refresh_token: str) -> TokenPair:
        """令牌轮换：旧 refresh 立即作废，换一对全新的令牌。"""
        # 先验签名和类型，伪造的令牌连 Redis 都不用查
        payload = decode_token(refresh_token, TOKEN_REFRESH)
        # GETDEL：取出并删除是一个原子操作。并发的两个刷新请求只有一个能拿到值 → 同一个 refresh 只能用一次
        user_id = await self.redis.getdel(refresh_key(payload["jti"]))
        if user_id is None:
            raise UnauthorizedError("登录已失效，请重新登录", error="REFRESH_REVOKED")
        return await self._issue(int(user_id))  # decode_responses=True 时读出的是 str，要转回 int

    async def logout(self, access_payload: dict, refresh_token: str | None) -> None:
        """登出：拉黑当前 access，删除 refresh，两个令牌都立即失效。"""
        # 1. access 加入黑名单，TTL = 剩余有效期（过期后黑名单自动清除，Redis 不会无限膨胀）
        ttl = access_payload["exp"] - int(time.time())
        if ttl > 0:
            # ex=秒数：SET 的同时设置过期时间，等价于 SET + EXPIRE 但只需一条命令
            await self.redis.set(blacklist_key(access_payload["jti"]), 1, ex=ttl)
        # 2. 删除 refresh：之后无法再用它换新令牌
        if refresh_token:
            try:
                payload = decode_token(refresh_token, TOKEN_REFRESH)
                await self.redis.delete(refresh_key(payload["jti"]))
            except UnauthorizedError:
                pass  # 已过期或无效的 refresh 不需要处理

    async def _issue(self, user_id: int) -> TokenPair:
        """签发 access + refresh，并把 refresh 的 jti 登记到 Redis。"""
        # access 不入 Redis（无状态，只在登出时进黑名单）；refresh 必须登记，否则刷新时会被判为已吊销
        access, _ = create_access_token(user_id)
        refresh, jti = create_refresh_token(user_id)
        # TTL 和 refresh 本身的有效期一致（天 × 86400 秒），过期后 key 自动消失
        await self.redis.set(refresh_key(jti), user_id, ex=settings.refresh_token_expire_days * 86400)
        return TokenPair(
            access_token=access,
            refresh_token=refresh,
            expires_in=settings.access_token_expire_minutes * 60,
        )
```

### 第 7 步：鉴权依赖

**📄 app/api/deps.py**

```python
"""路由层公共依赖。"""

from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import UnauthorizedError
from app.core.redis import get_redis
from app.core.security import TOKEN_ACCESS, decode_token
from app.db.session import get_db
from app.models import User
from app.services.auth_service import blacklist_key

# Annotated 别名：路由参数写 db: DbSession 即可注入，不用每次都写 Depends(...)
DbSession = Annotated[AsyncSession, Depends(get_db)]
RedisDep = Annotated[Redis, Depends(get_redis)]

# auto_error=False：没带 token 时不让 FastAPI 自己返回 403，交给我们抛统一格式的 401
# 同时会在 /docs 页面右上角生成 Authorize 按钮
_bearer = HTTPBearer(auto_error=False)


async def get_token_payload(
    cred: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    redis: RedisDep,
) -> dict[str, Any]:
    """从 Authorization: Bearer 头取出 access_token，校验签名并检查黑名单，返回 payload。"""
    if cred is None:
        raise UnauthorizedError("请先登录")
    # cred.credentials 是去掉 "Bearer " 前缀后的纯 token
    payload = decode_token(cred.credentials, TOKEN_ACCESS)
    # EXISTS 返回存在的 key 个数（0/1），在黑名单里说明已登出
    if await redis.exists(blacklist_key(payload["jti"])):
        raise UnauthorizedError("登录已失效，请重新登录", error="TOKEN_REVOKED")
    return payload


TokenPayload = Annotated[dict[str, Any], Depends(get_token_payload)]


async def get_current_user(payload: TokenPayload, db: DbSession) -> User:
    """根据令牌里的用户 id 查出当前用户，需要登录的路由都依赖它。"""
    # db.get 按主键查询；sub 签发时转成了字符串，这里转回 int
    user = await db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise UnauthorizedError("用户不存在或已被禁用", error="USER_INVALID")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
```

| 代码 | 讲解 |
|---|---|
| 依赖链 | `CurrentUser` → `get_current_user` → `get_token_payload` → `_bearer` + `get_redis`。FastAPI 会自动解析整条链，**同一个请求里同一个依赖只执行一次** |
| 每次查数据库 | 保证用户被禁用后立即生效。高并发场景可以把用户信息缓存到 Redis |
| 每次查黑名单 | 一次 Redis `EXISTS` 不到 1ms，换来“登出立即生效” |

### 第 8 步：限流

**📄 app/core/rate_limit.py**

```python
"""基于 Redis 的固定窗口限流，作为 FastAPI 依赖使用。"""

import time

from fastapi import Request
from redis.asyncio import Redis

from app.core.exceptions import TooManyRequestsError


class RateLimiter:
    """用法：dependencies=[Depends(RateLimiter(times=5, seconds=60, scope="login"))]"""

    def __init__(self, times: int, seconds: int, scope: str) -> None:
        """times：窗口内最多允许的次数；seconds：窗口长度（秒）；scope：区分不同接口的计数。"""
        self.times = times
        self.seconds = seconds
        self.scope = scope

    async def __call__(self, request: Request) -> None:
        """每个请求进入路由前由 FastAPI 调用；超限时抛 429，否则什么都不返回。"""
        # 部署在 Nginx 后面时，需要 uvicorn --proxy-headers 才能拿到真实 IP
        ip = request.client.host if request.client else "unknown"
        now = int(time.time())
        window = now // self.seconds  # 当前处于第几个窗口
        key = f"ratelimit:{self.scope}:{ip}:{window}"

        redis: Redis = request.app.state.redis
        # pipeline(transaction=True)：两条命令打包成 MULTI/EXEC 一次发送，原子执行
        async with redis.pipeline(transaction=True) as pipe:
            # INCR 在 key 不存在时会先置 0 再加 1；execute() 按顺序返回每条命令的结果
            count, _ = await pipe.incr(key).expire(key, self.seconds).execute()

        if count > self.times:
            # 距离当前窗口结束还剩多少秒，前端可以据此显示“xx 秒后再试”
            retry_after = self.seconds - now % self.seconds
            raise TooManyRequestsError(details={"retry_after": retry_after})
```

| 代码 | 讲解 |
|---|---|
| 类实现 `__call__` | 实例本身可以被调用，所以能直接用作依赖，并且可以带参数 |
| key 里带窗口序号 | 每个窗口是一个新 key，不需要手动重置；`expire` 只是让旧 key 自动清理 |
| `request.app.state.redis` | 从 app 上取客户端，下面在 lifespan 里挂载 |

> 进阶：固定窗口在窗口边界处可能放过 2 倍的流量（第 59 秒 5 次 + 第 61 秒 5 次）。对精度要求更高时可以用滑动窗口（Redis ZSET）或令牌桶。

### 第 9 步：路由

**📄 app/api/routes/auth.py**

```python
"""认证相关接口。"""

from fastapi import APIRouter, Depends, status

from app.api.deps import DbSession, RedisDep, TokenPayload
from app.core.rate_limit import RateLimiter
from app.schemas.auth import LoginRequest, LogoutRequest, RefreshRequest, TokenPair
from app.schemas.common import ApiResponse, ok
from app.schemas.user import UserCreate, UserOut
from app.services.auth_service import AuthService
from app.services.user_service import UserService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=ApiResponse[UserOut],
    status_code=status.HTTP_201_CREATED,
    summary="注册",
    # dependencies：只执行、不关心返回值的依赖，适合限流这类“守门”逻辑
    dependencies=[Depends(RateLimiter(times=5, seconds=60, scope="register"))],
)
async def register(body: UserCreate, db: DbSession):
    """注册新用户，每个 IP 每分钟最多 5 次。"""
    user = await UserService(db).create(body)
    return ok(UserOut.model_validate(user), message="注册成功")


@router.post(
    "/login",
    response_model=ApiResponse[TokenPair],
    summary="登录",
    dependencies=[Depends(RateLimiter(times=5, seconds=60, scope="login"))],
)
async def login(body: LoginRequest, db: DbSession, redis: RedisDep):
    """登录，返回 access_token + refresh_token；限流防暴力破解密码。"""
    tokens = await AuthService(db, redis).login(body.username, body.password)
    return ok(tokens, message="登录成功")


@router.post(
    "/refresh",
    response_model=ApiResponse[TokenPair],
    summary="刷新令牌",
    # 刷新是前端自动触发的，多个标签页可能同时刷新，所以阈值比登录宽松
    dependencies=[Depends(RateLimiter(times=30, seconds=60, scope="refresh"))],
)
async def refresh(body: RefreshRequest, db: DbSession, redis: RedisDep):
    """用 refresh_token 换一对新令牌，旧的立即作废。"""
    return ok(await AuthService(db, redis).refresh(body.refresh_token))


@router.post("/logout", response_model=ApiResponse[None], summary="登出")
async def logout(body: LogoutRequest, payload: TokenPayload, db: DbSession, redis: RedisDep):
    """登出：需要带有效 access_token；用 TokenPayload 而非 CurrentUser，因为要拿 jti 拉黑。"""
    await AuthService(db, redis).logout(payload, body.refresh_token)
    return ok(message="已退出登录")
```

**📄 app/api/routes/users.py**

```python
"""当前用户接口。"""

from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.schemas.common import ApiResponse, ok
from app.schemas.user import UserOut, UserUpdate
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=ApiResponse[UserOut], summary="获取当前用户")
async def get_me(user: CurrentUser):
    """返回当前登录用户的信息；用户身份来自令牌，无法查到别人。"""
    # model_validate 把 ORM 对象转成 Pydantic 模型（需要 from_attributes=True），过滤掉 password_hash
    return ok(UserOut.model_validate(user))


@router.patch("/me", response_model=ApiResponse[UserOut], summary="修改当前用户资料")
async def update_me(body: UserUpdate, user: CurrentUser, db: DbSession):
    """修改当前用户的资料（昵称等），只能改自己。"""
    user = await UserService(db).update(user, body)
    return ok(UserOut.model_validate(user))
```

> 另一种常见写法是 `GET /users/{user_id}`，前端还要自己解析 JWT 拿到 id。用 `/users/me` 的写法更安全（不能查别人的信息），前端也更简单。

**📄 app/api/router.py**

```python
"""业务路由汇总：所有 /api/v1 下的路由都在这里注册。"""

from fastapi import APIRouter

from app.api.routes import auth, users

api_router = APIRouter()
# 每个子路由自带 prefix（/auth、/users），main.py 再统一加 /api/v1
api_router.include_router(auth.router)
api_router.include_router(users.router)
```

### 第 10 步：main.py 管理 Redis 生命周期

**📄 app/main.py**

```python
"""FastAPI 应用入口：应用工厂 + 生命周期管理。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from app.api.router import api_router
from app.api.routes import health
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import redis_client
from app.db.session import engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """应用生命周期：yield 之前是启动逻辑，yield 之后是关闭逻辑。"""
    # 挂到 app.state 上，限流器等拿不到依赖注入的地方可以通过 request.app.state.redis 取用
    app.state.redis = redis_client
    logger.info("应用启动: env={}", settings.app_env)
    yield
    # 关闭时先关 Redis 连接池再释放数据库连接池，避免进程退出时报“连接未关闭”警告
    await redis_client.aclose()
    await engine.dispose()
    logger.info("应用已关闭")


def create_app() -> FastAPI:
    """应用工厂：组装中间件、异常处理和路由，返回 app 实例。"""
    setup_logging()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
    )
    app.state.redis = redis_client  # 测试中不触发 lifespan 时也能拿到

    # 中间件：后添加的在外层。RequestContext 放最外层，保证 CORS 预检请求也有 request_id
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(api_router, prefix=settings.api_prefix)
    return app


app = create_app()
```

### 第 11 步：健康检查加上 Redis

**📄 app/api/routes/health.py**

```python
"""健康检查：给 K8s / 负载均衡 / 监控系统用。"""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import DbSession, RedisDep

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", summary="存活检查")
async def live() -> dict[str, str]:
    """只要进程能响应就算活着，不检查任何依赖。"""
    return {"status": "ok"}


@router.get("/ready", summary="就绪检查")
async def ready(db: DbSession, redis: RedisDep):
    """逐个检查核心依赖；任何一个不通都返回 503。"""
    checks: dict[str, str] = {}
    try:
        await db.execute(text("SELECT 1"))  # 最轻量的查询，只验证连接可用
        checks["database"] = "ok"
    except Exception as exc:
        # 只返回异常类名，不暴露连接串等内部细节
        checks["database"] = type(exc).__name__
    try:
        await redis.ping()  # Redis 的 PING 命令，正常返回 PONG
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = type(exc).__name__

    healthy = all(v == "ok" for v in checks.values())
    # 直接返回 JSONResponse 才能自定义状态码；负载均衡只看状态码判断是否摘流量
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "ok" if healthy else "unavailable", "checks": checks},
    )
```

### 第 12 步：测试

**📄 tests/conftest.py**

```python
"""测试公共夹具：独立测试库 + 每个测试结束后清空数据。"""

import os

os.environ["APP_ENV"] = "testing"  # ⚠️ 必须在 import app 之前设置，config 在导入时就会读取

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

import app.models  # noqa: F401
from app.core.redis import redis_client
from app.db.base import Base
from app.db.session import engine
from app.main import app


@pytest.fixture(scope="session", autouse=True)
async def _prepare_database() -> AsyncIterator[None]:
    """整个测试会话开始时重建所有表，结束时释放连接。"""
    # create_all/drop_all 是同步 API，异步连接里要通过 run_sync 调用
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await redis_client.aclose()
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_state() -> AsyncIterator[None]:
    """每个测试结束后清空所有表和测试用的 Redis 库，保证测试之间互不影响。"""
    yield
    # 表名来自我们自己的模型元数据，不是用户输入，拼进 SQL 没有注入风险
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        # RESTART IDENTITY：自增 id 归零；CASCADE：连带清理有外键引用的表
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await redis_client.flushdb()  # 只清空 .env.testing 中配置的 15 号库


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """进程内的 HTTP 客户端：直接调用 ASGI app，不需要启动服务器。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def auth_client(client: AsyncClient) -> AsyncClient:
    """已登录的客户端：注册并登录一个测试用户，自动带上 Authorization 头。"""
    await client.post("/api/v1/auth/register", json={"username": "tester", "password": "Secret123"})
    resp = await client.post("/api/v1/auth/login", json={"username": "tester", "password": "Secret123"})
    # 设置到客户端的默认请求头上，之后用这个 client 发的请求都自动带令牌
    client.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    return client
```

**📄 tests/test_login.py**

```python
"""登录、刷新、登出、限流测试。"""

from httpx import AsyncClient

API = "/api/v1"


async def _register_and_login(client: AsyncClient) -> dict:
    """辅助函数：注册并登录用户 erin，返回令牌数据（data 字段）。"""
    await client.post(f"{API}/auth/register", json={"username": "erin", "password": "Secret123"})
    resp = await client.post(f"{API}/auth/login", json={"username": "erin", "password": "Secret123"})
    assert resp.status_code == 200
    return resp.json()["data"]


async def test_login_and_me(client: AsyncClient) -> None:
    """登录拿到的 access_token 能访问 /users/me。"""
    tokens = await _register_and_login(client)
    resp = await client.get(f"{API}/users/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert resp.status_code == 200
    assert resp.json()["data"]["username"] == "erin"


async def test_login_wrong_password(client: AsyncClient) -> None:
    """密码错误返回 401 + BAD_CREDENTIALS。"""
    await _register_and_login(client)
    resp = await client.post(f"{API}/auth/login", json={"username": "erin", "password": "Wrong1234"})
    assert resp.status_code == 401
    assert resp.json()["error"] == "BAD_CREDENTIALS"


async def test_me_without_token(client: AsyncClient) -> None:
    """不带令牌访问需要登录的接口返回 401（而不是 FastAPI 默认的 403）。"""
    resp = await client.get(f"{API}/users/me")
    assert resp.status_code == 401


async def test_refresh_rotation(client: AsyncClient) -> None:
    """令牌轮换：同一个 refresh_token 只能用一次。"""
    tokens = await _register_and_login(client)
    # 第一次刷新成功
    resp = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 200
    # 同一个 refresh 再用一次 → 已轮换作废
    resp = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 401
    assert resp.json()["error"] == "REFRESH_REVOKED"


async def test_access_token_cannot_refresh(client: AsyncClient) -> None:
    """拿 access_token 冒充 refresh_token 去刷新会被拒绝。"""
    tokens = await _register_and_login(client)
    # 签名是合法的，但 type 字段对不上，所以是 TOKEN_INVALID
    resp = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert resp.status_code == 401
    assert resp.json()["error"] == "TOKEN_INVALID"


async def test_logout(client: AsyncClient) -> None:
    """登出后 access 和 refresh 都立即失效，即使还没到过期时间。"""
    tokens = await _register_and_login(client)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    resp = await client.post(f"{API}/auth/logout", json={"refresh_token": tokens["refresh_token"]}, headers=headers)
    assert resp.status_code == 200
    # access 立即失效
    resp = await client.get(f"{API}/users/me", headers=headers)
    assert resp.json()["error"] == "TOKEN_REVOKED"
    # refresh 也失效
    resp = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 401


async def test_update_me(auth_client: AsyncClient) -> None:
    """已登录用户可以修改自己的昵称。"""
    resp = await auth_client.patch(f"{API}/users/me", json={"nickname": "测试员"})
    assert resp.json()["data"]["nickname"] == "测试员"


async def test_login_rate_limit(client: AsyncClient) -> None:
    """同一 IP 一分钟内第 6 次登录被限流返回 429。"""
    # 前 5 次不管登录成败都会计数（限流在业务逻辑之前执行）
    for _ in range(5):
        await client.post(f"{API}/auth/login", json={"username": "x", "password": "y"})
    resp = await client.post(f"{API}/auth/login", json={"username": "x", "password": "y"})
    assert resp.status_code == 429
    assert "retry_after" in resp.json()["details"]
```

```bash
# -v 逐个显示测试名和结果
uv run pytest -v
```

---

## ✅ 验收标准

1. `uv run pytest -v` 全部通过（13 个）
2. 在 /docs 页面：登录 → 复制 access_token → 点右上角 **Authorize** 粘贴 → 调用 `GET /users/me` 成功
3. 查看 Redis 里的令牌：
   ```bash
   docker exec -it harness-redis redis-cli keys "auth:*"
   docker exec -it harness-redis redis-cli ttl "auth:refresh:<上面的jti>"
   ```
4. 1 分钟内登录 6 次，第 6 次返回 429
5. 把 [jwt.io](https://jwt.io) 打开，粘贴 access_token，能看到 payload 里的 sub、type、jti、exp。**JWT 只做了签名，并没有加密，所以绝不能往里面放敏感信息**

---

## 🤔 思考题

1. access_token 有效期设成 30 分钟和 1 天，各有什么利弊？
2. 用户修改密码后，应该让他在其他设备上的登录全部失效。基于本课的 Redis 设计，你会怎么实现？（提示：给每个用户维护一个 refresh jti 的集合）
3. 为什么刷新时用 `GETDEL`，而不是先 `GET` 判断再 `DEL`？
