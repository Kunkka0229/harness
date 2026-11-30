"""提示词管理接口（仅管理员）。"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.agent.agents import AGENTS
from app.api.deps import AdminUser, DbSession, RedisDep
from app.schemas.common import ApiResponse, ok
from app.schemas.prompt import PromptCreate, PromptOut
from app.services.prompt_service import PromptService

router = APIRouter(prefix="/prompts", tags=["prompts"])

@router.get("/agents", response_model=ApiResponse[dict], summary="智能体列表")
async def list_agents(_: AdminUser):
    """返回智能体注册表，供管理后台下拉选择。"""
    # 参数名用 _：只需要依赖完成权限校验，函数体里用不到这个用户对象
    return ok(AGENTS)

@router.get("", response_model=ApiResponse[list[PromptOut]], summary="某个智能体的全部版本")
async def list_versions(
    _: AdminUser,
    db: DbSession,
    redis: RedisDep,
    scene: str,
    agent_name: Annotated[str | None, Query(description="不传表示公共模板")] = None,
):
    """查询某个智能体（或公共模板）在某场景下的全部版本。"""
    
    return ok(await PromptService(db, redis).list_versions(agent_name, scene))

@router.post("", response_model=ApiResponse[PromptOut], status_code=status.HTTP_201_CREATED, summary="新建版本")
async def create_version(body: PromptCreate, admin: AdminUser, db: DbSession, redis: RedisDep):
    """新建一个模板版本，创建人记为当前管理员。"""
    
    return ok(await PromptService(db, redis).create(body, admin))

@router.post("/{template_id}/activate", response_model=ApiResponse[PromptOut], summary="发布/回滚到指定版本")
async def activate(template_id: Annotated[int, Path(gt=0)], _: AdminUser, db: DbSession, redis: RedisDep):
    """激活指定版本：发布新版本和回滚到旧版本都调用这个接口。"""
    
    return ok(await PromptService(db, redis).activate(template_id))