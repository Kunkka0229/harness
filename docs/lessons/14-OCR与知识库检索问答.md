# 第 14 课：扫描件 OCR + 知识库检索 + 带引用的 RAG 问答

> 预计用时：90 分钟

---

## 🎯 本课目标

- 扫描版 PDF 自动走 **PaddleOCR**（本地运行，免费，不需要 Key）
- 实现向量检索：`GET /knowledge/search`
- 对话时自动检索用户的知识库，把命中的片段放进提示词，回答中**标注引用来源**
- 支持“针对某个附件提问”（只在指定文件中检索）
- 检索失败时**自动降级**，不影响正常对话

---

## 📖 概念

### 1. 为什么 OCR 只能在 worker 里运行？

| | 数据 |
|---|---|
| PaddleOCR 初始化 | 约 30 秒（首次还需要下载模型），占用内存约 1GB |
| 单页识别 | CPU 上大约 2~10 秒 |

如果在 Web 进程中 `import paddleocr`，服务启动会变慢，内存也会翻倍。所以：

- OCR 模块**只在需要时才 import**（延迟导入）
- 每个 worker 进程**只初始化一次**模型（`lru_cache`）
- 生产环境给 rag 队列单独部署 worker 机器（有 GPU 更好）

### 2. 向量检索的 SQL

```sql
SELECT id, content, 1 - (embedding <=> :query_vec) AS score   -- <=> 是余弦距离运算符
FROM knowledge_chunks
WHERE user_id = :uid                                            -- 数据隔离
ORDER BY embedding <=> :query_vec                               -- 按距离排序 → 会走 HNSW 索引
LIMIT 5;
```

⚠️ **过滤 + HNSW 的坑**：HNSW 默认只取最近的 40 个候选（`ef_search`），**然后才**应用 WHERE 过滤。如果这 40 个候选大部分属于其他用户，过滤后可能只剩下 1~2 条，甚至一条都没有。pgvector 0.8 提供了**迭代扫描**：候选不够时继续往下找。

```sql
SET LOCAL hnsw.iterative_scan = relaxed_order;
```

### 3. RAG 提示词的结构

```
<knowledge>
[1] 来源：张三简历.pdf
    3 年 Python 后端经验，主导过订单系统重构……
[2] 来源：MVCC 笔记.md
    PostgreSQL 用元组版本实现快照隔离……
</knowledge>
请优先依据 <knowledge> 中的资料回答，引用时用 [编号] 标注；资料中没有的内容要如实说明。
```

**相似度阈值**：分数太低的片段宁可不要。塞入不相关的内容，反而会误导模型。

---

## 🛠 动手步骤

### 第 1 步：OCR 模块

PaddleOCR 已经在你的 pyproject 中了（`paddleocr`、`paddlepaddle`）。

**📄 app/rag/ocr.py**

```python
"""扫描版 PDF OCR：PyMuPDF 把每页渲染成图片 → PaddleOCR 识别 → 拼接全文。
只在 Celery worker 中被调用；paddleocr 是延迟导入的，Web 进程不会加载它。"""

from functools import lru_cache

import numpy as np
import pymupdf
from loguru import logger

RENDER_DPI = 150  # 识别效果与速度的折中
MAX_OCR_PAGES = 30  # 页数上限：防止一份 500 页的扫描件把 worker 占用几个小时


# 无参函数 + lru_cache：第一次调用后把结果缓存起来，相当于“进程级懒加载单例”
@lru_cache(maxsize=1)
def _get_ocr():
    """每个进程只初始化一次（加载模型约 30 秒）。"""
    from paddleocr import PaddleOCR  # 延迟导入

    logger.info("初始化 PaddleOCR ...")
    return PaddleOCR(
        lang="ch",  # 中英文混合
        use_doc_orientation_classify=False,  # 关闭文档方向分类、扭曲矫正：PDF 渲染出来的页面都是正的
        use_doc_unwarping=False,
        use_textline_orientation=False,  # 关闭文本行方向分类：同理，省掉一个模型，更快
    )


def _render_pages(data: bytes) -> list[np.ndarray]:
    """把 PDF 前 MAX_OCR_PAGES 页渲染成 numpy 图像数组（高 × 宽 × RGB），供 OCR 识别。"""
    images = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page in list(doc)[:MAX_OCR_PAGES]:
            pix = page.get_pixmap(dpi=RENDER_DPI)
            # samples 是连续的原始像素字节；frombuffer 零拷贝转数组，再 reshape 成 (高, 宽, 通道数)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            images.append(img[:, :, :3] if pix.n == 4 else img)  # 去掉 alpha 通道
    return images


def ocr_pdf(data: bytes) -> str:
    """对扫描版 PDF 逐页 OCR，页与页之间用空行分隔；由 parser.extract_text 在判定为扫描件时调用。"""
    ocr = _get_ocr()
    pages: list[str] = []
    for i, img in enumerate(_render_pages(data), start=1):
        # predict 支持批量输入，返回列表；这里每次只传一张图，所以取 [0]
        result = ocr.predict(img)[0]
        pages.append("\n".join(result["rec_texts"]))
        logger.info("OCR 第 {} 页完成，{} 行", i, len(result["rec_texts"]))
    return "\n\n".join(p for p in pages if p)  # 跳过没识别出文字的空白页
```

