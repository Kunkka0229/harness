"""会话与消息接口。"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, status, Depends
from fastapi.sse import EventSourceResponse, ServerSentEvent
from collections.abc import AsyncIterable

from app.api.deps import CurrentUser, DbSession
from app.schemas.chat import ChatRequest
from app.schemas.common import ApiResponse, PageResult, ok
from app.schemas.session import MessageCursorPage, MessageOut, SessionCreate, SessionMode, SessionOut, SessionUpdate
from app.services.chat_service import ChatService
from app.services.session_service import SessionService
from app.services.chat_service import ChatContext

router = APIRouter(prefix="/sessions", tags=["sessions"])

SessionId = Annotated[int, Path(gt=0, description="会话 ID")]

@router.get("", response_model=ApiResponse[PageResult[SessionOut]], summary="会话列表")
async def list_sessions(
    user: CurrentUser,
    db: DbSession,
    mode: SessionMode,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """分页获取会话列表"""
    return ok(await SessionService(db, user).list(mode, page, page_size))

@router.post("", response_model=ApiResponse[SessionOut], status_code=status.HTTP_201_CREATED, summary="新建会话")
async def create_session(body: SessionCreate, user: CurrentUser, db: DbSession):
    """新建会话"""
    return ok(await SessionService(db, user).create(body))

@router.patch("/{session_id}", response_model=ApiResponse[SessionOut], summary="修改会话标题")
async def update_session(session_id: SessionId, body: SessionUpdate, user: CurrentUser, db: DbSession):
    """修改会话标题"""
    return ok(await SessionService(db, user).update(session_id, body))

@router.delete("/{session_id}", response_model=ApiResponse[None], summary="删除会话")
async def delete_session(session_id: SessionId, user: CurrentUser, db: DbSession):
    """删除会话"""
    await SessionService(db, user).delete(session_id)
    return ok(message="已删除")

@router.get("/{session_id}/messages", response_model=ApiResponse[MessageCursorPage], summary="消息列表（游标分页）")
async def list_messages(
    session_id: SessionId,
    user: CurrentUser,
    db: DbSession,
    before_id: Annotated[int | None, Query(gt=0, description="加载此 ID 之前的消息；不传表示最新")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
):
    """游标分页加载消息：前端向上滚动时传入当前最早一条的 id 作为 before_id。"""
    return ok(await SessionService(db,   user).list_messages(session_id, before_id, limit))
    
@router.post("/{session_id}/chat", response_model=ApiResponse[MessageOut], summary="对话（非流式）")
async def chat(session_id: SessionId, body: ChatRequest, user: CurrentUser, db: DbSession):
    """非流式对话：等模型完整生成后一次性返回 AI 消息。"""
    
    service = ChatService(db, user)
    ctx = await service.prepare(session_id, body)
    return ok(await service.complete(ctx))

async def prepare_chat(
    session_id: SessionId, 
    body: ChatRequest, 
    user: CurrentUser, 
    db: DbSession
) -> tuple[ChatService, ChatContext]:
    """在依赖中完成所有校验和写库：这里抛出的异常还能返回正常的 JSON 错误（此时还没开始推流）。"""
    service = ChatService(db, user)
    # 同时返回 service 和 ctx：路由里继续用同一个 service（同一个 db 会话）推流和落库
    return service, await service.prepare(session_id, body)

@router.post("/{session_id}/chat/stream", response_class=EventSourceResponse, summary="对话（SSE 流式）")
async def chat_stream(
    prepared: Annotated[tuple[ChatService, ChatContext], Depends(prepare_chat)],
) -> AsyncIterable[ServerSentEvent]:
    """SSE 流式对话：依赖里已完成校验和写库，这里只负责把 service.stream 的事件逐个转发出去。"""
    
    service, ctx = prepared
    # 返回类型标注 AsyncIterable[ServerSentEvent]，FastAPI 据此按 SSE 格式编码每个 yield 的事件
    async for event in service.stream(ctx):
        yield event
        


