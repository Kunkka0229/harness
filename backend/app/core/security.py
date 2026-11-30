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
    # Argon2 故意设计得很慢（几十毫秒、几十 MB 内存），属于 CPU 密集型计算。
    # 直接在 async 函数里调用会卡住事件循环，所以放到线程池里执行。
    return await run_in_threadpool(_password_hash.hash, password)

async def verify_password(password: str, hashed: str) -> bool:
    """校验密码是否正确。"""
    return await run_in_threadpool(_password_hash.verify, password, hashed)

# ==================== JWT ====================
TOKEN_ACCESS = "access"
TOKEN_REFRESH = "refresh"

def _create_token(user_id: int, token_type: str, expires: timedelta) -> tuple[str, str]:
    """签发令牌，返回 (token, jti)。"""
    now = datetime.now(UTC)
    jti = uuid.uuid4().hex  # 令牌唯一 ID：吊销、轮换都靠它
    payload = {
        "sub": str(user_id),  # JWT 规范要求 sub 是字符串
        "type": token_type, # 令牌类型：access / refresh
        "jti": jti, # 令牌唯一 ID
        "iat": now, # 签发时间
        "exp": now + expires, # 过期时间
    }
    
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), jti

def create_access_token(user_id: int) -> tuple[str, str]:
    # 生成访问令牌，返回 (token, jti)。
    return _create_token(user_id, TOKEN_ACCESS, timedelta(minutes=settings.access_token_expire_minutes))
    
def create_refresh_token(user_id: int) -> tuple[str, str]:
    return _create_token(user_id, TOKEN_REFRESH, timedelta(days=settings.refresh_token_expire_days))

def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    """校验签名、过期时间和令牌类型；失败时抛出带具体错误码的 401。"""
    
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],  # 必须显式指定，防止 alg=none 攻击
            options={"require": ["exp", "sub", "jti", "type"]}, # 要求必须有这些字段
        )
    except jwt.ExpiredSignatureError:
        raise UnauthorizedError("登录已过期", error="TOKEN_EXPIRED") from None
    except jwt.InvalidTokenError:
        raise UnauthorizedError("令牌无效", error="TOKEN_INVALID") from None
    
    if payload["type"] != expected_type:
        # 防止拿 refresh token 当 access token 用
        raise UnauthorizedError("令牌类型错误", error="TOKEN_INVALID")
    return payload