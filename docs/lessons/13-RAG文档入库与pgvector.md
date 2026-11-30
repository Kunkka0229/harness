# 第 13 课：RAG 入库 — 文档解析、递归切片、Embedding、pgvector、异步入库

> 预计用时：120 分钟（本课内容最多，可以分两次完成）

---

## 🎯 本课目标

- 上传简历或学习资料后，**自动在后台**完成：解析 → 清洗 → 分类 → 切片 → 向量化 → 写入 pgvector
- 用 **pgvector** 而不是 Qdrant 等独立向量库：少维护一个服务，向量和业务数据可以在同一个事务里处理
- 把 RAG 拆成可以独立测试的模块：`parser` / `chunker` / `classifier` / `embedder` / `pipeline`
- 用 Celery 异步执行，带**失败重试**和**状态追踪**

---

## 📖 概念

### 1. RAG 是什么？

RAG（Retrieval-Augmented Generation，检索增强生成）：先从知识库中**检索**出和问题相关的资料，再连同问题一起交给大模型**生成**回答。

```
入库（本课）：  文档 → 解析成文本 → 切成小块 → 每块转成向量 → 存入向量库
检索（第 14 课）：问题 → 转成向量 → 在向量库中找最相似的 K 块 → 拼进提示词 → 大模型回答
```

### 2. 向量（Embedding）

Embedding 模型把一段文字转换成一个固定长度的浮点数组（本课是 1024 维）。**语义越接近，向量的夹角越小**：

```
"Python 的 GIL"      → [0.12, -0.03, 0.88, ...]
"全局解释器锁"        → [0.11, -0.02, 0.86, ...]   ← 余弦相似度很高
"今天天气不错"        → [-0.5, 0.71, 0.02, ...]    ← 余弦相似度很低
```

### 3. 为什么要切片？

| 不切片（整篇文档一个向量） | 切片 |
|---|---|
| 一个向量要概括几十页的内容，语义被稀释，检索不准 | 每块只讲一件事，检索精准 |
| 命中后要把整篇文档塞给模型，费用高，还可能超出上下文长度 | 只把命中的几块交给模型 |

**递归切片**：按优先级尝试分隔符 —— 先按一级标题切，切出来还太大，再按二级标题切……一直降级到段落、句子，最后才按字符硬切。这样能最大限度地保留文档结构。

### 4. pgvector vs Qdrant

| | pgvector | Qdrant |
|---|---|---|
| 部署 | PG 的一个扩展，你的镜像里已经有了 | 独立服务 |
| 和业务数据的关系 | 同库同事务：删除资源时，切片通过外键级联删除 | 需要自己维护两边数据的一致性 |
| 按用户过滤 | 普通的 `WHERE user_id = ?` | payload filter |
| 适用规模 | 千万级以内表现很好（HNSW 索引） | 亿级以上、复杂过滤场景更有优势 |

中小规模的企业项目选 pgvector 越来越普遍（Supabase、Dify 都支持）。

---

## 🛠 动手步骤

### 第 1 步：安装依赖

```bash
uv add pgvector langchain-text-splitters openai pymupdf python-docx
```

> `openai` 是 OpenAI 官方 SDK，这里用它调用百炼的 Embedding 接口（兼容 OpenAI 协议）；`pymupdf` 和 `python-docx` 你的 pyproject 里已经有了。

### 第 2 步：配置

在 `app/core/config.py` 的 `Settings` 类中，大模型那一段**之后**追加：

```python
    # ---------- Embedding ----------
    # 向量模型名（阿里百炼）；换模型通常也要换维度，并重新向量化已有数据
    embedding_model: str = "text-embedding-v4"
    # 向量维度：必须和数据库 vector(N) 列的 N 一致，否则写入时报错
    embedding_dims: int = 1024
    embedding_api_key: str = ""  # 留空则复用 llm_api_key
    embedding_base_url: str = ""  # 留空则复用 llm_base_url
```

### 第 3 步：切片表

**📄 app/models/knowledge.py**

```python
"""知识库切片：文本 + 向量。"""

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import settings
from app.db.base import Base, IdMixin, TimestampMixin


class KnowledgeChunk(IdMixin, TimestampMixin, Base):
    """知识库切片表：一行 = 一段文本 + 它的向量，检索时按 user_id 过滤后做向量相似度排序。"""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        # 名字传 None 让 SQLAlchemy 按命名约定自动生成；联合索引服务于“某用户某类文档”的过滤
        Index(None, "user_id", "doc_category"),
        # HNSW 近似最近邻索引，按余弦距离组织；没有它，每次检索都要和全表所有向量逐一计算
        Index(
            "ix_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",  # 索引类型：HNSW（图结构的近似最近邻）
            # 操作符类决定距离算法：必须和查询时用的 cosine_distance（<=>）一致，否则索引不会被用上
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        # 元组最后一个元素可以是 dict，用来传表级参数（这里是表注释）
        {"comment": "RAG 文本切片"},
    )

    # 冗余存 user_id：检索时直接 WHERE user_id = ?，不用再 JOIN resources 表做权限过滤
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    # 删除资源时，它的所有切片由数据库级联删除 —— 这正是用 pgvector 的好处
    resource_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("resources.id", ondelete="CASCADE"), index=True)
    file_name: Mapped[str] = mapped_column(String(255))  # 冗余文件名：回答时展示引用来源，不用再查 resources
    doc_category: Mapped[str] = mapped_column(String(32))  # resume / study_material / general
    chunk_index: Mapped[int] = mapped_column(Integer)  # 在原文中的顺序，从 0 开始
    content: Mapped[str] = mapped_column(Text)
    # pgvector 提供的 Vector 列类型，Python 侧用 list[float] 读写；维度在建表时固定
    embedding: Mapped[list[float]] = mapped_column(Vector(settings.embedding_dims))
```

