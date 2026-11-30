# 第 10 课：SSE 流式对话 — 打字机效果、断连处理、首字延迟

> 预计用时：75 分钟

---

## 🎯 本课目标

- `POST /sessions/{id}/chat/stream`：大模型一边生成，前端一边显示
- 使用 FastAPI 原生的 SSE 支持（`EventSourceResponse`，自带心跳、防缓冲响应头）
- 处理三种结束方式：正常完成、模型出错、**用户中途关闭页面**
- 记录 **TTFT（首字延迟）**，这是 AI 产品最重要的体验指标

---

## 📖 概念

### 1. SSE 协议

SSE（Server-Sent Events）是基于 HTTP 的**单向**推送：一个请求，服务端持续写入，连接保持不断开。

```
HTTP/1.1 200 OK
content-type: text/event-stream

event: start
data: {"message_id": 12}

event: delta
data: {"text": "GIL"}

event: delta
data: {"text": " 是全局解释器锁"}

: ping                         ← 心跳注释，15 秒没有数据时自动发送，防止网关断开空闲连接

event: done
data: {"message_id": 12, "usage": {...}}
```

每个事件以**空行**结束；`event:` 是事件名，`data:` 是内容。

| 方案 | 方向 | 适合场景 |
|---|---|---|
| **SSE** | 服务端 → 客户端 | AI 流式输出（OpenAI、Claude 等的 API 都用它） |
| WebSocket | 双向 | 实时语音、协同编辑 |
| 轮询 | 客户端反复请求 | 简单但延迟高、浪费资源 |

> 浏览器原生的 `EventSource` 只支持 GET，而且不能带 Authorization 头，所以前端通常用 `fetch` + `ReadableStream` 自己解析（课程前端的 `streamChat.ts` 就是这样做的，到时候我直接生成给你）。

### 2. 事件设计

| 事件 | 时机 | data |
|---|---|---|
| `start` | 开始 | 用户消息 id、AI 消息 id |
| `delta` | 每个增量片段 | `{"text": "..."}` |
| `done` | 正常结束 | 消息 id、token 用量、耗时 |
| `error` | 出错 | 错误码 + 中文提示 |

### 3. 流式响应的三个坑

| 坑 | 解决 |
|---|---|
| **业务校验必须在开始推流之前完成**：响应头 `200` 一旦发出，就不能再返回 404 了 | 把 `prepare`（校验会话、写消息）放进**依赖**中执行，依赖出错时还能返回正常的 JSON 错误 |
| **用户关闭页面**：协程会被取消（`CancelledError`），后续的 `await` 也会立即被取消 | 在 `finally` 里用 `anyio.CancelScope(shield=True)` 把已生成的内容保存下来 |
| Nginx 默认会缓冲响应，导致前端一次性收到全部内容 | FastAPI 自动加上 `X-Accel-Buffering: no` 响应头 |

---

## 🛠 动手步骤

### 第 1 步：ChatService 增加流式方法

**📄 app/services/chat_service.py**

