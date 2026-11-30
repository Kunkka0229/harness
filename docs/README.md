# AI 面试学习助手：项目拆解与学习计划

> 代码目录：`harness/backend`（后端）、`harness/frontend`（前端）
> 原则：**按企业主流做法设计**，数据库用 **PostgreSQL**
> 前端：不放进课程。哪一课需要前端，告诉我“生成第 N 课的前端代码”，我直接生成

---

## 一、这个项目是做什么的？

一个面向求职者的 **AI 面试学习助手**，有三种会话模式：

| 模式 | mode | 做什么 |
|---|---|---|
| 学习 | `study` | 和 AI 导师讨论知识点，可以基于自己上传的资料提问（RAG） |
| 面试 | `interview` | 普通对话，或者开启一场**多智能体模拟面试**：出题 → 提问 → 评分 → 追问 → 报告 |
| 笔记 | `note` | AI 帮忙整理 Markdown 笔记 |

用户上传简历或学习资料后，后台自动解析（扫描件走 OCR）、切片、向量化并存入知识库。AI 回答时会结合**用户画像**（目标岗位、薄弱点）和**知识库检索结果**，并标注引用来源。模拟面试结束后，发现的薄弱点会自动写回用户画像。

---

## 二、最终架构

```
                           ┌───────────────── FastAPI（异步）─────────────────┐
前端 ── HTTP / SSE ──────→ │ api/       路由：参数、鉴权、响应                 │
                           │ schemas/   Pydantic 校验                          │
                           │ services/  业务逻辑                               │
                           │ agent/     LLM 工厂 · 提示词 · 记忆 · LangGraph    │
                           │ rag/       解析 · OCR · 切片 · 向量化 · 检索        │
                           │ core/      配置 · 日志 · 异常 · 安全 · 限流         │
                           └──┬──────────┬──────────┬──────────┬──────────────┘
                              │          │          │          │
                     PostgreSQL 17    Redis 7     RustFS    Celery Worker / Beat
                     · 业务表         · JWT 吊销  · 原始文件  · RAG 入库（含 OCR）
                     · JSONB          · 限流                 · 定时清理
                     · pgvector       · 提示词缓存
                     · LangGraph 状态 · 任务队列
                              │
                     外部：阿里百炼（LLM + Embedding）· Langfuse（链路追踪）
```

---

## 三、技术选型（企业主流做法）

| 方面 | 选型 |
|---|---|
| 数据库 | **PostgreSQL 17 + asyncpg（全异步）** |
| 包管理 | **uv** + pyproject.toml + uv.lock |
| 配置 | **pydantic-settings** |
| 表结构 | **Alembic 异步迁移** + 约束命名规范 |
| 主键 / 时间 | **BIGINT IDENTITY / timestamptz** |
| 接口 | **`/api/v1`** + 统一响应体 + 业务错误码 |
| 日志 | loguru 接管全部日志 + **request_id 链路追踪** + 生产 JSON |
| 密码 | **Argon2id**（在线程池中执行） |
| 鉴权 | JWT 双令牌 + **Redis 轮换与吊销** |
| 限流 | **Redis** |
| 用户接口 | **`/users/me`** |
| 消息表 | **一行一条消息（role）**，与 OpenAI 格式一致 |
| 分页 | 会话用 offset，聊天记录用**游标分页** |
| 对象存储 | **boto3**（S3 标准 SDK）+ 本地 **RustFS**，上线换 OSS / COS 只改配置 |
| 文件去重 | **SHA-256**，分块流式计算 |
| 后台任务 | **Celery + Beat**，重试、队列隔离 |
| 流式输出 | **FastAPI 原生 SSE**（心跳、断连保存） |
| 提示词版本 | **PG 部分唯一索引**兜底 + Cache-Aside |
| 画像写入 | **PG upsert（ON CONFLICT）** |
| 向量库 | **pgvector**（HNSW，和业务数据同库同事务） |
| PDF / OCR | **PyMuPDF / PaddleOCR**（本地、免费） |
| 多智能体 | **LangGraph** + interrupt + PG Checkpointer |
| 部署 / 观测 | **Docker 多阶段构建** + compose 全家桶 + **Langfuse** |

---

## 四、学习计划（5 个阶段，16 课）

**每课结构**：🎯 目标 → 📖 概念 → 🛠 动手步骤（每一步都有完整代码 + 逐段讲解）→ ✅ 验收标准 → 🤔 思考题

**所有课程的代码都已经在 PostgreSQL 17 / Redis 7 / RustFS 上实际运行过，全套共 59 个自动化测试全部通过。** 照着做遇到报错，大概率是漏了某一步，把报错贴给我即可。