| 代码 | 讲解 |
|---|---|
| `from paddleocr import ...` 写在函数内部 | 延迟导入：只有真正调用 OCR 时才会加载 paddle |
| `get_pixmap(dpi=150)` | PDF 页面 → 位图；`pix.samples` 是原始像素字节，用 numpy 转成 (高, 宽, 通道) 数组，PaddleOCR 可以直接接收 |
| `result["rec_texts"]` | PaddleOCR 3.x 的返回格式：识别出的每一行文字（2.x 的格式完全不同，网上很多旧教程已经不适用了） |

然后修改 `app/rag/parser.py` 中的 `extract_text` 函数，把抛出异常改为调用 OCR：

```python
def extract_text(data: bytes, ext: str) -> str:
    """对外入口：解析出文本；扫描件自动走 OCR。"""
    doc = parse_document(data, ext)
    if doc.is_scanned:
        from app.rag.ocr import ocr_pdf  # 延迟导入：Web 进程永远不会走到这里

        # OCR 结果同样要走一遍清洗，和普通解析的文本保持一致
        return normalize(ocr_pdf(data))
    return doc.text
```

### 第 2 步：检索器

**📄 app/rag/retriever.py**

```python
"""向量检索：按用户隔离，可限定分类或指定文件，带相似度阈值。"""

from dataclasses import dataclass

from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeChunk
from app.rag import embedder

MIN_SCORE = 0.35  # 余弦相似度阈值：低于它的片段视为不相关。不同 Embedding 模型要分别调整


@dataclass
class Hit:
    """一条检索命中：切片信息 + 相似度分数（0~1，越大越相似）。"""

    chunk_id: int
    resource_id: int
    file_name: str
    content: str
    score: float


async def has_knowledge(db: AsyncSession, user_id: int) -> bool:
    """用户还没有任何知识库内容时，跳过检索（省一次 Embedding 调用）。"""
    # SELECT EXISTS(...)：找到一行就停止扫描，比 COUNT(*) 快得多
    return bool(await db.scalar(select(exists().where(KnowledgeChunk.user_id == user_id))))


async def search(
    db: AsyncSession,
    user_id: int,
    query: str,
    top_k: int = 5,
    resource_ids: list[int] | None = None,
    categories: list[str] | None = None,
    min_score: float = MIN_SCORE,
) -> list[Hit]:
    """在当前用户的切片中做向量检索，返回分数不低于 min_score 的前 top_k 条。"""
    # 通过模块属性 embedder.embed_query 调用（而不是 from 导入函数），测试 monkeypatch 才能替换它
    query_vec = await embedder.embed_query(query)
    distance = KnowledgeChunk.embedding.cosine_distance(query_vec)

    # user_id 过滤是数据隔离的底线：无论其他条件怎么传，都只能查到自己的切片
    stmt = select(KnowledgeChunk, distance.label("distance")).where(KnowledgeChunk.user_id == user_id)
    if resource_ids:
        stmt = stmt.where(KnowledgeChunk.resource_id.in_(resource_ids))
    if categories:
        stmt = stmt.where(KnowledgeChunk.doc_category.in_(categories))

    # 过滤条件 + HNSW：开启迭代扫描，候选不够时继续往下找（pgvector ≥ 0.8）
    await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    rows = (await db.execute(stmt.order_by(distance).limit(top_k))).all()

    # 每行是 (KnowledgeChunk 对象, 距离) 元组；距离转成相似度，保留 4 位小数
    hits = [
        Hit(chunk.id, chunk.resource_id, chunk.file_name, chunk.content, round(1 - dist, 4))
        for chunk, dist in rows
    ]
    # 阈值在 Python 里过滤（原因见下方表格），所以返回条数可能少于 top_k
    return [h for h in hits if h.score >= min_score]
```