**📄 app/models/__init__.py**

```python
"""汇总导出所有模型。Alembic 通过 import 本包来发现全部表。"""

from app.models.chat import ChatMessage, ChatSession
from app.models.knowledge import KnowledgeChunk
from app.models.profile import UserProfile
from app.models.prompt import PromptTemplate
from app.models.resource import Resource
from app.models.user import User

__all__ = ["ChatMessage", "ChatSession", "KnowledgeChunk", "PromptTemplate", "Resource", "User", "UserProfile"]
```

生成迁移：

```bash
uv run alembic revision --autogenerate -m "create knowledge chunks"
```

⚠️ **打开新生成的迁移文件，手动改两处**（autogenerate 处理不了扩展）：

1. 文件顶部的 import 区加上：
   ```python
   import pgvector.sqlalchemy
   ```
2. `upgrade()` 函数的**第一行**加上：
   ```python
   op.execute("CREATE EXTENSION IF NOT EXISTS vector")
   ```

```bash
uv run alembic upgrade head
docker exec -it harness-postgres psql -U harness -c "\d knowledge_chunks"
# embedding | vector(1024)
# "ix_knowledge_chunks_embedding_hnsw" hnsw (embedding vector_cosine_ops)
```

> 💡 以后所有迁移都可能用到 Vector 类型，可以把 `import pgvector.sqlalchemy` 也加到 `alembic/script.py.mako` 模板的 import 区，以后生成的迁移文件就自动带上了。

### 第 4 步：解析器

```bash
mkdir -p app/rag && touch app/rag/__init__.py
```

**📄 app/rag/parser.py**

