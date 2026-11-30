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
    dependencies=[Depends(RateLimiter(times=5, seconds=60, scope="register"))],
)
async def register(body: UserCreate, db: DbSession):
    """注册新用户。"""
    user = await UserService(db).create(body)
    return ok(UserOut.model_validate(user), message="注册成功")

@router.post(
    "/login",
    response_model=ApiResponse[TokenPair],
    summary="登录",
    dependencies=[Depends(RateLimiter(times=5, seconds=60, scope="login"))],
)
async def login(body: LoginRequest, db: DbSession, redis: RedisDep):
    tokens = await AuthService(db, redis).login(body.username, body.password)
    return ok(tokens, message="登录成功")

@router.post(
    "/refresh",
    response_model=ApiResponse[TokenPair],
    summary="刷新令牌",
    dependencies=[Depends(RateLimiter(times=30, seconds=60, scope="refresh"))],
)
async def refresh(body: RefreshRequest, db: DbSession, redis: RedisDep):
    return ok(await AuthService(db, redis).refresh(body.refresh_token))

@router.post("/logout", response_model=ApiResponse[None], summary="登出")
async def logout(body: LogoutRequest, payload: TokenPayload, db: DbSession, redis: RedisDep):
    await AuthService(db, redis).logout(payload, body.refresh_token)
    return ok(message="已退出登录")