```python
"""对话业务：准备上下文 → 调用模型（非流式 / 流式）→ 落库。"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass

import anyio
from fastapi.sse import ServerSentEvent
from langchain_core.messages import BaseMessage
from loguru import logger
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import llm
from app.agent.context import build_system_prompt
from app.agent.memory import load_history
from app.agent.prompts import build_messages
from app.core.config import settings
from app.core.exceptions import ServiceUnavailableError
from app.models import ChatMessage, ChatSession, User
from app.models.enums import MessageStatus, Role
from app.schemas.chat import ChatRequest
from app.services.session_service import SessionService

# 新建会话的默认标题；仍是这个标题说明还没聊过，第一条消息会被用作标题
DEFAULT_TITLE = "新对话"


@dataclass
class ChatContext:
    """prepare 的产物，交给 complete/stream 使用：本轮涉及的会话、两条消息和发给模型的消息列表。"""

    session: ChatSession
    user_msg: ChatMessage
    ai_msg: ChatMessage  # 先插入的占位消息，生成结束后回填 content/status/meta
    messages: list[BaseMessage]


class ChatService:
    """对话业务服务：路由层先调用 prepare，再根据接口选择 complete（非流式）或 stream（流式）。"""

    def __init__(self, db: AsyncSession, user: User) -> None:
        """注入数据库会话和当前用户。"""
        self.db = db
        self.user = user

    async def prepare(self, session_id: int, req: ChatRequest) -> ChatContext:
        """校验会话 → 读取历史 → 写入用户消息和 AI 占位消息 → 组装发给模型的消息。"""
        # 复用 SessionService.get 做归属校验：别人的会话直接 404
        session = await SessionService(self.db, self.user).get(session_id)
        history = await load_history(self.db, session_id)  # 必须在插入本轮消息之前读取

        user_msg = ChatMessage(session_id=session_id, user_id=self.user.id, role=Role.USER, content=req.content)
        # 先插入一条空的 AI 消息（状态“生成中”）：提前拿到 message_id 发给前端，崩溃时也能看到这条失败记录
        ai_msg = ChatMessage(
            session_id=session_id, user_id=self.user.id, role=Role.ASSISTANT,
            content="", status=MessageStatus.STREAMING,
        )
        self.db.add_all([user_msg, ai_msg])
        if session.title == DEFAULT_TITLE:
            session.title = req.content[:30]  # 用第一句话作为会话标题
        session.updated_at = func.now()  # 赋值 SQL 表达式：UPDATE 时由数据库计算 now()，会话排到列表最前
        # 在调用模型之前就提交：用户消息先落库，模型调用再慢、再失败也不会丢
        await self.db.commit()

        system_prompt = await build_system_prompt(self.db, self.user, session, req.content)
        messages = build_messages(system_prompt, history, req.content)
        return ChatContext(session=session, user_msg=user_msg, ai_msg=ai_msg, messages=messages)

    async def complete(self, ctx: ChatContext) -> ChatMessage:
        """非流式：一次性拿到完整回复。"""
        # perf_counter 是单调时钟，适合测耗时（不受系统改时间影响）
        start = time.perf_counter()
        # ainvoke：异步调用模型，等完整回复生成后一次性返回 AIMessage
        try:
            resp = await llm.get_chat_model().ainvoke(ctx.messages)
        except ServiceUnavailableError:
            # 未配置模型：占位消息标记失败后原样抛出，交给全局异常处理返回 503
            await self._finish(ctx.ai_msg, "", MessageStatus.FAILED, {"error": "LLM_NOT_CONFIGURED"})
            raise
        except Exception as exc:
            # 其他异常（超时、上游 5xx 等）：详细堆栈只进日志，对外统一包装成友好的 503
            logger.exception("大模型调用失败")
            await self._finish(ctx.ai_msg, "", MessageStatus.FAILED, {"error": type(exc).__name__})
            raise ServiceUnavailableError("AI 服务暂时不可用，请稍后再试", error="LLM_ERROR") from exc

        meta = {
            "model": settings.llm_model,
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "usage": resp.usage_metadata or {},  # LangChain 统一的 token 用量字段，部分模型可能不返回
        }
        return await self._finish(ctx.ai_msg, str(resp.content), MessageStatus.DONE, meta)

    async def stream(self, ctx: ChatContext) -> AsyncIterator[ServerSentEvent]:
        """流式：逐块推送 SSE 事件；无论怎么结束，最后都把结果落库。"""
        # 这是异步生成器：每次 yield 一个事件，FastAPI 就把它写到响应里推给前端
        # 第一个事件先把两条消息的 id 告诉前端，方便它立即渲染气泡
        yield ServerSentEvent(event="start", data={"user_message_id": ctx.user_msg.id, "message_id": ctx.ai_msg.id})

        start = time.perf_counter()
        parts: list[str] = []  # 收集所有片段，最后 join 成完整内容（比字符串反复 += 高效）
        usage: dict = {}
        first_token_ms: int | None = None
        error: str | None = None  # 为 None 表示正常结束；finally 里据此决定消息状态
        # astream：返回 AIMessageChunk 的异步迭代器，模型每生成一小段就产出一个 chunk
        try:
            async for chunk in llm.get_chat_model().astream(ctx.messages):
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
                **({"error": error} if error else {}),  # 有错误时才加 error 键，类似 JS 的条件展开 ...(cond && {...})
            }
            # shield：即使当前协程已被取消，也要把这次的结果写进数据库
            with anyio.CancelScope(shield=True):
                await self._finish(ctx.ai_msg, content, status, meta)
            logger.info("流式对话结束 msg={} status={} ttft={}ms", ctx.ai_msg.id, status.name, first_token_ms)

        # 只有正常结束才发 done；出错时前端已经收到 error 事件，断连时也发不出去
        if error is None:
            yield ServerSentEvent(event="done", data={"message_id": ctx.ai_msg.id, "usage": usage, "first_token_ms": first_token_ms})

    async def _finish(self, msg: ChatMessage, content: str, status: MessageStatus, meta: dict) -> ChatMessage:
        """回填 AI 占位消息的内容、状态和元数据并提交，complete/stream 结束时调用。"""
        # meta 是 JSONB 字段，这里整体赋新 dict 才能被 SQLAlchemy 识别为变更（原地修改 dict 不会触发 UPDATE）
        msg.content, msg.status, msg.meta = content, status, meta
        await self.db.commit()
        await self.db.refresh(msg)
        return msg
```