| 代码 | 讲解 |
|---|---|
| `cosine_distance(vec)` | pgvector 提供的 SQLAlchemy 方法，生成 `embedding <=> :vec` |
| `score = 1 - distance` | 余弦距离的取值范围是 [0, 2]，转成更直观的“相似度”（越大越相似） |
| `SET LOCAL` | 只在当前事务内生效，不会影响连接池里其他请求 |
| 先排序、限量，再过滤阈值 | 阈值不能写进 WHERE，否则会让 HNSW 索引失效 |

### 第 3 步：检索接口

**📄 app/api/routes/knowledge.py**

```python
"""知识库检索接口（调试、前端“搜索我的资料”功能都会用到）。"""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.deps import CurrentUser, DbSession
from app.rag import retriever
from app.schemas.common import ApiResponse, ok

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


class HitOut(BaseModel):
    """检索结果的响应模型：字段和 retriever.Hit 一一对应，用于生成接口文档和校验输出。"""

    chunk_id: int
    resource_id: int
    file_name: str
    content: str
    score: float


@router.get("/search", response_model=ApiResponse[list[HitOut]], summary="检索我的知识库")
async def search(
    user: CurrentUser,
    db: DbSession,
    # 限制查询长度：太长的文本 Embedding 成本高，也可能超过模型输入上限
    q: Annotated[str, Query(min_length=1, max_length=500)],
    top_k: Annotated[int, Query(ge=1, le=20)] = 5,  # 上限 20，防止一次拉取过多数据
):
    """检索当前用户的知识库，返回最相似的 top_k 个片段及分数。"""
    # min_score=0：调试接口不做阈值过滤，方便观察每个片段的真实分数、调参
    hits = await retriever.search(db, user.id, q, top_k=top_k, min_score=0)
    # dataclass 实例的 __dict__ 就是字段字典，交给 HitOut 校验序列化
    return ok([h.__dict__ for h in hits])
```

**📄 app/api/router.py**

```python
"""业务路由汇总：所有 /api/v1 下的路由都在这里注册。"""

from fastapi import APIRouter

from app.api.routes import auth, files, knowledge, prompts, sessions, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(sessions.router)
api_router.include_router(files.router)
api_router.include_router(prompts.router)
api_router.include_router(knowledge.router)  # 本课新增：/api/v1/knowledge/*
```

### 第 4 步：把检索结果放进系统提示词

**📄 app/agent/context.py**