```python
"""文档解析：bytes → 清洗后的纯文本。按扩展名分派解析器。"""

import io
import re
from dataclasses import dataclass

import docx
import pymupdf
from docx.oxml.ns import qn

SCANNED_AVG_CHARS = 20  # 平均每页少于 20 个字符，判定为扫描件（页面是图片）

_INVISIBLE = re.compile(r"[​‌‍﻿]")  # 零宽字符
_MULTI_SPACE = re.compile(r"[ \t　]+")  # 连续空白（含全角空格）
_MULTI_NEWLINE = re.compile(r"\n{3,}")  # 3 个及以上换行 → 压成一个空行（保留段落边界）
# 独占一行的页码；只认 1~3 位，避免把简历里单独一行的年份（如 2023）当页码删掉
_PAGE_NUMBER = re.compile(r"^\s*[-—]?\s*\d{1,3}\s*[-—]?\s*$")
# 匹配 Word 样式名里的标题级别：英文版 "Heading 1"、中文版 "标题 1"，捕获组是级别数字
_HEADING_STYLE = re.compile(r"(?:heading|标题)\s*(\d)", re.IGNORECASE)


class UnsupportedDocumentError(Exception):
    """无法解析的文档（类型不支持、扫描件暂不支持等），不需要重试。"""


@dataclass
class ParsedDocument:
    """解析结果：文本 + 页数 + 是否疑似扫描件，供 extract_text 决定后续走向。"""

    text: str
    pages: int
    is_scanned: bool = False


def normalize(text: str) -> str:
    """去零宽字符、删独立页码行、合并空白、压缩多余空行。保留段落边界（空行）。"""
    text = _INVISIBLE.sub("", text)
    lines = [ln.strip() for ln in text.splitlines()]
    # 空行要保留（段落边界），只删“非空且整行是页码”的行
    lines = [ln for ln in lines if not (ln and _PAGE_NUMBER.match(ln))]
    text = _MULTI_SPACE.sub(" ", "\n".join(lines))
    return _MULTI_NEWLINE.sub("\n\n", text).strip()


def _parse_pdf(data: bytes) -> ParsedDocument:
    """用 PyMuPDF 逐页抽取文字，并按平均每页字符数判断是否为扫描件。"""
    # stream= 直接从内存字节打开，不用落盘；with 保证文档句柄及时释放
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pages = [page.get_text("text") for page in doc]
    # 页与页之间用空行隔开，后面切片时能当作段落边界
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    avg_chars = len(text) / max(len(pages), 1)  # max(..., 1) 防止 0 页 PDF 除零
    return ParsedDocument(text=text, pages=len(pages), is_scanned=avg_chars < SCANNED_AVG_CHARS)


def _heading_level(paragraph) -> int:
    """识别 Word 标题级别：优先看样式名（Heading 1 / 标题 1），其次看大纲级别。"""
    style_name = paragraph.style.name if paragraph.style is not None else ""
    if m := _HEADING_STYLE.search(style_name or ""):
        return min(int(m.group(1)), 3)  # 最多到三级：切片器只认 # / ## / ###
    # 样式名不规范时，退而看段落属性里的大纲级别（直接读底层 XML：<w:pPr><w:outlineLvl w:val="0"/>）
    ppr = paragraph._p.pPr
    outline = ppr.find(qn("w:outlineLvl")) if ppr is not None else None
    if outline is not None:
        # Word 的大纲级别从 0 开始，所以 +1 对齐到 Markdown 的 # 数量
        return min(int(outline.get(qn("w:val"))) + 1, 3)
    return 0  # 0 表示普通正文


def _parse_docx(data: bytes) -> ParsedDocument:
    """解析 .docx：段落（标题转成 Markdown #）+ 表格内容；Word 没有“页”的概念，页数记为 1。"""
    document = docx.Document(io.BytesIO(data))
    lines: list[str] = []
    for p in document.paragraphs:
        text = p.text.strip()
        if not text:
            lines.append("")  # 空段落保留成空行，维持段落边界
            continue
        level = _heading_level(p)
        # 标题转成 Markdown 标记，切片时可以按标题切分
        lines.append(f"{'#' * level} {text}" if level else text)
    for table in document.tables:  # 简历里经常用表格排版
        for row in table.rows:
            # 一行表格拼成 “单元格 | 单元格”，保留同一行内容的关联
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return ParsedDocument(text="\n".join(lines), pages=1)


def _parse_text(data: bytes) -> ParsedDocument:
    """解析纯文本 / Markdown：依次尝试常见编码解码。"""
    # gb18030 是 GBK 的超集，能兼容 GBK / GB2312 编码的文件
    for encoding in ("utf-8", "gb18030"):  # Windows 记事本保存的中文文件常常是 GBK
        try:
            return ParsedDocument(text=data.decode(encoding), pages=1)
        except UnicodeDecodeError:
            continue
    # 兜底：丢弃无法解码的字节，宁可少几个字也不让整个文件解析失败
    return ParsedDocument(text=data.decode("utf-8", errors="ignore"), pages=1)


# 扩展名 → 解析函数的分派表；新增格式只要在这里加一项（类似前端的策略对象映射）
_PARSERS = {".pdf": _parse_pdf, ".docx": _parse_docx, ".txt": _parse_text, ".md": _parse_text}


def parse_document(data: bytes, ext: str) -> ParsedDocument:
    """按扩展名选择解析器并统一清洗文本；返回完整结果（含是否扫描件），由调用方决定怎么处理。"""
    parser = _PARSERS.get(ext.lower())  # 统一转小写，兼容 .PDF 这类大写扩展名
    if parser is None:
        raise UnsupportedDocumentError(f"不支持解析 {ext} 文件")
    doc = parser(data)
    doc.text = normalize(doc.text)
    return doc


def extract_text(data: bytes, ext: str) -> str:
    """对外入口：解析出文本。扫描件交给 OCR（第 14 课实现）。"""
    doc = parse_document(data, ext)
    if doc.is_scanned:
        raise UnsupportedDocumentError("扫描版 PDF 需要 OCR，第 14 课实现")
    return doc.text
```

| 代码 | 讲解 |
|---|---|
| 输入是 `bytes` | 文件从对象存储读到内存后直接解析，不需要先写临时文件 |
| `pymupdf.open(stream=...)` | PyMuPDF 是目前速度最快的 PDF 解析库之一，比 PyPDF2 准确很多 |
| 扫描件判定 | 扫描件的每一页都是图片，抽取不出文字；平均每页字符数很少就判定为扫描件 |
| 标题 → `#` | 为下一步按标题切片做准备 |
| `UnsupportedDocumentError` | 区分“永久失败”和“临时失败”：永久失败不重试 |

### 第 5 步：切片器

**📄 app/rag/chunker.py**

```python
"""递归切片：优先按标题 → 段落 → 句子切分，最后才按字符硬切。"""

import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter

CHUNK_SIZE = 600  # 每块最多 600 个字符（按 len() 计，不是 token）
CHUNK_OVERLAP = 100  # 相邻块重叠的字符数
MIN_CHUNK_LEN = 10  # 短于 10 个字符的块（孤立标点、残句）没有检索价值，直接丢弃

# ⚠️ 顺序就是优先级：从“粗”到“细”。
# 常见错误是写成 ### → ## → #，层级是反的：会先按三级标题切，把一级标题下的完整章节打散
# 最后的 "" 表示按单个字符硬切，是保证每块都不超过 CHUNK_SIZE 的兜底
SEPARATORS = ["\n# ", "\n## ", "\n### ", "\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]

# 模块级单例：切片器无状态，创建一次反复用
_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,  # 相邻块重叠 100 字：避免一句话被切断后两边都不完整
    separators=SEPARATORS,
    keep_separator="start",  # 分隔符保留在下一块的开头 → 标题和它的正文留在同一块
)


def split_text(text: str) -> list[str]:
    """切片 + 过滤过短的块 + 按内容去重（保持原有顺序）。"""
    seen: set[str] = set()
    chunks: list[str] = []
    for chunk in _splitter.split_text(text):
        chunk = chunk.strip()
        if len(chunk) < MIN_CHUNK_LEN:
            continue
        # 用哈希做去重键（集合里存短摘要而不是长文本）；这里只为去重，不涉及安全，SHA-1 足够
        digest = hashlib.sha1(chunk.encode()).hexdigest()
        if digest not in seen:
            seen.add(digest)
            chunks.append(chunk)
    return chunks
```

