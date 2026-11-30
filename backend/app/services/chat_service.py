"""对话业务：准备上下文 → 调用模型（非流式 / 流式）→ 落库。"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import anyio
from fastapi.sse import ServerSentEvent
from langchain_core.messages import BaseMessage
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import llm
from app.agent.context import build_system_prompt
from app.agent.memory import load_history
from app.agent.prompts import build_messages
from app.core.config import settings
from app.core.exceptions import NotFoundError, ServiceUnavailableError
from app.models import ChatMessage, ChatSession, Resource, User
from app.models.enums import MessageStatus, Role
from app.schemas.chat import ChatRequest
from app.services.session_service import SessionService

DEFAULT_TITLE = "新对话"  # 新建会话的默认标题，第一次对话时会被替换成用户的第一句话

# dataclass：自动生成 __init__ 的轻量数据容器（不需要校验，所以不用 Pydantic）
@dataclass
class ChatContext:
    """prepare 阶段的产物，交给 complete（非流式）或第 10 课的流式方法继续处理。"""
    
    session: ChatSession  # 本次对话所属的会话（新建或已有），用于更新标题、更新时间等
    user_msg: ChatMessage  # 用户这次发送的消息，prepare 阶段已写入数据库
    ai_msg: ChatMessage  # 助手回复的占位记录：先落库拿到 id，生成完成后回填内容和状态
    messages: list[BaseMessage]  # 发给模型的完整消息列表：system 提示词 + 历史消息 + 本次用户输入
    # 第 14 课：本轮检索命中的引用来源，回传给前端展示；没检索到时为空列表
    # dataclass 的可变默认值必须用 default_factory，直接写 = [] 会报错
    sources: list[dict] = field(default_factory=list)

class ChatService:
    """对话业务服务。拆成 prepare + complete 两步，第 10 课的流式接口可以复用 prepare。"""
    
    def __init__(self, db: AsyncSession, user: User) -> None:
        """由路由函数传入请求级的 db 会话和当前登录用户。"""
        
        self.db = db
        self.user = user
        
    async def prepare(self, session_id: int, req: ChatRequest) -> ChatContext:
        """校验会话和附件 → 读取历史 → 写入用户消息和 AI 占位消息 → 组装发给模型的消息。"""

        # SessionService.get 会校验会话归属，访问别人的会话直接 404
        session = await SessionService(self.db, self.user).get(session_id) # 复用会话服务：顺带校验会话属于当前用户
        attachments = await self._load_attachments(req.attachment_ids)
        history = await load_history(self.db, session_id)  # 必须在插入本轮消息之前读取
        
        user_msg = ChatMessage(
            session_id=session_id,
            user_id=self.user.id,
            role=Role.USER,
            content=req.content,
            attachments=attachments
        )
        ai_msg = ChatMessage(
            session_id=session_id, 
            user_id=self.user.id, 
            role=Role.ASSISTANT,
            content="", 
            status=MessageStatus.STREAMING, # 先占位：前端提前拿到 message_id，异常中断也有记录
        )
        
        # 先提交再调模型：模型调用可能要几十秒，不能让数据库事务一直开着占用连接
        self.db.add_all([user_msg, ai_msg])
        if session.title == DEFAULT_TITLE:
            session.title = req.content[:30]  # 用第一句话作为会话标题
        session.updated_at = func.now()  # 赋值 SQL 表达式：UPDATE 时由数据库计算 now()，会话排到列表最前
        await self.db.commit()
        
        # 消息已提交后再检索：检索内部用 SAVEPOINT，出错也不会影响已经写入的消息
        bundle = await build_system_prompt(self.db, self.user, session, req.content, req.attachment_ids)
        messages = build_messages(bundle.system, history, req.content)
        return ChatContext(session, user_msg, ai_msg, messages, bundle.sources)

    async def complete(self, ctx: ChatContext) -> ChatMessage:
        """非流式：一次性拿到完整回复。"""
        
        start = time.perf_counter()  # perf_counter：单调时钟，专门用来测耗时，不受系统改时间影响
        try:
            resp = await llm.get_chat_model().ainvoke(ctx.messages, config=self._trace_config(ctx))
        except ServiceUnavailableError:
            # 未配置 Key：标记失败后原样抛出，保留 LLM_NOT_CONFIGURED 错误码
            await self._finish(ctx.ai_msg, "", MessageStatus.FAILED, {"error": "LLM_NOT_CONFIGURED"})
            raise
        except Exception as exc:
            # 其他异常（超时、限流、网络错误）：日志里记完整堆栈，对前端只返回统一的友好提示，不泄露内部细节
            logger.exception("大模型调用失败")
            await self._finish(ctx.ai_msg, "", MessageStatus.FAILED, {"error": type(exc).__name__})
            raise ServiceUnavailableError("AI 服务暂时不可用，请稍后再试", error="LLM_ERROR") from exc
        
        meta = {
            "model": settings.llm_model,
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "usage": resp.usage_metadata or {},  # {"input_tokens", "output_tokens", "total_tokens"}
            "sources": ctx.sources,
        }
        
        # resp.content 类型标注是 str | list（多模态时为列表），str() 保证存库的是字符串
        return await self._finish(ctx.ai_msg, str(resp.content), MessageStatus.DONE, meta)
    
    async def stream(self, ctx: ChatContext) -> AsyncIterator[ServerSentEvent]:
        """流式：逐块推送 SSE 事件；无论怎么结束，最后都把结果落库。"""
        
        # 这是异步生成器：每次 yield 一个事件，FastAPI 就把它写到响应里推给前端
        # 第一个事件先把两条消息的 id 告诉前端，方便它立即渲染气泡
        yield ServerSentEvent(
            event="start", data={
                "user_message_id": ctx.user_msg.id, 
                "message_id": ctx.ai_msg.id, 
                "sources": ctx.sources,
            }
        )

        start = time.perf_counter()  # 计时起点：总耗时 latency_ms 和首字耗时 first_token_ms 都从这里算
        parts: list[str] = []  # 收集所有片段，最后 join 成完整内容（比字符串反复 += 高效）
        usage: dict = {}  # token 用量（input/output/total_tokens），模型在最后一个 chunk 里返回；中途出错时保持为空
        first_token_ms: int | None = None  # 首字耗时 TTFT：从开始请求到收到第一个非空片段的毫秒数，衡量“用户等多久才看到字”
        error: str | None = None  # 为 None 表示正常结束；finally 里据此决定消息状态

        # astream：返回 AIMessageChunk 的异步迭代器，模型每生成一小段就产出一个 chunk
        try:
            async for chunk in llm.get_chat_model().astream(ctx.messages, config=self._trace_config(ctx)):
                if chunk.usage_metadata:  # 用量信息在最后一个 chunk 里
                    usage = dict(chunk.usage_metadata)
                # content 也可能是多模态的 list 结构，这里只处理纯文本
                text = chunk.content if isinstance(chunk.content, str) else ""
                if not text:
                    continue  # 空 chunk（如只带 usage 的最后一块）不推给前端
                if first_token_ms is None:  # 只在收到第一个非空片段时记录一次 TTFT
                    first_token_ms = int((time.perf_counter() - start) * 1000)
                parts.append(text)
                yield ServerSentEvent(event="delta", data={"text": text})
        except asyncio.CancelledError:
            error = "CLIENT_DISCONNECTED"  # 用户关闭了页面或点了“停止生成”
            raise  # 取消信号必须继续向上抛，否则会破坏 asyncio 的取消机制
        # 已经开始推流，状态码 200 收不回来了，只能用 error 事件告诉前端出错
        except ServiceUnavailableError as exc:
            error = exc.error
            yield ServerSentEvent(event="error", data={"error": exc.error, "message": exc.message})
        except Exception:
            logger.exception("流式生成失败")
            error = "LLM_ERROR"
            yield ServerSentEvent(event="error", data={"error": error, "message": "AI 服务暂时不可用，请稍后再试"})
        finally:
            content = "".join(parts)
            # 已经生成了部分内容时（如用户中途停止），保留为完成状态，后续对话还能用作上下文
            status = MessageStatus.DONE if (error is None or (error == "CLIENT_DISCONNECTED" and content)) else MessageStatus.FAILED
            meta = {
                "model": settings.llm_model,
                "latency_ms": int((time.perf_counter() - start) * 1000),
                "first_token_ms": first_token_ms,
                "usage": usage,
                "sources": ctx.sources,
                **({"error": error} if error else {}),  # 有错误时才加 error 键，类似 JS 的条件展开 ...(cond && {...})
            }
            # shield：即使当前协程已被取消，也要把这次的结果写进数据库
            with anyio.CancelScope(shield=True):
                await self._finish(ctx.ai_msg, content, status, meta)
            logger.info("流式对话结束 msg={} status={} ttft={}ms", ctx.ai_msg.id, status.name, first_token_ms)

        # 只有正常结束才发 done；出错时前端已经收到 error 事件，断连时也发不出去
        if error is None:
            yield ServerSentEvent(event="done", data={"message_id": ctx.ai_msg.id, "usage": usage, "first_token_ms": first_token_ms})
 
    async def _load_attachments(self, resource_ids: list[int]) -> list[dict]:
        """校验附件都属于当前用户，转换成消息中保存的附件信息。"""   
        
        if not resource_ids:
            return []
        # 查询条件同时带上 user_id：别人的文件查不出来，等同于不存在（防越权）
        rows = list(await self.db.scalars(
            select(Resource).where(Resource.id.in_(resource_ids), Resource.user_id == self.user.id)
        ))
        # 用 set 去重后比较：前端重复传同一个 id 不算错；只要有一个查不到就整体拒绝
        if len(rows) != len(set(resource_ids)):
            raise NotFoundError("附件不存在")
        return [{"type": r.kind, "resource_id": r.id, "name": r.file_name, "parse_status": r.parse_status} for r in rows]    

    async def _finish(self, msg: ChatMessage, content: str, status: MessageStatus, meta: dict) -> ChatMessage:
        """把 AI 占位消息更新为最终状态（成功或失败）并提交，返回刷新后的消息。"""
        
        msg.content, msg.status, msg.meta = content, status, meta
        await self.db.commit()
        await self.db.refresh(msg)
        return msg
    
    def _trace_config(self, ctx: ChatContext) -> dict:
        """Langfuse 会识别这些 metadata：按用户、按会话聚合 trace，方便排查“某个用户的某次对话”。"""
        
        return {
            "run_name": f"chat:{ctx.session.mode}",  # trace 在 Langfuse 列表中显示的名字
            "metadata": {
                "langfuse_user_id": str(self.user.id),  # 转成字符串：Langfuse 的 user_id 是字符串类型
                # 加 chat- 前缀，和面试的 interview- 区分开，避免不同业务的 id 撞在一起
                "langfuse_session_id": f"chat-{ctx.session.id}",
                "langfuse_tags": [ctx.session.mode],
                "message_id": ctx.ai_msg.id,  # 普通 metadata：出问题时能从 trace 反查到具体哪条消息
            },
        }
    