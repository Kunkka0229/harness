"""当前用户接口。"""

from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.schemas.common import ApiResponse, ok
from app.schemas.profile import ProfileIn, ProfileOut
from app.schemas.user import UserOut, UserUpdate
from app.services.profile_service import ProfileService
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])

@router.get("/me", response_model=ApiResponse[UserOut], summary="获取当前用户")
async def get_me(user: CurrentUser):
    return ok(UserOut.model_validate(user))

@router.patch("/me", response_model=ApiResponse[UserOut], summary="修改当前用户资料")
async def update_me(body: UserUpdate, user: CurrentUser, db: DbSession):
    user = await UserService(db).update(user, body)
    return ok(UserOut.model_validate(user))

@router.get("/me/profile", response_model=ApiResponse[ProfileOut | None], summary="获取我的求职画像")
async def get_profile(user: CurrentUser, db: DbSession):
    """获取当前用户的求职画像，未填写时 data 为 null。"""
    return ok(await ProfileService(db, user).get())

@router.put("/me/profile", response_model=ApiResponse[ProfileOut], summary="保存我的求职画像")
async def save_profile(body: ProfileIn, user: CurrentUser, db: DbSession):
    """保存（新建或整体覆盖）当前用户的求职画像。"""
    return ok(await ProfileService(db, user).upsert(body))