### 第 6 步：分类器

**📄 app/rag/classifier.py**

```python
"""文档分类：关键词计分。显式指定的分类优先。"""

RESUME = "resume"
STUDY = "study_material"
GENERAL = "general"
CATEGORIES = {RESUME, STUDY, GENERAL}  # 合法分类集合，用来校验用户显式传入的值

_RESUME_KEYWORDS = ("工作经历", "项目经历", "教育背景", "个人信息", "求职意向", "专业技能", "自我评价", "联系方式", "实习经历")
_STUDY_KEYWORDS = ("第一章", "第一节", "知识点", "练习题", "定义", "定理", "例题", "课程", "总结")


def infer_category(text: str, explicit: str | None = None) -> str:
    """推断文档分类：用户上传时指定了合法分类就直接用，否则按关键词命中数打分。由入库流水线调用。"""
    if explicit in CATEGORIES:  # 非法值（如拼错）会被忽略，转为自动识别
        return explicit
    head = text[:3000]  # 只看开头部分：简历的特征都集中在前面，也能节省计算
    # True 在 sum 里当 1 计算，相当于统计命中了几个关键词
    resume = sum(kw in head for kw in _RESUME_KEYWORDS)
    study = sum(kw in head for kw in _STUDY_KEYWORDS)
    if resume == study == 0:  # 链式比较：两者都为 0
        return GENERAL
    return RESUME if resume >= study else STUDY  # 平局时偏向简历
```

> 进阶：关键词规则简单可控，但准确率有限。生产中也常用“小模型 + 结构化输出”来分类（第 15 课会学到结构化输出）。

### 第 7 步：向量化

**📄 app/rag/embedder.py**

```python
"""文本向量化：调用 OpenAI 兼容的 Embedding 接口（默认阿里百炼 text-embedding-v4）。"""

from openai import AsyncOpenAI

from app.core.config import settings

BATCH_SIZE = 10  # 百炼 text-embedding-v4 单次最多 10 条

# 客户端懒加载：第一次用到时才创建，避免 import 时就读配置、建连接池（测试中替换掉 embed_texts 时完全不会创建）
_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    """获取（必要时创建）全局复用的 Embedding 客户端，复用底层 HTTP 连接池。"""
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            # `or`：配置为空字符串时回退到大模型的 Key / 地址，同一家厂商只需配一套
            api_key=settings.embedding_api_key or settings.llm_api_key,
            base_url=settings.embedding_base_url or settings.llm_base_url,
            timeout=30,  # 单次请求超时（秒）
            max_retries=2,  # SDK 内置重试：连接错误、429、5xx 会自动退避重试
        )
    return _client


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量向量化：按 BATCH_SIZE 分批调用接口，返回顺序与输入 texts 一一对应。入库流水线调用。"""
    vectors: list[list[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        resp = await _get_client().embeddings.create(
            model=settings.embedding_model,
            input=texts[i : i + BATCH_SIZE],  # 切片越界不会报错，最后一批不足 10 条也没问题
            dimensions=settings.embedding_dims,  # 让模型输出指定维度，必须和数据库列维度一致
            encoding_format="float",  # 要浮点数组；默认可能返回 base64 编码
        )
        # 按 index 排序，保证向量和输入文本一一对应
        vectors.extend(item.embedding for item in sorted(resp.data, key=lambda d: d.index))
    return vectors


async def embed_query(text: str) -> list[float]:
    """把单条检索问题转成向量（第 14 课检索时调用）。"""
    return (await embed_texts([text]))[0]
```

### 第 8 步：入库流水线

**📄 app/rag/pipeline.py**

