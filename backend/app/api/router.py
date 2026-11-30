"""业务路由汇总：所有 /api/v1 下的路由都在这里注册。"""

from fastapi import APIRouter

from app.api.routes import auth, users, sessions, files, prompts, knowledge, interviews

api_router = APIRouter()
# 后续课程在这里 include 各业务模块的 router
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(sessions.router)
api_router.include_router(files.router)
api_router.include_router(prompts.router)
api_router.include_router(knowledge.router)
api_router.include_router(interviews.router)
