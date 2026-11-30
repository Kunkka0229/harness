"""模拟面试接口。"""

from typing import Annotated

from fastapi import APIRouter, Path, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.common import ApiResponse, ok
from app.schemas.interview import InterviewAnswer, InterviewOut, InterviewStart, InterviewTurn
from app.services.interview_service import InterviewService

router = APIRouter(prefix="/interviews", tags=["interviews"])

# 可复用的路径参数类型：id 必须为正整数，非法值在进入业务代码前就返回 422
InterviewId = Annotated[int, Path(gt=0)]

@router.post("", response_model=ApiResponse[InterviewTurn], status_code=status.HTTP_201_CREATED, summary="开始模拟面试")
async def start(body: InterviewStart, user: CurrentUser, db: DbSession):
    """开始模拟面试，返回第一道题。"""
    
    return ok(await InterviewService(db, user).start(body.session_id, body.num_questions))

@router.post("/{interview_id}/answer", response_model=ApiResponse[InterviewTurn], summary="提交回答")
async def answer(interview_id: InterviewId, body: InterviewAnswer, user: CurrentUser, db: DbSession):
    """提交当前问题的回答，返回点评 + 下一题，或者最终报告。"""
    
    return ok(await InterviewService(db, user).answer(interview_id, body.answer))

@router.get("/{interview_id}", response_model=ApiResponse[InterviewOut], summary="面试详情与报告")
async def detail(interview_id: InterviewId, user: CurrentUser, db: DbSession):
    """查询面试详情（问答记录、状态、报告），前端刷新页面后用它恢复进度。"""
    
    return ok(await InterviewService(db, user).get(interview_id))