```python
"""入库流水线：下载 → 解析 → 分类 → 切片 → 向量化 → 写库，并维护 parse_status。"""

from pathlib import Path

from fastapi.concurrency import run_in_threadpool
from loguru import logger
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeChunk, Resource
from app.rag.chunker import split_text
from app.rag.classifier import infer_category
from app.rag.embedder import embed_texts
from app.rag.parser import UnsupportedDocumentError, extract_text
from app.services.storage import storage


async def ingest_resource(db: AsyncSession, resource_id: int) -> int:
    """返回写入的切片数。失败时把状态置为 failed 并重新抛出异常（由调用方决定是否重试）。"""
    res = await db.get(Resource, resource_id)
    # 资源已被删除（任务排队期间用户删了）或不是文档类：静默跳过，不算失败
    if res is None or res.kind != "file":
        return 0
    res.parse_status = "processing"
    await db.commit()  # 先单独提交状态，前端轮询时能马上看到“处理中”

    try:
        data = await storage.get_bytes(res.object_key)
        # 解析是 CPU 密集型操作，放到线程池执行，不阻塞事件循环
        text = await run_in_threadpool(extract_text, data, Path(res.file_name).suffix)
        if not text.strip():
            raise UnsupportedDocumentError("没有提取到任何文本")

        # res.doc_category 是上传时用户指定的分类（可能为空），优先于自动识别
        category = infer_category(text, res.doc_category)
        chunks = split_text(text)
        # 先算完向量再动数据库：调用外部接口耗时长，不要在此期间持有删除切片产生的行锁
        vectors = await embed_texts(chunks)

        # 覆盖写：同一个资源重新解析时，先删除旧的切片
        await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.resource_id == res.id))
        # add_all 接受任意可迭代对象，这里传生成器表达式；chunk_index 记录切片在原文中的顺序
        db.add_all(
            KnowledgeChunk(
                user_id=res.user_id, resource_id=res.id, file_name=res.file_name,
                doc_category=category, chunk_index=i, content=chunk, embedding=vec,
            )
            for i, (chunk, vec) in enumerate(zip(chunks, vectors, strict=True))
        )
        res.parse_status, res.doc_category = "done", category
        await db.commit()  # 切片和状态在同一个事务中提交：要么都成功，要么都不生效
        # loguru 用 {} 占位、参数单独传：日志级别被过滤时不会白白格式化字符串
        logger.info("入库完成 resource={} category={} chunks={}", res.id, category, len(chunks))
        return len(chunks)
    except Exception:
        # 先回滚：清掉本次事务里未提交的删除/插入，会话才能继续执行新的语句
        await db.rollback()
        # rollback 之后 ORM 对象已失效，用一条 UPDATE 语句更新状态
        await db.execute(update(Resource).where(Resource.id == resource_id).values(parse_status="failed"))
        await db.commit()
        logger.exception("入库失败 resource={}", resource_id)  # exception() 会自动附带完整堆栈
        raise  # 原样抛出，Celery 根据异常类型决定是否重试
```

| 代码 | 讲解 |
|---|---|
| `zip(..., strict=True)` | 两个列表长度不一致时直接报错，防止切片和向量错位 |
| 同一事务内先删后插 | 重新解析期间，检索要么看到旧的完整数据，要么看到新的完整数据，不会出现“只剩一半”的情况 |
| rollback 后用 `update()` | 异步模式下访问已失效的 ORM 对象会报错，直接用 UPDATE 语句最稳妥 |

### 第 9 步：Celery 任务（带重试）

**📄 app/worker/tasks/rag.py**

```python
"""RAG 入库任务。"""

import asyncio

import openai
from loguru import logger

from app.rag.pipeline import ingest_resource
from app.worker.celery_app import celery_app
from app.worker.db import task_session

# 只有“临时性”错误才值得重试：网络抖动、限流、超时。解析失败重试多少次都没用
RETRYABLE = (openai.APIConnectionError, openai.APITimeoutError, openai.RateLimitError, openai.InternalServerError)


async def _run(resource_id: int) -> int:
    """在任务专用的数据库会话里执行入库流水线。"""
    async with task_session() as db:
        return await ingest_resource(db, resource_id)


@celery_app.task(
    # 显式命名：不依赖模块路径，task_routes 里的 "rag.*" 就是按这个名字匹配的
    name="rag.ingest_resource",
    autoretry_for=RETRYABLE,  # 只有抛出这些异常才自动重试，其他异常直接标记任务失败
    retry_backoff=True,  # 指数退避：1s, 2s, 4s ...
    retry_backoff_max=60,  # 退避间隔上限（秒）
    retry_jitter=True,  # 加入随机抖动，避免大量任务在同一时刻重试
    max_retries=3,  # 最多重试 3 次（总共最多执行 4 次）
)
def ingest_resource_task(resource_id: int) -> int:
    """Celery 任务入口（在 worker 进程中执行）：参数只传 id，worker 自己去库里查最新数据。"""
    # Celery 任务函数是同步的，用 asyncio.run 为每次任务新建事件循环来跑异步代码
    return asyncio.run(_run(resource_id))


def enqueue_ingest(resource_id: int) -> None:
    """投递入库任务。单独封装成函数：测试中可以替换成不连接 Redis 的版本。"""
    # delay() 只是把任务消息推进 Redis 队列就返回，不等待执行结果
    ingest_resource_task.delay(resource_id)
    logger.info("已投递入库任务 resource={}", resource_id)
```

**📄 app/worker/celery_app.py**