```python
"""组装系统提示词：模板管理(11) + 用户画像(12) + 知识库检索(14)。"""

from dataclasses import dataclass, field

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.agents import AGENTS, MODE_AGENT
from app.agent.prompt_render import profile_variables, render_template, wrap_user_data
from app.agent.prompts import DEFAULT_SYSTEM_PROMPTS
from app.core.redis import redis_client
from app.models import ChatSession, User
from app.rag import retriever
from app.services.profile_service import ProfileService
from app.services.prompt_service import PromptService


@dataclass
class PromptBundle:
    """build_system_prompt 的返回值：系统提示词 + 引用来源列表。"""

    system: str
    # 可变默认值必须用 default_factory，否则所有实例会共享同一个列表
    sources: list[dict] = field(default_factory=list)  # 引用来源，回传给前端展示


def _format_knowledge(hits: list[retriever.Hit]) -> str:
    """把命中片段格式化成带编号的 <knowledge> 块，并附上引用规则说明。"""
    # 编号从 1 开始，和 sources 里的 index 对应，模型回答里的 [1] 前端才能对上来源
    blocks = "\n".join(f"[{i}] 来源：{h.file_name}\n{h.content}" for i, h in enumerate(hits, start=1))
    return (
        f"<knowledge>\n{blocks}\n</knowledge>\n"
        "请优先依据 <knowledge> 中的资料回答，引用时用 [编号] 标注来源；资料中没有的内容要如实说明，不要编造。"
    )


async def _retrieve(db: AsyncSession, user: User, query: str, resource_ids: list[int]) -> list[retriever.Hit]:
    """检索失败（如 Embedding 服务不可用）时降级为不使用知识库，不影响正常对话。"""
    try:
        # SAVEPOINT：检索中途出错只回滚这一小段。
        # 不能用 db.rollback()：它会让会话里所有 ORM 对象（包括刚写入的消息）失效，
        # 之后再访问 ai_msg.id 会触发隐式查询，在异步模式下直接报错
        async with db.begin_nested():
            if not await retriever.has_knowledge(db, user.id):
                return []
            # 空列表转成 None：表示“不限定文件”，在全部知识库中检索
            return await retriever.search(db, user.id, query, top_k=5, resource_ids=resource_ids or None)
    # 故意捕获所有异常：检索只是锦上添花，任何错误都不能让整个对话失败
    except Exception:
        logger.exception("知识库检索失败，降级为无知识库对话")
        return []


async def build_system_prompt(
    db: AsyncSession, user: User, session: ChatSession, user_input: str, resource_ids: list[int] | None = None
) -> PromptBundle:
    """按“模板 → 用户画像 → 知识库”的顺序拼出系统提示词；ChatService.prepare 调用。"""
    agent = MODE_AGENT.get(session.mode, "study_tutor")  # 会话模式 → 智能体，未知模式回退到学习导师
    template = await PromptService(db, redis_client).render(agent, AGENTS[agent]["scene"])
    # 数据库里没有配置模板时，回退到代码内置的默认提示词
    template = template or DEFAULT_SYSTEM_PROMPTS.get(session.mode, DEFAULT_SYSTEM_PROMPTS["study"])

    variables = profile_variables(await ProfileService(db, user).get())
    parts = [render_template(template, variables), wrap_user_data(variables)]

    # 用本轮用户输入作为检索词；指定了附件时只在这些文件里检索
    hits = await _retrieve(db, user, user_input, resource_ids or [])
    if hits:
        parts.append(_format_knowledge(hits))

    # 只回传元数据（不含片段全文），减小 SSE 事件和 meta 字段的体积
    sources = [{"index": i, "file_name": h.file_name, "resource_id": h.resource_id, "score": h.score}
               for i, h in enumerate(hits, start=1)]
    return PromptBundle(system="\n\n".join(parts), sources=sources)
```

### 第 5 步：ChatService 支持附件和引用来源（最终版）

**📄 app/services/chat_service.py**

