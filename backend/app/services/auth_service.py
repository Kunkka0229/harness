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

# ---- Redis key 生成函数：key 格式集中在一处定义，避免各处手写字符串拼错 ----
# 命名规范 "业务:用途:标识"，冒号分层，Redis 客户端会显示成树形目录，也方便按前缀批量查找（SCAN auth:refresh:*）
# jti = JWT ID，签发令牌时生成的随机唯一 ID，写在令牌的 payload 里，用来唯一标识“这一张令牌”


def refresh_key(jti: str) -> str:
    """refresh 令牌白名单：key 存在 = 这张 refresh 还有效。

    签发时写入（TTL = refresh 有效期）；刷新时用 GETDEL 取出并删除，实现“用过即作废”的令牌轮换；
    登出时删除。key 不存在（被用过、被吊销或已过期）的 refresh 一律拒绝。
    """
    return f"auth:refresh:{jti}"

def blacklist_key(jti: str) -> str:
    """access 令牌黑名单：key 存在 = 这张 access 已被吊销（登出）。

    access 是无状态的，签名有效就能用，无法“删除”，只能登出时把它拉黑；
    TTL = 令牌剩余有效期，令牌自然过期后黑名单记录也自动消失，Redis 不会越积越多。
    """
    return f"auth:blacklist:{jti}"

class AuthService:
    """认证业务：登录、刷新（令牌轮换）、登出（吊销）。"""

    def __init__(self, db: AsyncSession, redis: Redis) -> None:
        self.db = db
        self.redis = redis
    
    async def login(self, username: str, password: str) -> TokenPair:
        user = await UserService(self.db).get_by_username(username)
        if user is None:
            await verify_password(password, DUMMY_HASH)  # 耗时对齐，防时序攻击
            raise UnauthorizedError("用户名或密码错误", error="BAD_CREDENTIALS")
        
        if not await verify_password(password, user.password_hash):
            raise UnauthorizedError("用户名或密码错误", error="BAD_CREDENTIALS")
        
        if not user.is_active:
            raise ForbiddenError("账号已被禁用", error="USER_DISABLED")

        return await self._issue(user.id)
    
    async def refresh(self, refresh_token: str) -> TokenPair:
        """刷新令牌（轮换）：验证 refresh，签发新 access + refresh，并把旧 refresh 作废。"""
        
        payload = decode_token(refresh_token, TOKEN_REFRESH)
        # GETDEL：取出并删除是一个原子操作。并发的两个刷新请求只有一个能拿到值 → 同一个 refresh 只能用一次
        user_id = await self.redis.getdel(refresh_key(payload["jti"]))
        if user_id is None:
            raise UnauthorizedError("登录已失效，请重新登录", error="REFRESH_REVOKED")
        return await self._issue(int(user_id))
    
    async def logout(self, access_payload: dict, refresh_token: str | None) -> None:
        # 1. access 加入黑名单，TTL = 剩余有效期（过期后黑名单自动清除，Redis 不会无限膨胀）
        ttl = access_payload["exp"] - int(time.time())
        if ttl > 0:
            await self.redis.set(blacklist_key(access_payload["jti"]), 1, ex=ttl)
        # 2. 删除 refresh：之后无法再用它换新令牌
        if refresh_token:
            try:
                payload = decode_token(refresh_token, TOKEN_REFRESH)
                await self.redis.delete(refresh_key(payload["jti"]))
            except UnauthorizedError:
                pass  # 已过期或无效的 refresh 不需要处理

    
    async def _issue(self, user_id: int) -> TokenPair:
        """签发一对新令牌，并把 refresh 写入白名单。"""
        access, _ = create_access_token(user_id)
        refresh, jti = create_refresh_token(user_id)
        
        # refresh 令牌写入白名单，TTL = refresh 有效期
        await self.redis.set(refresh_key(jti), user_id, ex=settings.refresh_token_expire_days * 86400)

        return TokenPair(
            access_token=access,
            refresh_token=refresh,
            expires_in=settings.access_token_expire_minutes * 60,
        )