```python
"""Celery 应用：worker 和 beat 都从这里启动。"""

from celery import Celery
from celery.schedules import crontab

from app.core.config import settings
from app.core.logging import setup_logging

setup_logging()  # worker 进程也使用统一的 loguru 日志

celery_app = Celery(
    "harness",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    # worker 启动时导入这些模块来注册任务；新增任务模块（这里的 rag）必须加进来，否则 worker 不认识
    include=["app.worker.tasks.cleanup", "app.worker.tasks.rag"],
)

celery_app.conf.update(
    timezone=settings.timezone,
    enable_utc=True,
    # 只用 JSON 序列化：拒绝 pickle，防止恶意消息在 worker 上执行任意代码
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    result_expires=3600,  # 任务结果在 backend 中保留 1 小时（秒）
    task_acks_late=True,  # 任务执行完才确认：worker 中途崩溃时任务会被重新投递
    task_reject_on_worker_lost=True,  # worker 进程被杀时把任务退回队列，配合 acks_late 使用
    worker_prefetch_multiplier=1,  # 每次只预取 1 个任务：长任务不会被一个 worker 囤积，负载更均匀
    broker_connection_retry_on_startup=True,  # 启动时 Redis 还没就绪也会重试连接，而不是直接退出
    # 不同类型的任务走不同的队列：RAG 任务又慢又吃 CPU，不能堵住清理这类轻量任务
    task_routes={"rag.*": {"queue": "rag"}},
)

celery_app.conf.beat_schedule = {
    "cleanup-expired-resources": {
        "task": "cleanup.expired_resources",
        "schedule": crontab(hour=3, minute=0),  # 每天凌晨 3:00（按上面配置的 timezone）
    },
}
```

> `task_routes` 把 `rag.*` 任务路由到 `rag` 队列。启动 worker 时要指定监听的队列：`-Q celery,rag`（`celery` 是默认队列的名字）。生产环境可以给 rag 队列单独部署机器。

### 第 10 步：上传后自动投递

**📄 app/api/routes/files.py**

```python
"""文件接口。"""

from typing import Annotated

from fastapi import APIRouter, File, Form, Path, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession
from app.schemas.common import ApiResponse, ok
from app.schemas.file import Purpose, ResourceOut, Retention, UploadResult
from app.services.file_service import FileService
# 导入模块而不是函数：调用时写 rag_tasks.enqueue_ingest，测试用 monkeypatch 替换模块属性才能生效
from app.worker.tasks import rag as rag_tasks

router = APIRouter(prefix="/files", tags=["files"])

# 可复用的路径参数类型：必须是正整数，否则 FastAPI 直接返回 422
FileId = Annotated[int, Path(gt=0)]


@router.post("", response_model=ApiResponse[UploadResult], status_code=status.HTTP_201_CREATED, summary="上传文件")
async def upload(
    user: CurrentUser,
    db: DbSession,
    file: Annotated[UploadFile, File(description="文件")],
    purpose: Annotated[Purpose, Form()] = "general",
    retention: Annotated[Retention, Form()] = "long",
    doc_category: Annotated[str | None, Form(description="resume / study_material / general，不传则自动识别")] = None,
):
    """上传文件（multipart/form-data）；文档类文件上传后自动投递后台入库任务。"""
    # dup 表示命中了秒传（同一用户已上传过相同内容的文件）
    resource, dup = await FileService(db, user).upload(file, purpose, retention)

    # 文档类资源：标记为待解析并投递后台任务（已经解析成功的重复文件不再处理）
    if resource.kind == "file" and resource.parse_status in ("none", "failed"):
        resource.parse_status = "pending"
        if doc_category:
            resource.doc_category = doc_category
        # 必须先提交再投递：否则 worker 可能在事务提交前就开始执行，读到的还是旧状态
        await db.commit()
        await db.refresh(resource)  # 提交后对象属性已过期，刷新一次，后面序列化返回时不会触发隐式查询
        # delay() 是同步的网络调用（连接 Redis），放到线程池执行
        await run_in_threadpool(rag_tasks.enqueue_ingest, resource.id)

    return ok({"file": resource, "is_duplicate": dup})


@router.get("/{file_id}", response_model=ApiResponse[ResourceOut], summary="文件详情（含临时访问 URL、解析状态）")
async def get_file(file_id: FileId, user: CurrentUser, db: DbSession):
    """查询文件详情；前端上传后轮询这个接口看 parse_status。只能查自己的文件（由 FileService 校验）。"""
    return ok(await FileService(db, user).get(file_id))


@router.delete("/{file_id}", response_model=ApiResponse[None], summary="删除文件（切片随之级联删除）")
async def delete_file(file_id: FileId, user: CurrentUser, db: DbSession):
    """删除文件；knowledge_chunks 的外键是 ON DELETE CASCADE，切片由数据库自动删除。"""
    await FileService(db, user).delete(file_id)
    return ok(message="已删除")
```

> 前端上传后，轮询 `GET /files/{id}` 查看 `parse_status`：`pending → processing → done/failed`。

### 第 11 步：测试夹具更新

测试库需要 vector 扩展；上传接口在测试中不能真的投递任务：

**📄 tests/conftest.py**