```python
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

DEFAULT_TITLE = "新对话"  # 新建会话的默认标题；首轮对话时自动替换成用户问题的前 30 个字


@dataclass
class ChatContext:
    """prepare 的产物，交给 complete / stream 使用：会话、两条消息、发给模型的消息列表、引用来源。"""

    session: ChatSession
    user_msg: ChatMessage
    ai_msg: ChatMessage
    messages: list[BaseMessage]
    sources: list[dict] = field(default_factory=list)


class ChatService:
    """对话业务服务：每个请求创建一个实例，绑定当前数据库会话和登录用户。"""

    def __init__(self, db: AsyncSession, user: User) -> None:
        """保存依赖；由路由函数用注入的 db / user 构造。"""
        self.db = db
        self.user = user

    async def prepare(self, session_id: int, req: ChatRequest) -> ChatContext:
        """校验会话和附件 → 读取历史 → 写入用户消息和 AI 占位消息 → 组装发给模型的消息。"""
        # SessionService.get 会校验会话归属，访问别人的会话直接 404
        session = await SessionService(self.db, self.user).get(session_id)
        attachments = await self._load_attachments(req.attachment_ids)
        history = await load_history(self.db, session_id)  # 必须在插入本轮消息之前读取

        user_msg = ChatMessage(
            session_id=session_id, user_id=self.user.id, role=Role.USER,
            content=req.content, attachments=attachments,
        )
        ai_msg = ChatMessage(
            session_id=session_id, user_id=self.user.id, role=Role.ASSISTANT,
            content="", status=MessageStatus.STREAMING,  # 先占位：前端提前拿到 message_id，异常中断也有记录
        )
        self.db.add_all([user_msg, ai_msg])
        if session.title == DEFAULT_TITLE:
            session.title = req.content[:30]
        # 用数据库的 now() 而不是 Python 时间：以数据库时钟为准，会话列表按它排序
        session.updated_at = func.now()
        await self.db.commit()

        # 消息已提交后再检索：检索内部用 SAVEPOINT，出错也不会影响已经写入的消息
        bundle = await build_system_prompt(self.db, self.user, session, req.content, req.attachment_ids)
        messages = build_messages(bundle.system, history, req.content)
        return ChatContext(session, user_msg, ai_msg, messages, bundle.sources)

    async def complete(self, ctx: ChatContext) -> ChatMessage:
        """非流式：一次性拿到完整回复。"""
        start = time.perf_counter()  # 单调时钟，专门用来测耗时，不受系统时间调整影响
        try:
            resp = await llm.get_chat_model().ainvoke(ctx.messages)
        # 没配置 Key 等已知错误：标记失败后原样抛出，由全局异常处理器返回 503
        except ServiceUnavailableError:
            await self._finish(ctx.ai_msg, "", MessageStatus.FAILED, {"error": "LLM_NOT_CONFIGURED"})
            raise
        except Exception as exc:
            logger.exception("大模型调用失败")
            await self._finish(ctx.ai_msg, "", MessageStatus.FAILED, {"error": type(exc).__name__})
            # 对外只给统一的友好提示，不泄露底层异常细节；from exc 保留原始异常链便于排查
            raise ServiceUnavailableError("AI 服务暂时不可用，请稍后再试", error="LLM_ERROR") from exc

        meta = {
            "model": settings.llm_model,
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "usage": resp.usage_metadata or {},
            "sources": ctx.sources,
        }
        return await self._finish(ctx.ai_msg, str(resp.content), MessageStatus.DONE, meta)

    async def stream(self, ctx: ChatContext) -> AsyncIterator[ServerSentEvent]:
        """流式：逐块推送 SSE 事件；无论怎么结束，最后都把结果落库。"""
        # 第一个事件就带上 sources：前端可以在回答出来之前先展示引用的资料
        yield ServerSentEvent(event="start", data={
            "user_message_id": ctx.user_msg.id, "message_id": ctx.ai_msg.id, "sources": ctx.sources,
        })

        start = time.perf_counter()
        parts: list[str] = []
        usage: dict = {}
        first_token_ms: int | None = None
        error: str | None = None
        try:
            async for chunk in llm.get_chat_model().astream(ctx.messages):
                # token 用量通常只在最后一个 chunk 里出现
                if chunk.usage_metadata:
                    usage = dict(chunk.usage_metadata)
                # content 也可能是多模态的列表结构，这里只处理纯文本
                text = chunk.content if isinstance(chunk.content, str) else ""
                if not text:
                    continue
                if first_token_ms is None:
                    # 首字延迟（TTFT）：衡量流式体验最关键的指标
                    first_token_ms = int((time.perf_counter() - start) * 1000)
                parts.append(text)
                yield ServerSentEvent(event="delta", data={"text": text})
        # 客户端断开连接时框架会取消这个生成器：记录原因后必须重新抛出，不能吞掉取消信号
        except asyncio.CancelledError:
            error = "CLIENT_DISCONNECTED"
            raise
        except ServiceUnavailableError as exc:
            error = exc.error
            yield ServerSentEvent(event="error", data={"error": exc.error, "message": exc.message})
        except Exception:
            logger.exception("流式生成失败")
            error = "LLM_ERROR"
            yield ServerSentEvent(event="error", data={"error": error, "message": "AI 服务暂时不可用，请稍后再试"})
        finally:
            content = "".join(parts)
            # 正常结束算 DONE；用户中途断开但已经生成了部分内容，也保存为 DONE（保留已有回答）
            status = MessageStatus.DONE if (error is None or (error == "CLIENT_DISCONNECTED" and content)) else MessageStatus.FAILED
            meta = {
                "model": settings.llm_model,
                "latency_ms": int((time.perf_counter() - start) * 1000),
                "first_token_ms": first_token_ms,
                "usage": usage,
                "sources": ctx.sources,
                **({"error": error} if error else {}),  # 有错误时才加 error 字段
            }
            # 屏蔽取消：客户端已断开时，任务处于“被取消”状态，不加保护的话落库的 await 会被立即打断
            with anyio.CancelScope(shield=True):
                await self._finish(ctx.ai_msg, content, status, meta)
            logger.info("流式对话结束 msg={} status={} ttft={}ms", ctx.ai_msg.id, status.name, first_token_ms)

        # 出错时已经发过 error 事件，不再发 done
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
        """把 AI 消息更新为最终内容和状态并提交；complete 和 stream 结束时都调用它。"""
        msg.content, msg.status, msg.meta = content, status, meta
        await self.db.commit()
        await self.db.refresh(msg)  # 重新加载数据库生成的字段（如 updated_at），供响应序列化
        return msg
```