| 代码 | 讲解 |
|---|---|
| `astream()` | 返回 `AIMessageChunk` 的异步迭代器，每个 chunk 是一小段文本 |
| `yield ServerSentEvent(...)` | FastAPI 负责编码成 `event: ...\ndata: {...}\n\n` |
| `except CancelledError: ... raise` | 只记下原因，**必须重新抛出**。吞掉取消信号会让服务器关闭时卡住 |
| `CancelScope(shield=True)` | 协程被取消之后，任何 `await` 都会立刻再次被取消。shield 保护里面的代码执行完 |
| `first_token_ms` | TTFT：从发出请求到收到第一个字的时间。用户对“卡不卡”的感受主要取决于它，而不是总耗时 |
| 部分内容仍算 DONE | 和 ChatGPT 的“停止生成”一致：已经输出的内容保留下来 |

### 第 2 步：路由

在 `app/api/routes/sessions.py` 中：

1. import 区追加：
   ```python
   from collections.abc import AsyncIterable
   from fastapi import Depends
   from fastapi.sse import EventSourceResponse, ServerSentEvent
   from app.services.chat_service import ChatContext
   ```
2. 文件末尾追加：

```python
async def prepare_chat(
    session_id: SessionId, body: ChatRequest, user: CurrentUser, db: DbSession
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
```

| 代码 | 讲解 |
|---|---|
| `response_class=EventSourceResponse` | 声明这是一个 SSE 接口，路由函数写成 `async` 生成器（函数体里用 `yield`） |
| `prepare_chat` 依赖 | 依赖在**响应开始前**执行；依赖里的 `db` 会话会一直保持到流结束才关闭 |
| 路径参数 `session_id` 写在依赖里 | FastAPI 按参数名从路径中取值，依赖也可以接收路径参数和请求体 |

### 第 3 步：用 curl 体验

```bash
# 先登录拿到 token
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' -d '{"username":"你的用户名","password":"你的密码"}' | python -c "import sys,json;print(json.load(sys.stdin)['data']['access_token'])")

# 新建会话
SID=$(curl -s -X POST http://127.0.0.1:8000/api/v1/sessions -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"mode":"study"}' | python -c "import sys,json;print(json.load(sys.stdin)['data']['id'])")

# 流式对话：-N 关闭 curl 自身的缓冲
curl -N -X POST http://127.0.0.1:8000/api/v1/sessions/$SID/chat/stream \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"content":"用三句话解释 Python 的协程"}'
```

试试在输出过程中按 **Ctrl+C**，然后查看数据库：这条消息的 `meta` 里会有 `"error": "CLIENT_DISCONNECTED"`，已生成的内容也被保存下来了。

### 第 4 步：测试

**📄 tests/test_chat_stream.py**