```python
"""测试公共夹具：独立测试库 + 每个测试结束后清空数据。"""

import os

os.environ["APP_ENV"] = "testing"  # ⚠️ 必须在 import app 之前设置，config 在导入时就会读取

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

# 只为副作用导入：把所有模型注册到 Base.metadata，create_all 才能建出全部表
import app.models  # noqa: F401
from app.core.redis import redis_client
from app.db.base import Base
from app.db.session import engine
from app.main import app
from app.worker.tasks import rag as rag_tasks


@pytest.fixture(scope="session", autouse=True)
async def _prepare_database() -> AsyncIterator[None]:
    """整个测试会话开始时重建所有表，结束时释放连接。"""
    # engine.begin()：开连接 + 开事务，退出 with 时自动提交
    async with engine.begin() as conn:
        # 测试库不走 Alembic 迁移，扩展要在建表前手动启用，否则 vector 类型不存在
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        # metadata 的建表/删表是同步 API，要通过 run_sync 在异步连接上执行
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await redis_client.aclose()
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_state() -> AsyncIterator[None]:
    """每个测试结束后清空所有表和测试用的 Redis 库，保证测试之间互不影响。"""
    yield  # yield 之前是测试前准备，之后是测试后清理
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        # 一条语句清空所有表：RESTART IDENTITY 重置自增 id，CASCADE 连带处理外键引用
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await redis_client.flushdb()  # 只清当前库（测试环境配置的是单独的 Redis 库号）


@pytest.fixture(autouse=True)
def enqueued(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """拦截任务投递：记录下要入库的资源 id，而不是真的发给 Celery。"""
    calls: list[int] = []
    # 用 list.append 当替身函数：每次“投递”就把 resource_id 追加进列表；测试结束后 monkeypatch 自动还原
    monkeypatch.setattr(rag_tasks, "enqueue_ingest", calls.append)
    return calls  # 测试函数声明同名参数 enqueued 就能拿到这个列表做断言


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """进程内的 HTTP 客户端：直接调用 ASGI app，不需要启动服务器。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def auth_client(client: AsyncClient) -> AsyncClient:
    """已登录的客户端：注册并登录一个测试用户，自动带上 Authorization 头。"""
    await client.post("/api/v1/auth/register", json={"username": "tester", "password": "Secret123"})
    resp = await client.post("/api/v1/auth/login", json={"username": "tester", "password": "Secret123"})
    client.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    return client
```

### 第 12 步：测试

**📄 tests/test_rag_ingest.py**