和第 10 课相比的变化：

| 变化 | 说明 |
|---|---|
| `_load_attachments` | 附件 id 必须属于当前用户（防越权），否则返回 404 |
| `build_system_prompt` 返回 `PromptBundle` | 同时带回引用来源 |
| `start` 事件中带上 `sources` | 前端可以在回答上方先展示“参考了哪些资料” |
| `meta["sources"]` | 落库保存，翻看历史记录时也能显示引用 |

### 第 6 步：测试

**📄 tests/test_rag_chat.py**

```python
"""检索与 RAG 对话测试（假 Embedding + 假大模型）。"""

import hashlib
from itertools import cycle

import pytest
from httpx import AsyncClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.agent import llm
from app.core.config import settings
from app.db.session import SessionLocal
from app.rag import embedder, pipeline
from app.services.storage import storage


def _vec(text: str) -> list[float]:
    """假 Embedding：按关键词生成向量 —— 含 MVCC 的文本彼此相似，与其他文本不相似。"""
    base = [0.0] * settings.embedding_dims
    if "MVCC" in text:
        base[0] = 1.0  # 所有含 MVCC 的文本向量完全相同 → 余弦相似度 = 1
    else:
        # 其他文本按哈希落到第 1~50 维中的某一维，和 MVCC 向量正交 → 相似度 = 0，必然低于阈值
        h = hashlib.sha256(text.encode()).digest()
        base[1 + h[0] % 50] = 1.0
    return base


@pytest.fixture
def fake_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    """替换入库和检索用到的 Embedding，测试不调用真实接口。"""

    async def _embed(texts: list[str]) -> list[list[float]]:
        """假的 embed_texts：用 _vec 生成可控的向量。"""
        return [_vec(t) for t in texts]

    # embed_query 内部调用的是 embedder 模块里的 embed_texts，替换这里检索也一起生效
    monkeypatch.setattr(embedder, "embed_texts", _embed)
    monkeypatch.setattr(pipeline, "embed_texts", _embed)


@pytest.fixture
def spy_llm(monkeypatch: pytest.MonkeyPatch) -> list:
    """用假模型替换真实大模型，并记录每次调用收到的消息列表，方便断言系统提示词内容。"""
    captured: list = []

    class Spy(GenericFakeChatModel):
        """在 LangChain 自带的假模型上包一层“间谍”，拦截 ainvoke 的入参。"""

        async def ainvoke(self, messages, *a, **k):  # type: ignore[override]
            """记录入参后交给父类，返回预设的回复。"""
            captured.append(messages)
            return await super().ainvoke(messages, *a, **k)

    # GenericFakeChatModel 按顺序从 messages 迭代器里取回复；cycle 让它无限重复，调用多少次都不会耗尽
    monkeypatch.setattr(llm, "get_chat_model", lambda *a, **k: Spy(messages=cycle([AIMessage(content="见 [1]")])))
    return captured


async def _ingest(client: AsyncClient, name: str, content: str) -> int:
    """测试辅助：通过接口上传文本文件，再同步执行入库流水线，返回资源 id。"""
    await storage.ensure_bucket()
    rid = (await client.post("/api/v1/files", files={"file": (name, content.encode())})).json()["data"]["file"]["id"]
    # 上传接口只投递任务（测试中被 enqueued 夹具拦截），这里手动跑一遍入库
    async with SessionLocal() as db:
        await pipeline.ingest_resource(db, rid)
    return rid


async def test_search(auth_client: AsyncClient, fake_embed: None) -> None:
    """检索接口：含 MVCC 的问题应该排在第一位命中 pg.md，且分数接近 1。"""
    await _ingest(auth_client, "pg.md", "PostgreSQL 的 MVCC 通过元组版本实现快照隔离。")
    await _ingest(auth_client, "cook.md", "红烧肉要先焯水再炒糖色。")
    hits = (await auth_client.get("/api/v1/knowledge/search", params={"q": "讲讲 MVCC"})).json()["data"]
    assert hits[0]["file_name"] == "pg.md" and hits[0]["score"] > 0.99


async def test_rag_chat_with_sources(auth_client: AsyncClient, fake_embed: None, spy_llm: list) -> None:
    """RAG 对话：命中的片段进入系统提示词，引用来源保存到 AI 消息的 meta 中。"""
    await _ingest(auth_client, "pg.md", "PostgreSQL 的 MVCC 通过元组版本实现快照隔离。")
    sid = (await auth_client.post("/api/v1/sessions", json={"mode": "study"})).json()["data"]["id"]
    msg = (await auth_client.post(f"/api/v1/sessions/{sid}/chat", json={"content": "MVCC 是什么"})).json()["data"]

    # spy_llm[0] 是第一次调用的消息列表，[0] 是其中第一条（系统消息）
    system = spy_llm[0][0].content
    assert "<knowledge>" in system and "元组版本" in system
    assert msg["meta"]["sources"][0]["file_name"] == "pg.md"


async def test_irrelevant_knowledge_filtered(auth_client: AsyncClient, fake_embed: None, spy_llm: list) -> None:
    """知识库里只有不相关的内容时，相似度低于阈值，不应放进提示词。"""
    await _ingest(auth_client, "cook.md", "红烧肉要先焯水再炒糖色。")
    sid = (await auth_client.post("/api/v1/sessions", json={"mode": "study"})).json()["data"]["id"]
    await auth_client.post(f"/api/v1/sessions/{sid}/chat", json={"content": "MVCC 是什么"})
    assert "<knowledge>" not in spy_llm[0][0].content  # 低于阈值的片段不放进提示词


async def test_attachment_scope_and_isolation(auth_client: AsyncClient, fake_embed: None, spy_llm: list) -> None:
    """指定附件提问：自己的附件正常对话；不存在或不属于自己的附件返回 404。"""
    rid = await _ingest(auth_client, "pg.md", "PostgreSQL 的 MVCC 通过元组版本实现快照隔离。")
    sid = (await auth_client.post("/api/v1/sessions", json={"mode": "study"})).json()["data"]["id"]
    resp = await auth_client.post(f"/api/v1/sessions/{sid}/chat", json={"content": "MVCC", "attachment_ids": [rid]})
    assert resp.status_code == 200
    resp = await auth_client.post(f"/api/v1/sessions/{sid}/chat", json={"content": "MVCC", "attachment_ids": [9999]})
    assert resp.status_code == 404  # 不存在 / 不属于自己的附件


async def test_retrieval_failure_degrades(auth_client: AsyncClient, fake_embed: None, spy_llm: list, monkeypatch) -> None:
    """Embedding 服务故障时，非流式和流式对话都应降级为无知识库对话，照常返回。"""
    await _ingest(auth_client, "pg.md", "PostgreSQL 的 MVCC 通过元组版本实现快照隔离。")

    async def boom(text: str) -> list[float]:
        """模拟 Embedding 服务不可用。"""
        raise RuntimeError("embedding service down")

    # 入库完成后才替换 embed_query：只让检索阶段失败
    monkeypatch.setattr(embedder, "embed_query", boom)
    sid = (await auth_client.post("/api/v1/sessions", json={"mode": "study"})).json()["data"]["id"]
    resp = await auth_client.post(f"/api/v1/sessions/{sid}/chat", json={"content": "MVCC 是什么"})
    assert resp.status_code == 200  # 检索挂了，对话照常进行
    # 流式接口同样要能降级（会访问 ai_msg.id，能验证 ORM 对象没有失效）
    # client.stream 以流的方式读取响应，aiter_text 逐段拿到 SSE 文本，拼起来再断言
    async with auth_client.stream("POST", f"/api/v1/sessions/{sid}/chat/stream", json={"content": "MVCC"}) as r:
        body = "".join([c async for c in r.aiter_text()])
    assert r.status_code == 200 and "event: done" in body


def test_ocr_scanned_pdf() -> None:
    """真实 OCR：未安装 paddleocr 时自动跳过。首次运行会下载模型，耗时约 30~60 秒。"""
    pytest.importorskip("paddleocr")  # 导入失败时把本测试标记为 skipped，而不是报错
    import pymupdf

    from app.rag.parser import extract_text

    doc = pymupdf.open()
    page = doc.new_page()
    # 用一张图片“盖住”页面，模拟扫描件：页面上没有可选中的文字
    src = pymupdf.open()
    src.new_page().insert_text((72, 100), "PostgreSQL MVCC snapshot isolation", fontsize=20)
    pix = src[0].get_pixmap(dpi=150)  # 把带文字的页渲染成位图
    page.insert_image(page.rect, pixmap=pix)  # 位图铺满整页：肉眼看得到字，但 get_text 抽不出来

    # 走完整的 extract_text：先判定为扫描件，再自动转 OCR
    assert "MVCC" in extract_text(doc.tobytes(), ".pdf")
```