```python
"""流式对话测试。"""

import json
from collections.abc import AsyncIterator
from itertools import cycle

import pytest
from httpx import AsyncClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.agent import llm


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    """把 SSE 文本解析成 [(event, data), ...]，忽略心跳注释。"""
    events = []
    # 事件之间以空行分隔
    for block in raw.strip().split("\n\n"):
        event, data = "message", None  # SSE 规范：没写 event: 时默认事件名是 message
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()  # 去掉前缀 "event:"（6 个字符）
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())  # 去掉前缀 "data:"（5 个字符）
        # 心跳 ": ping" 只有注释行，没有 data，跳过
        if data is not None:
            events.append((event, data))
    return events


async def _stream(client: AsyncClient, sid: int, content: str) -> tuple[int, list[tuple[str, dict]]]:
    """调用流式接口并读完整个响应：成功时返回解析后的事件列表，失败时返回 JSON 错误体。"""
    # client.stream：以流的方式读取响应，而不是等全部下载完；aiter_text 逐块产出文本
    async with client.stream("POST", f"/api/v1/sessions/{sid}/chat/stream", json={"content": content}) as resp:
        raw = "".join([chunk async for chunk in resp.aiter_text()])
        return resp.status_code, _parse_sse(raw) if resp.status_code == 200 else json.loads(raw)


async def _new_session(client: AsyncClient) -> int:
    """辅助函数：新建一个 study 会话，返回会话 id。"""
    return (await client.post("/api/v1/sessions", json={"mode": "study"})).json()["data"]["id"]


async def test_stream_success(auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """正常流式：事件顺序是 start → delta... → done，拼接内容完整，消息落库为完成状态。"""
    # GenericFakeChatModel：LangChain 自带的假模型，流式时按空格切分成多个 chunk，不需要真实 API
    # cycle 让它可以被调用任意多次（每次都返回同一条回复）
    fake = GenericFakeChatModel(messages=cycle([AIMessage(content="协程 是 用户态 的 轻量级 线程")]))
    # monkeypatch 在测试结束后自动恢复原函数；这里把取模型的函数换成返回假模型
    monkeypatch.setattr(llm, "get_chat_model", lambda *a, **k: fake)
    sid = await _new_session(auth_client)

    status, events = await _stream(auth_client, sid, "什么是协程")
    assert status == 200
    names = [e for e, _ in events]
    assert names[0] == "start" and names[-1] == "done"
    text = "".join(d["text"] for e, d in events if e == "delta")
    assert text == "协程 是 用户态 的 轻量级 线程"

    msgs = (await auth_client.get(f"/api/v1/sessions/{sid}/messages")).json()["data"]["items"]
    # 最后一条是 AI 消息：内容和推送的一致，status 0 = 完成
    assert msgs[-1]["content"] == text and msgs[-1]["status"] == 0
    assert msgs[-1]["meta"]["first_token_ms"] is not None


async def test_stream_session_not_found(auth_client: AsyncClient) -> None:
    """会话不存在时，在推流开始前就返回 404 JSON，而不是 200 + error 事件。"""
    status, body = await _stream(auth_client, 9999, "hi")
    assert status == 404  # 依赖中校验失败，返回普通 JSON 错误
    assert body["error"] == "NOT_FOUND"


async def test_stream_llm_error(auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """模型输出一半后报错：前端收到 error 事件，消息落库为失败状态并保留已生成的部分。"""

    class Broken(GenericFakeChatModel):
        """模拟上游中途出错的模型：先吐出一个片段，再抛异常。"""

        async def _astream(self, *args, **kwargs) -> AsyncIterator[ChatGenerationChunk]:
            """覆盖 LangChain 内部的流式钩子，astream() 最终会调用它。"""
            yield ChatGenerationChunk(message=AIMessageChunk(content="半句"))
            raise RuntimeError("upstream 500")

    monkeypatch.setattr(llm, "get_chat_model", lambda *a, **k: Broken(messages=iter([])))
    sid = await _new_session(auth_client)

    status, events = await _stream(auth_client, sid, "hi")
    # 出错时已经在推流了，所以状态码仍是 200，错误通过最后一个事件表达
    assert status == 200
    assert events[-1] == ("error", {"error": "LLM_ERROR", "message": "AI 服务暂时不可用，请稍后再试"})
    msgs = (await auth_client.get(f"/api/v1/sessions/{sid}/messages")).json()["data"]["items"]
    # status 2 = 失败：不是用户主动断开，所以即使有部分内容也算失败
    assert msgs[-1]["status"] == 2 and msgs[-1]["content"] == "半句"
```

---

## ✅ 验收标准

1. `uv run pytest -v` 全部通过
2. 使用真实模型时，curl 能看到文字**逐段**出现，而不是最后一次性输出
3. 中途 Ctrl+C 后，数据库里的消息保存了已生成的部分，`meta.error = CLIENT_DISCONNECTED`
4. 统计平均首字延迟：
   ```sql
   SELECT avg((meta->>'first_token_ms')::int) AS avg_ttft_ms,
          avg((meta->>'latency_ms')::int)     AS avg_total_ms
   FROM chat_messages WHERE role='assistant' AND status=0;
   ```

> 💡 前端到这一课就可以做出完整的聊天界面了。需要时告诉我“生成第 10 课的前端代码”。

---

## 🤔 思考题

1. 为什么不能在 `stream()` 生成器的第一行再去校验会话是否存在？
2. 如果服务要部署多个实例，并且需要支持“刷新页面后继续接收正在生成的内容”，SSE 的连接断了怎么办？（提示：生成任务与连接解耦，用 Redis Stream 缓存事件，按 `Last-Event-ID` 续传）
3. 去掉 `CancelScope(shield=True)`，用户中途断开时会发生什么？