### 阶段 1：后端地基

| 课 | 主题 | 关键技术点 | 预计用时 |
|---|---|---|---|
| [01](lessons/01-项目骨架与健康检查.md) | 项目骨架、异步数据库连接、健康检查 | 分层目录、pydantic-settings、AsyncSession、应用工厂、lifespan | 60 分钟 |
| [02](lessons/02-统一响应异常与日志.md) | 统一响应、业务异常、日志、请求 ID | 泛型响应、异常体系、loguru 接管、纯 ASGI 中间件、ContextVar | 60 分钟 |
| [03](lessons/03-ORM建模与Alembic迁移.md) | ORM 建模规范 + Alembic 迁移 | 命名规范、BIGINT IDENTITY、timestamptz、Mixin、异步 Alembic | 60 分钟 |
| [04](lessons/04-用户注册与测试基建.md) | 注册、密码哈希、Service 分层、测试 | Argon2、线程池、并发唯一性、pytest-asyncio、独立测试库 | 75 分钟 |
| [05](lessons/05-登录鉴权JWT与Redis限流.md) | 登录鉴权与限流 | JWT 双令牌、令牌轮换、黑名单、时序攻击防护、Redis 限流 | 90 分钟 |

### 阶段 2：业务数据

| 课 | 主题 | 关键技术点 | 预计用时 |
|---|---|---|---|
| [06](lessons/06-会话与消息模型及分页.md) | 会话与消息 | JSONB、ON DELETE CASCADE、防越权、offset / 游标分页 | 75 分钟 |
| [07](lessons/07-文件上传与对象存储.md) | 文件上传 | RustFS + boto3（S3 协议）、SHA-256 流式去重、预签名 URL、同步 SDK 异步化 | 90 分钟 |
| [08](lessons/08-Celery异步任务与定时清理.md) | 异步任务与定时清理 | Celery + Beat、NullPool、`FOR UPDATE SKIP LOCKED` | 75 分钟 |

### 阶段 3：AI 能力

| 课 | 主题 | 关键技术点 | 预计用时 |
|---|---|---|---|
| [09](lessons/09-接入大模型与对话记忆.md) | 接入大模型 | LangChain、OpenAI 兼容协议、记忆裁剪、token 统计、假模型测试 | 75 分钟 |
| [10](lessons/10-SSE流式对话.md) | SSE 流式对话 | 原生 EventSourceResponse、断连保存（shield）、TTFT | 75 分钟 |
| [11](lessons/11-提示词版本管理与缓存.md) | 提示词版本管理 | 部分唯一索引、NULLS NOT DISTINCT、Cache-Aside、缓存穿透、管理员权限 | 90 分钟 |
| [12](lessons/12-用户画像与提示词注入.md) | 用户画像 | PG upsert、RETURNING、提示词注入防御 | 60 分钟 |
| [13](lessons/13-RAG文档入库与pgvector.md) | RAG 入库 | PyMuPDF、递归切片、Embedding、pgvector HNSW、任务重试 | 120 分钟 |
| [14](lessons/14-OCR与知识库检索问答.md) | OCR + 检索问答 | PaddleOCR、迭代扫描、相似度阈值、引用来源、SAVEPOINT 降级 | 90 分钟 |

### 阶段 4：多智能体

| 课 | 主题 | 关键技术点 | 预计用时 |
|---|---|---|---|
| [15](lessons/15-LangGraph多智能体模拟面试.md) | 多智能体模拟面试 | LangGraph、结构化输出、interrupt、PG Checkpointer、行锁 | 120 分钟 |

### 阶段 5：工程化

| 课 | 主题 | 关键技术点 | 预计用时 |
|---|---|---|---|
| [16](lessons/16-容器化部署与可观测性.md) | 部署与可观测性 | 多阶段 Dockerfile、依赖分组、compose 编排、Langfuse、上线清单 | 90 分钟 |

**总计约 22 小时**。建议每天 1~2 课，3 周左右完成。

---

## 五、学习方式

1. 按顺序做，**每课的代码都依赖前面的课**
2. 每一步先理解“讲解”表格，再敲代码（尽量手敲，不要复制粘贴）
3. 每课结束时跑一遍 `uv run pytest -v`，全部通过再进入下一课
4. 思考题先自己想，下一课开始前可以把答案发给我讨论
5. 需要前端时说“生成第 N 课的前端代码”

---

## 六、学习进度记录

| 日期 | 课 | 完成情况 / 卡点 |
|---|---|---|
| | | |