---

## ✅ 验收标准

1. `uv run pytest -v` 全部通过（`test_ocr_scanned_pdf` 首次运行会下载模型，比较慢）
2. 用真实 Key：上传你的简历 → 等待 `parse_status=done` → 在 study 模式下问“根据我的简历，我适合投什么岗位？”，回答中会出现 `[1]` 这样的引用
3. 调用 `/knowledge/search?q=项目经历`，查看每个片段的 score，体会阈值 `MIN_SCORE` 应该设多少合适
4. 用手机拍一页书，转成 PDF 后上传，worker 日志中能看到 `OCR 第 1 页完成`
5. 查看检索 SQL 有没有走 HNSW 索引（需要数据量较大时才明显）：
   ```sql
   EXPLAIN SELECT id FROM knowledge_chunks WHERE user_id=1
   ORDER BY embedding <=> (SELECT embedding FROM knowledge_chunks LIMIT 1) LIMIT 5;
   ```

> 💡 到这一课，前端可以做“上传资料 + 解析进度 + 带引用的回答”了。需要时告诉我“生成第 14 课的前端代码”。

---

## 🤔 思考题

1. 用户问“它的缺点是什么？”，直接用这句话去检索效果会很差。为什么？怎么改进？（提示：结合历史对话改写查询 —— Query Rewriting）
2. 纯向量检索对“订单号 A2026-0001”这类精确词匹配效果不好。怎么结合 PG 的全文检索做**混合检索**？
3. top_k 设成 20，把所有片段都塞给模型，会有什么问题？