```python
"""RAG 入库测试：解析、切片、分类单元测试 + 端到端流水线（假 Embedding）。"""

import hashlib
import io

import docx
import pymupdf
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import KnowledgeChunk, Resource
from app.rag import embedder, pipeline
from app.rag.chunker import split_text
from app.rag.classifier import infer_category
from app.rag.parser import extract_text, parse_document
from app.services.storage import storage


def fake_vector(text: str) -> list[float]:
    """确定性的假向量：同样的文本得到同样的向量。"""
    seed = hashlib.sha256(text.encode()).digest()  # 32 字节
    # 循环使用 32 个字节填满 1024 维，每个值归一化到 0~1
    return [seed[i % 32] / 255 for i in range(settings.embedding_dims)]


@pytest.fixture
def fake_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    """替换真实的 Embedding 调用：测试不联网、不花钱、结果可复现。"""

    async def _embed(texts: list[str]) -> list[list[float]]:
        """假的 embed_texts：签名和真实函数一致。"""
        return [fake_vector(t) for t in texts]

    monkeypatch.setattr(embedder, "embed_texts", _embed)
    # ⚠️ pipeline 用 from ... import embed_texts 拿到了自己的引用，只改 embedder 模块不影响它，两处都要替换
    monkeypatch.setattr(pipeline, "embed_texts", _embed)


def test_parse_docx_headings() -> None:
    """Word 标题样式应转换成 Markdown 的 # / ##，正文原样保留。"""
    d = docx.Document()
    d.add_heading("Python 基础", level=1)
    d.add_paragraph("GIL 是全局解释器锁。")
    d.add_heading("并发", level=2)
    d.add_paragraph("多进程可以绕开 GIL。")
    buf = io.BytesIO()  # 在内存里生成 docx，不用准备测试文件
    d.save(buf)
    assert extract_text(buf.getvalue(), ".docx") == "# Python 基础\nGIL 是全局解释器锁。\n## 并发\n多进程可以绕开 GIL。"


def test_parse_pdf_and_scanned_detection() -> None:
    """PDF 能抽出文字；有字的页够多不算扫描件，全是空白页则判定为扫描件。"""
    doc = pymupdf.open()  # 不传参数 = 新建空 PDF
    # (72, 72) 是插入位置坐标，单位是点（1/72 英寸），即距左上角各 1 英寸
    doc.new_page().insert_text((72, 72), "PostgreSQL MVCC uses tuple versions to implement snapshot isolation.")
    doc.new_page()  # 空白页（相当于扫描件中的图片页）
    parsed = parse_document(doc.tobytes(), ".pdf")
    # 约 70 字 / 2 页 ≈ 35 字/页，高于阈值 20，所以不算扫描件
    assert "MVCC" in parsed.text and parsed.pages == 2 and parsed.is_scanned is False

    blank = pymupdf.open()
    blank.new_page()
    assert parse_document(blank.tobytes(), ".pdf").is_scanned is True


def test_split_keeps_heading_with_content() -> None:
    """切片应优先在标题处断开：每章标题和它的正文在同一块开头，且每块不超过 CHUNK_SIZE。"""
    # 每章 450 字，单章放不进 600 字一块，用来验证二次切分后标题仍在块首
    text = "# 第一章\n" + "内容。" * 150 + "\n# 第二章\n" + "正文。" * 150
    chunks = split_text(text)
    assert chunks[0].startswith("# 第一章")
    assert any(c.startswith("# 第二章") for c in chunks)
    assert all(len(c) <= 600 for c in chunks)


def test_classifier() -> None:
    """关键词分类：简历、学习资料、通用三种结果，以及显式分类优先。"""
    assert infer_category("个人信息 张三\n工作经历 ...\n项目经历 ...") == "resume"
    assert infer_category("第一章 绪论\n知识点 1 ...") == "study_material"
    assert infer_category("今天天气不错") == "general"
    assert infer_category("随便", explicit="resume") == "resume"


async def test_upload_enqueues(auth_client: AsyncClient, enqueued: list[int]) -> None:
    """上传文档后状态变为 pending 并投递一次任务；上传图片不投递。"""
    await storage.ensure_bucket()
    resp = await auth_client.post("/api/v1/files", files={"file": ("a.txt", b"hello rag")})
    assert resp.json()["data"]["file"]["parse_status"] == "pending"
    assert enqueued == [resp.json()["data"]["file"]["id"]]
    # 图片不需要投递
    await auth_client.post("/api/v1/files", files={"file": ("a.png", b"\x89PNG....")})
    assert len(enqueued) == 1


async def test_pipeline_end_to_end(auth_client: AsyncClient, fake_embed: None) -> None:
    """端到端：上传 → 入库 → 状态和分类正确 → 向量可检索 → 删除资源后切片级联删除。"""
    await storage.ensure_bucket()
    # 正文重复 60 次，保证长度超过一个 CHUNK_SIZE，会被切成多块
    content = ("个人信息：张三\n工作经历：3 年 Python 后端开发\n项目经历：\n" + "负责基于 FastAPI 的微服务开发。" * 60).encode()
    rid = (await auth_client.post("/api/v1/files", files={"file": ("resume.txt", content)})).json()["data"]["file"]["id"]

    # 直接调用流水线函数（不经过 Celery），同步拿到结果方便断言
    async with SessionLocal() as db:
        count = await pipeline.ingest_resource(db, rid)
        assert count > 1
        res = await db.get(Resource, rid)
        assert (res.parse_status, res.doc_category) == ("done", "resume")

        # 向量检索：用第 0 块的向量去查，最近的应该就是它自己（余弦距离 ≈ 0）
        first = await db.scalar(select(KnowledgeChunk).where(KnowledgeChunk.chunk_index == 0))
        # pgvector 给列加的比较方法：生成 SQL 里的 embedding <=> :vec（余弦距离，越小越相似）
        dist = KnowledgeChunk.embedding.cosine_distance(first.embedding)
        nearest = (await db.execute(select(KnowledgeChunk.id, dist).order_by(dist).limit(1))).one()
        # nearest[1] 是第二列（距离）；浮点运算有误差，所以不用 == 0 而是小于一个极小值
        assert nearest.id == first.id and nearest[1] < 1e-6

    # 删除资源 → 切片级联删除
    await auth_client.delete(f"/api/v1/files/{rid}")
    async with SessionLocal() as db:
        assert await db.scalar(select(func.count()).select_from(KnowledgeChunk)) == 0


async def test_pipeline_failure_marks_failed(auth_client: AsyncClient, fake_embed: None) -> None:
    """入库失败（空白 PDF 被判定为扫描件）时，异常要抛出，且资源状态被置为 failed。"""
    await storage.ensure_bucket()
    blank = pymupdf.open()
    blank.new_page()
    rid = (await auth_client.post("/api/v1/files", files={"file": ("scan.pdf", blank.tobytes())})).json()["data"]["file"]["id"]
    async with SessionLocal() as db:
        with pytest.raises(Exception):
            await pipeline.ingest_resource(db, rid)
    # 换一个新会话再查：确认 failed 状态真的提交到了数据库，而不只是旧会话里的内存值
    async with SessionLocal() as db:
        assert (await db.get(Resource, rid)).parse_status == "failed"
```

---

## ✅ 验收标准

1. `uv run pytest -v` 全部通过
2. 配置真实 Key，启动 worker（注意监听 rag 队列）：
   ```bash
   uv run celery -A app.worker.celery_app worker -l info --pool=solo -Q celery,rag
   ```
   在 /docs 中上传一份 PDF 简历，worker 日志显示 `入库完成 ... category=resume chunks=N`
3. 查看切片：
   ```sql
   SELECT chunk_index, doc_category, left(content, 40), vector_dims(embedding)
   FROM knowledge_chunks ORDER BY id LIMIT 5;
   ```
4. 关掉 worker 再上传一个文件，`parse_status` 一直停在 `pending`；重新启动 worker 后自动处理完成（任务在 Redis 中排队，没有丢）

---

## 🤔 思考题

1. 把 Embedding 模型从 1024 维换成 1536 维，需要做哪些事？已有的数据怎么办？
2. `CHUNK_SIZE` 设成 100 和 3000，检索效果分别会怎样？
3. 同一个用户上传了两份内容几乎一样的简历（只改了电话号码），会产生大量重复的切片。你会怎么处理？
