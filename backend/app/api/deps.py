"""路由层公共依赖：用 Annotated 起别名，路由函数里直接写 db: DbSession。"""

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
from app.core.exceptions import ForbiddenError   # 加到文件顶部的 import 区

# 路由函数里直接写 db: DbSession，FastAPI 会自动调用 get_db() 生成一个 Session。
DbSession = Annotated[AsyncSession, Depends(get_db)]
RedisDep = Annotated[Redis, Depends(get_redis)]

# auto_error=False：没带 token 时不让 FastAPI 自己返回 403，交给我们抛统一格式的 401
# 同时会在 /docs 页面右上角生成 Authorize 按钮
_bearer = HTTPBearer(auto_error=False)

async def get_token_payload(
    cred: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)], # HTTPBearer 依赖，FastAPI 会自动解析请求头里的 Authorization
    redis: RedisDep, # Redis 依赖，FastAPI 会自动调用 get_redis() 生成一个 Redis 客户端
) -> dict[str, Any]:
    """FastAPI 依赖：获取 access token 的 payload。

    1. 从请求头里取出 access token；
    2. 验证签名、过期时间，解析出 payload；
    3. 检查 jti 是否在黑名单里（登出后会被拉黑）。
    """
    
    if cred is None:
        raise UnauthorizedError("请先登录")
    
    payload = decode_token(cred.credentials, TOKEN_ACCESS)
    if await redis.exists(blacklist_key(payload["jti"])):
        raise UnauthorizedError("登录已失效，请重新登录", error="TOKEN_REVOKED")
    return payload

TokenPayload = Annotated[dict[str, Any], Depends(get_token_payload)]

async def get_current_user(payload: TokenPayload, db: DbSession) -> User:
    """FastAPI 依赖：获取当前登录用户对象。

    1. 从 access token payload 里取出 user_id；
    2. 查询数据库，返回 User 对象。
    """
    user = await db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise UnauthorizedError("用户不存在或已被禁用", error="USER_INVALID")
    return user

CurrentUser = Annotated[User, Depends(get_current_user)]

async def require_admin(user: CurrentUser) -> User:
    """依赖函数：在 get_current_user 的基础上再检查是否管理员，不是则返回 403。"""
    # 依赖可以层层嵌套：先由 CurrentUser 完成登录校验（未登录 401），这里只管权限（403）
    
    if not user.is_superuser:
        raise ForbiddenError("需要管理员权限")
    return user

# 路由参数写 _: AdminUser 即可要求管理员权限，用法和 CurrentUser 一样
AdminUser = Annotated[User, Depends(require_admin)]
