# 第 15 课：多智能体 — 用 LangGraph 编排一场完整的模拟面试

> 预计用时：120 分钟

---

## 🎯 本课目标

把面试官、出题、评分等多个智能体用 LangGraph 串起来，完成一场**有状态、可中断、可恢复**的模拟面试：

```
出题官 ──→ 面试官提问 ──→ ⏸ 等待候选人回答 ──→ 评估官打分
              ↑                                   │
              │        ┌── 回答不完整：追问（最多 1 次）
              │        ↓
              └──── 下一题 ──→ 题目问完了 ──→ 报告官出总结 → 自动更新用户的薄弱点
```

- **LangGraph**：用状态图编排多个智能体
- **结构化输出**：让大模型返回 Pydantic 对象，而不是自由文本
- **`interrupt()`**：图运行到一半暂停，等用户回答后再继续（Human-in-the-loop）
- **PostgreSQL Checkpointer**：图的状态持久化到 PG，服务重启后面试可以接着进行

---

## 📖 概念

### 1. 为什么需要 LangGraph？

单轮对话用 `prompt | llm` 就够了。但模拟面试是一个**流程**：

| 需求 | 自己写 if/else 的问题 | LangGraph 的做法 |
|---|---|---|
| 多个步骤、分支、循环 | 状态散落在各处，难以维护 | 节点 + 边，流程一目了然 |
| 中途等待用户输入 | 要自己保存进度、恢复上下文 | `interrupt()` 暂停，`Command(resume=...)` 恢复 |
| 服务重启后继续 | 要自己设计状态表 | Checkpointer 自动持久化每一步的状态 |
| 多个智能体协作 | 互相调用，耦合在一起 | 每个节点就是一个智能体，通过共享的 State 通信 |

### 2. 核心概念

| 概念 | 说明 |
|---|---|
| **State** | 一个 TypedDict，所有节点共享读写，相当于“面试档案” |
| **Node** | 一个 async 函数：读取 State，返回要更新的字段 |
| **Edge** | 节点之间的连线；**条件边**根据 State 决定下一步走向哪个节点 |
| **Reducer** | 字段的合并方式。`Annotated[list, operator.add]` 表示追加，而不是覆盖 |
| **Checkpointer** | 每执行完一个节点就保存一次 State，按 `thread_id` 区分不同的面试 |
| **interrupt** | 暂停整个图，把一个值抛给调用方；恢复时，`interrupt()` 返回用户提交的值 |

### 3. 结构化输出

```python
evaluator = llm.with_structured_output(Evaluation, method="function_calling")
result: Evaluation = await evaluator.ainvoke(messages)   # 直接得到 Pydantic 对象
```

用 `function_calling` 方式：几乎所有国产模型（通义、DeepSeek、GLM）都支持工具调用，兼容性最好。

---

## 🛠 动手步骤

### 第 1 步：安装依赖

```bash
uv add langgraph langgraph-checkpoint-postgres "psycopg[binary,pool]"
```

> LangGraph 的 PG Checkpointer 使用 psycopg 3（而不是 asyncpg），所以需要额外安装。两个驱动连的是同一个数据库。

### 第 2 步：面试记录表

**📄 app/models/interview.py**

```python
"""模拟面试记录。图的完整运行状态在 LangGraph 的 checkpoint 表里，这里存业务层需要查询和展示的数据。"""

from sqlalchemy import BigInteger, ForeignKey, SmallInteger, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class Interview(IdMixin, TimestampMixin, Base):
    """一场模拟面试的业务记录：前端查询进度、展示问答和报告都读这张表。"""

    __tablename__ = "interviews"
    __table_args__ = {"comment": "模拟面试"}

    # ondelete="CASCADE"：删用户或删会话时，数据库自动删掉对应的面试记录
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    # 业务表与 LangGraph checkpoint 表之间的关联键：用它找回图的运行状态
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, comment="LangGraph 线程 ID")
    status: Mapped[str] = mapped_column(String(16), default="ongoing", comment="ongoing / finished")
    num_questions: Mapped[int] = mapped_column(SmallInteger)  # 计划出几道题（1~10），SmallInteger 足够
    current_question: Mapped[str | None] = mapped_column(Text)  # 正在等待回答的问题，结束后置空
    # default 是 Python 端插入时的默认值，server_default 是写进表结构的数据库默认值，两者都设更稳妥
    qa: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    report: Mapped[dict | None] = mapped_column(JSONB)  # 面试结束后才有的最终报告
```

**📄 app/models/__init__.py**

```python
"""汇总导出所有模型。Alembic 通过 import 本包来发现全部表。"""

from app.models.chat import ChatMessage, ChatSession
from app.models.interview import Interview
from app.models.knowledge import KnowledgeChunk
from app.models.profile import UserProfile
from app.models.prompt import PromptTemplate
from app.models.resource import Resource
from app.models.user import User

# 新增的 Interview 必须加到这里，否则 alembic autogenerate 发现不了 interviews 表
__all__ = [
    "ChatMessage", "ChatSession", "Interview", "KnowledgeChunk",
    "PromptTemplate", "Resource", "User", "UserProfile",
]
```

```bash
uv run alembic revision --autogenerate -m "create interviews"
uv run alembic upgrade head
```

### 第 3 步：结构化输出的数据结构

```bash
mkdir -p app/agent/interview && touch app/agent/interview/__init__.py
```

**📄 app/agent/interview/schemas.py**

```python
"""各智能体的结构化输出。Field 的 description 会作为参数说明发给模型，写清楚很重要。"""

from pydantic import BaseModel, Field


# ⚠️ 下面 4 个类会被 with_structured_output 转成工具定义发给模型：
# 类的 docstring 会变成工具描述，所以这里只用 # 注释，不写 docstring


# 出题官输出的单道题
class Question(BaseModel):
    topic: str = Field(description="考察的知识点，如：Python GIL")
    question: str = Field(description="面试问题，口语化，一次只问一件事")
    # ge/le 既写进 JSON Schema 提示模型，也会在解析时校验：模型给出越界值会直接报校验错误
    difficulty: int = Field(ge=1, le=5, description="难度 1~5")


# 出题官的完整输出：结构化输出的顶层必须是一个对象，所以用一个类把列表包起来
class QuestionPlan(BaseModel):
    questions: list[Question] = Field(description="按由浅入深排列的面试题")


# 评估官对一次回答的打分结果；need_follow_up 决定图里走“追问”还是“下一题”分支
class Evaluation(BaseModel):
    score: int = Field(ge=0, le=10, description="得分 0~10")
    feedback: str = Field(description="对回答的点评：先说亮点，再说遗漏，100 字以内")
    # default_factory=list：每个实例各自新建一个空列表，避免多个实例共用同一个可变默认值
    missing_points: list[str] = Field(default_factory=list, description="回答中遗漏的关键知识点")
    need_follow_up: bool = Field(description="回答是否模糊或不完整，需要追问")
    follow_up_question: str = Field(default="", description="need_follow_up 为 true 时的追问问题")


# 报告官的最终总结；weak_topics 会被合并进用户画像
class Report(BaseModel):
    overall_score: int = Field(ge=0, le=100, description="综合得分 0~100")
    summary: str = Field(description="总体评价，200 字以内")
    strengths: list[str] = Field(description="表现好的方面")
    weak_topics: list[str] = Field(description="需要加强的知识点，每项不超过 10 个字")
    suggestions: list[str] = Field(description="具体的学习建议")
```

### 第 4 步：智能体

**📄 app/agent/interview/agents.py**

```python
"""面试中的各个智能体。每个智能体 = 角色提示词 + 合适的温度 + 结构化输出。"""

import json

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent import llm
from app.agent.interview.schemas import Evaluation, QuestionPlan, Report

# 出题官提示词：{n} 是占位符，调用时用 .format(n=...) 填入题目数量
PLANNER_PROMPT = (
    "你是资深技术面试出题官。根据候选人画像和简历片段，出 {n} 道面试题：\n"
    "- 覆盖候选人目标岗位的核心技能，并有意识地涉及其薄弱点\n"
    "- 由浅入深；结合简历中的项目经历出至少 1 道题\n"
    "- 题目口语化，一次只问一件事"
)
# 评估官提示词：明确告诉模型什么时候该追问、什么时候不该追问，否则它容易每题都追问
EVALUATOR_PROMPT = (
    "你是严格、公正的面试评估官。根据问题评估候选人的回答：\n"
    "- 按准确性、完整性、深度打分（0~10）\n"
    "- 回答明显不完整或含糊其辞时，设置 need_follow_up=true 并给出一个有针对性的追问\n"
    "- 回答已经比较完整时不要追问"
)
REPORTER_PROMPT = "你是面试总结官。根据整场面试的问答和评分，输出一份客观、具体、可执行的面试报告。"


async def plan_questions(profile: str, resume: str, n: int) -> QuestionPlan:
    """出题官：根据画像和简历片段出 n 道题，由图中的 plan 节点调用。"""
    # 出题需要多样性，temperature 稍高
    # with_structured_output：把 QuestionPlan 转成工具定义发给模型，返回值直接解析成 Pydantic 对象
    model = llm.get_chat_model(temperature=0.8).with_structured_output(QuestionPlan, method="function_calling")
    plan = await model.ainvoke([
        SystemMessage(content=PLANNER_PROMPT.format(n=n)),
        # 用户数据包在 XML 标签里，和系统指令分开，降低提示词注入风险
        HumanMessage(content=f"<profile>\n{profile}\n</profile>\n<resume>\n{resume or '（未上传简历）'}\n</resume>"),
    ])
    plan.questions = plan.questions[:n]  # 模型偶尔会多出题
    return plan


async def evaluate_answer(question: str, answer: str, profile: str) -> Evaluation:
    """评估官：给候选人的一次回答打分，并判断是否需要追问；由 evaluate 节点调用。"""
    # 评分需要稳定、可复现，temperature 设低
    model = llm.get_chat_model(temperature=0.1).with_structured_output(Evaluation, method="function_calling")
    return await model.ainvoke([
        SystemMessage(content=EVALUATOR_PROMPT),
        HumanMessage(content=f"<profile>{profile}</profile>\n<question>{question}</question>\n<answer>{answer}</answer>"),
    ])


async def write_report(qa: list[dict]) -> Report:
    """报告官：根据整场问答和评分生成最终报告，由 report 节点调用。"""
    # 总结需要一定的表达灵活性，但不能太发散，取中间值 0.3
    model = llm.get_chat_model(temperature=0.3).with_structured_output(Report, method="function_calling")
    return await model.ainvoke([
        SystemMessage(content=REPORTER_PROMPT),
        # ensure_ascii=False：中文原样输出，不转成 \uXXXX，模型读起来更自然，也更省 token
        HumanMessage(content=json.dumps(qa, ensure_ascii=False)),
    ])
```

| 设计点 | 讲解 |
|---|---|
| 每个智能体用不同的 temperature | 出题需要多样性（0.8），评分需要稳定（0.1）。第 09 课 `get_chat_model` 的 lru_cache 会为每个组合各缓存一个实例 |
| 用户数据放进 XML 标签 | 延续第 12 课的“数据与指令分离”原则 |
| 每个智能体都是独立的函数 | 可以单独测试、单独替换模型（比如评估官换成更强的模型） |

### 第 5 步：状态图

**📄 app/agent/interview/graph.py**

```python
"""模拟面试状态图。"""

import operator
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.agent.interview import agents

MAX_FOLLOW_UPS = 1  # 每道题最多追问 1 次


class InterviewState(TypedDict, total=False):
    """整场面试的共享状态（“面试档案”）：所有节点都读它，并通过返回 dict 更新其中的字段。"""

    # ---- 输入 ----
    profile: str
    resume: str
    num_questions: int
    # ---- 过程 ----
    # 存 dict 而不是 Pydantic 对象：checkpoint 要序列化 State，普通 dict 最稳妥
    questions: list[dict]
    index: int  # 当前第几题
    follow_ups: int  # 当前这道题已经追问了几次
    current_question: str  # 正在问的问题（可能是原题，也可能是追问）
    last_answer: str  # 候选人对 current_question 的回答
    last_eval: dict  # 评估官对 last_answer 的打分，条件边据此决定是否追问
    qa: Annotated[list[dict], operator.add]  # reducer：每个节点返回的 qa 会被追加，而不是覆盖
    # ---- 输出 ----
    report: dict


# ==================== 节点 ====================
async def plan(state: InterviewState) -> dict:
    """出题节点：图的第一步，调用出题官生成题目，并把进度计数器归零。"""
    result = await agents.plan_questions(state["profile"], state.get("resume", ""), state["num_questions"])
    # 节点只返回要更新的字段，LangGraph 负责合并进 State（类似 React 的 setState 局部更新）
    return {"questions": [q.model_dump() for q in result.questions], "index": 0, "follow_ups": 0}


async def ask(state: InterviewState) -> dict:
    """提问节点：取出当前题目，暂停图等待候选人回答。"""
    question = state["questions"][state["index"]]["question"]
    # ⏸ 暂停整个图，把问题抛给调用方；恢复时 interrupt() 返回用户的回答
    answer = interrupt({"question": question, "index": state["index"], "is_follow_up": False})
    return {"current_question": question, "last_answer": answer}


async def follow_up(state: InterviewState) -> dict:
    """追问节点：用评估官给出的追问问题再问一次，并把本题追问次数 +1。"""
    question = state["last_eval"]["follow_up_question"]
    # 和 ask 一样：恢复时整个节点会重跑，interrupt 之前只做读取 State 这类幂等操作
    answer = interrupt({"question": question, "index": state["index"], "is_follow_up": True})
    return {"current_question": question, "last_answer": answer, "follow_ups": state["follow_ups"] + 1}


async def evaluate(state: InterviewState) -> dict:
    """评估节点：给最近一次回答打分，并把这一轮问答追加到 qa 记录里。"""
    ev = await agents.evaluate_answer(state["current_question"], state["last_answer"], state["profile"])
    record = {"question": state["current_question"], "answer": state["last_answer"], **ev.model_dump()}
    # qa 返回的是只含一条记录的列表：配合 operator.add reducer 实现“追加”
    return {"last_eval": ev.model_dump(), "qa": [record]}


async def next_question(state: InterviewState) -> dict:
    """下一题节点：题号 +1，追问次数清零。是否还有题由后面的条件边判断。"""
    return {"index": state["index"] + 1, "follow_ups": 0}


async def report(state: InterviewState) -> dict:
    """报告节点：所有题目问完后，调用报告官生成最终报告。"""
    result = await agents.write_report(state["qa"])
    return {"report": result.model_dump()}


# ==================== 条件边 ====================
def after_evaluate(state: InterviewState) -> Literal["follow_up", "next_question"]:
    """评估后的路由：需要追问且还没超过追问上限就追问，否则进入下一题。"""
    # 限制追问次数，防止模型一直判定“不完整”导致同一题无限循环
    if state["last_eval"]["need_follow_up"] and state["follow_ups"] < MAX_FOLLOW_UPS:
        return "follow_up"
    return "next_question"


def after_next(state: InterviewState) -> Literal["ask", "report"]:
    """切题后的路由：还有题就继续提问，题目问完就去生成报告。"""
    return "ask" if state["index"] < len(state["questions"]) else "report"


# ==================== 组装 ====================
def build_graph(checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    """注册节点和边，编译成可执行的图；checkpointer 决定状态保存在内存还是 PG。"""
    g = StateGraph(InterviewState)
    # add_node 的第一个参数是节点名：条件边函数返回的字符串必须和这里的名字一致
    g.add_node("plan", plan)
    g.add_node("ask", ask)
    g.add_node("follow_up", follow_up)
    g.add_node("evaluate", evaluate)
    g.add_node("next_question", next_question)
    g.add_node("report", report)

    # 普通边：固定流向。START / END 是 LangGraph 内置的起点和终点
    g.add_edge(START, "plan")
    g.add_edge("plan", "ask")
    g.add_edge("ask", "evaluate")
    g.add_edge("follow_up", "evaluate")
    # 条件边：执行完源节点后调用路由函数，按它的返回值决定下一个节点
    g.add_conditional_edges("evaluate", after_evaluate)
    g.add_conditional_edges("next_question", after_next)
    g.add_edge("report", END)
    # 不传 checkpointer 就无法使用 interrupt：暂停时状态没地方保存
    return g.compile(checkpointer=checkpointer)


# 应用启动时由 lifespan 调用 set_checkpointer 编译为 PostgreSQL 版本；在那之前为 None
# 不设内存版默认值：忘了在 lifespan 里设置时会直接报错，而不是悄悄把状态存在内存里、重启就丢
_graph: CompiledStateGraph | None = None


def get_graph() -> CompiledStateGraph:
    """获取当前的面试图。业务层每次都通过它拿，才能拿到 lifespan 设置的 PG 版本。"""
    if _graph is None:
        raise RuntimeError("面试图未初始化：需要先在 lifespan 中调用 set_checkpointer")
    return _graph


def set_checkpointer(checkpointer: BaseCheckpointSaver) -> None:
    """用传入的 checkpointer 编译图，应用启动时由 lifespan 调用。"""
    # global：重新绑定模块级变量 _graph，而不是创建一个同名的局部变量
    global _graph
    _graph = build_graph(checkpointer)
```

| 代码 | 讲解 |
|---|---|
| `TypedDict, total=False` | 字段都可以缺省，不同阶段的 State 中会有不同的字段 |
| `interrupt(...)` | ⚠️ 恢复执行时，**整个节点会从头重新运行一遍**，`interrupt` 这一次直接返回用户的回答。所以 interrupt 之前的代码必须是幂等的（这里只是读取 State，没有问题） |
| `Literal["follow_up", "next_question"]` | 条件边的返回值就是下一个节点的名字；加上类型标注后，LangGraph 画图时能识别出所有分支 |
| `add_conditional_edges` | 第二个参数是路由函数 |

> 💡 打印出流程图：`print(get_graph().get_graph().draw_mermaid())`，粘贴到 Obsidian 的 mermaid 代码块里就能看到图。

### 第 6 步：面试业务

**📄 app/schemas/interview.py**

```python
"""模拟面试接口模型。"""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class InterviewStart(BaseModel):
    """开始面试的请求体。"""

    session_id: int = Field(gt=0)
    # 题目数量上限 10：每道题都要调用多次大模型，限制住单场面试的耗时和成本
    num_questions: int = Field(default=3, ge=1, le=10)


class InterviewAnswer(BaseModel):
    """提交回答的请求体。"""

    # max_length 防止超长输入撑爆提示词（和 token 费用）
    answer: str = Field(min_length=1, max_length=5000)


class InterviewOut(ORMModel):
    """面试详情的响应模型，ORMModel 支持直接从 ORM 对象转换。"""

    id: int
    session_id: int
    status: str
    num_questions: int
    current_question: str | None
    qa: list[dict]
    report: dict | None
    created_at: datetime


class InterviewTurn(BaseModel):
    """每一轮的返回：上一题的点评（如果有）+ 下一题，或者最终报告。"""

    interview: InterviewOut
    last_evaluation: dict | None = None  # 第一轮还没有回答，所以为 None
    next_question: str | None = None  # 为 None 表示面试已结束，前端据此切换到报告页
    is_follow_up: bool = False  # 前端可以用它把追问显示成不同的样式
```

**📄 app/services/interview_service.py**

```python
"""模拟面试业务：创建/推进 LangGraph 线程，并把过程同步到业务表和聊天记录。"""

import uuid

from langgraph.types import Command
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.interview.graph import get_graph
from app.agent.prompt_render import profile_variables
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models import ChatMessage, Interview, User
from app.models.enums import Role
from app.rag import retriever
from app.services.profile_service import ProfileService
from app.services.session_service import SessionService

MAX_WEAK_TOPICS = 10  # 画像中最多保留的薄弱点数量，太多会让提示词变长、重点不突出


class InterviewService:
    """模拟面试业务服务，由路由层按请求创建，绑定当前数据库会话和登录用户。"""

    def __init__(self, db: AsyncSession, user: User) -> None:
        """保存本次请求的数据库会话和当前用户，后续所有查询都按这个用户过滤。"""
        self.db = db
        self.user = user

    async def start(self, session_id: int, num_questions: int) -> dict:
        """开始一场面试：建业务记录 → 运行图直到第一次 interrupt → 返回第一道题。"""
        # SessionService.get 内部会校验会话属于当前用户，防越权
        session = await SessionService(self.db, self.user).get(session_id)
        if session.mode != "interview":
            raise BadRequestError("只能在面试会话中开始模拟面试")

        profile_obj = await ProfileService(self.db, self.user).get()
        # 画像转成 “key: value” 多行文本，直接塞进出题官和评估官的提示词
        profile = "\n".join(f"{k}: {v}" for k, v in profile_variables(profile_obj).items())
        resume = await self._resume_snippets()

        interview = Interview(
            user_id=self.user.id, session_id=session_id,
            thread_id=uuid.uuid4().hex, num_questions=num_questions,
        )
        self.db.add(interview)
        # 先提交拿到 id，再跑图：跑图要调用大模型、耗时较长，不要让事务一直开着
        await self.db.commit()

        # ainvoke 会一直执行到第一个 interrupt（ask 节点）才返回；qa 初始化为空列表供 reducer 追加
        result = await get_graph().ainvoke(
            {"profile": profile, "resume": resume, "num_questions": num_questions, "qa": []},
            config=self._config(interview),
        )
        return await self._apply(interview, result)

    async def answer(self, interview_id: int, answer: str) -> dict:
        """提交一次回答：恢复图的执行，直到下一个问题或最终报告。"""
        # FOR UPDATE：同一场面试同时提交两次回答时，第二个请求会等第一个处理完，再看到 finished 等最新状态
        interview = await self.db.scalar(
            select(Interview)
            .where(Interview.id == interview_id, Interview.user_id == self.user.id)
            .with_for_update()
        )
        # 别人的面试也返回 404 而不是 403：不暴露“这个 id 存在”这一信息
        if interview is None:
            raise NotFoundError("面试不存在")
        if interview.status != "ongoing":
            raise ConflictError("面试已结束", error="INTERVIEW_FINISHED")

        # 用户的回答也写进聊天记录；和 _apply 里的助手消息一起在最后统一 commit
        self.db.add(ChatMessage(
            session_id=interview.session_id, user_id=self.user.id, role=Role.USER,
            content=answer, meta={"interview_id": interview.id},
        ))
        # Command(resume=...)：从上次 interrupt 的地方继续，interrupt() 的返回值就是 answer
        result = await get_graph().ainvoke(Command(resume=answer), config=self._config(interview))
        return await self._apply(interview, result)

    async def get(self, interview_id: int) -> Interview:
        """查询当前用户的一场面试，不存在或不属于当前用户时抛 404。"""
        interview = await self.db.scalar(
            select(Interview).where(Interview.id == interview_id, Interview.user_id == self.user.id)
        )
        if interview is None:
            raise NotFoundError("面试不存在")
        return interview

    # ==================== 内部方法 ====================
    @staticmethod
    def _config(interview: Interview) -> dict:
        """生成 LangGraph 的运行配置：thread_id 决定读写哪一份 checkpoint。"""
        return {"configurable": {"thread_id": interview.thread_id}}

    async def _apply(self, interview: Interview, result: dict) -> dict:
        """把图的运行结果同步到业务表：要么停在下一个问题（interrupt），要么生成了报告（结束）。"""
        # 图返回的是完整 State，qa 已经包含历史所有轮次，直接整体覆盖即可
        interview.qa = result.get("qa", [])
        # 还没回答过任何问题（刚开始）时，State 里没有有意义的评估结果
        last_eval = result.get("last_eval") if interview.qa else None
        turn: dict = {"last_evaluation": last_eval}

        # 海象运算符 :=：取值并判断是否非空，一步完成
        if interrupts := result.get("__interrupt__"):
            # 本图同一时刻只会有一个 interrupt，取第一个即可
            payload = interrupts[0].value
            interview.current_question = payload["question"]
            turn |= {"next_question": payload["question"], "is_follow_up": payload["is_follow_up"]}
            reply = (f"**点评**：{last_eval['feedback']}\n\n" if last_eval else "") + f"**问题**：{payload['question']}"
        else:
            # 没有 interrupt 说明图已经走到 END：标记结束、保存报告，并把薄弱点反哺画像
            interview.status, interview.report, interview.current_question = "finished", result["report"], None
            await self._merge_weak_topics(result["report"].get("weak_topics", []))
            reply = f"面试结束！综合得分 **{result['report']['overall_score']}**\n\n{result['report']['summary']}"

        # 面试过程也写进聊天记录，前端的聊天窗口可以直接展示
        self.db.add(ChatMessage(
            session_id=interview.session_id, user_id=self.user.id, role=Role.ASSISTANT,
            content=reply, meta={"interview_id": interview.id},
        ))
        await self.db.commit()
        # commit 后 ORM 对象的属性会过期，refresh 重新加载，避免序列化时触发异步懒加载报错
        await self.db.refresh(interview)
        return {"interview": interview, **turn}

    async def _merge_weak_topics(self, topics: list[str]) -> None:
        """面试发现的薄弱点合并进用户画像：后续的学习和面试都会针对它们（第 12 课的思考题）。"""
        if not topics:
            return
        # 函数内导入：只在这里用到，也能避免 schemas 与 services 之间的循环导入
        from app.schemas.profile import ProfileIn

        svc = ProfileService(self.db, self.user)
        profile = await svc.get()
        # from_attributes=True：从 ORM 对象的属性构造 Pydantic 模型；还没有画像时用空画像
        data = ProfileIn.model_validate(profile, from_attributes=True) if profile else ProfileIn()
        merged = list(dict.fromkeys([*topics, *data.weak_topics]))[:MAX_WEAK_TOPICS]  # 去重、保持顺序、新的在前
        data.weak_topics = [t[:32] for t in merged]  # 每项截断到 32 字符，防止模型输出过长的“知识点”
        await svc.upsert(data)
        logger.info("更新薄弱点 user={} topics={}", self.user.id, data.weak_topics)

    async def _resume_snippets(self) -> str:
        """从知识库中取出简历相关片段，给出题官参考；失败时降级为空。"""
        try:
            # begin_nested 开一个 SAVEPOINT：检索 SQL 出错只回滚到这里，不会把外层会话变成不可用状态
            async with self.db.begin_nested():
                if not await retriever.has_knowledge(self.db, self.user.id):
                    return ""
                # 用固定的关键词检索简历分类；min_score=0 表示不过滤，相关度不高的片段也给出题官参考
                hits = await retriever.search(
                    self.db, self.user.id, "项目经历 工作经历 专业技能", top_k=4, categories=["resume"], min_score=0
                )
            return "\n---\n".join(h.content for h in hits)
        # 简历只是锦上添花：任何异常都降级为空，不能因此让面试开始不了
        except Exception:
            logger.exception("获取简历片段失败，降级为空")
            return ""
```

| 代码 | 讲解 |
|---|---|
| `thread_id = uuid` | 每场面试一个 LangGraph 线程，Checkpointer 按它存取状态 |
| `result["__interrupt__"]` | 图被 interrupt 暂停时，`ainvoke` 的返回值中会带上这个字段，`.value` 就是 `interrupt(...)` 传入的内容 |
| `with_for_update()` | 行锁：防止用户连点两次“提交回答”，导致图被并发恢复 |
| `_merge_weak_topics` | 多智能体的闭环：面试结果反哺用户画像，下一次学习和面试会更有针对性 |

### 第 7 步：路由

**📄 app/api/routes/interviews.py**

```python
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
```

**📄 app/api/router.py**

```python
"""业务路由汇总：所有 /api/v1 下的路由都在这里注册。"""

from fastapi import APIRouter

from app.api.routes import auth, files, interviews, knowledge, prompts, sessions, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(sessions.router)
api_router.include_router(files.router)
api_router.include_router(prompts.router)
api_router.include_router(knowledge.router)
# 本课新增：模拟面试路由，最终路径为 /api/v1/interviews
api_router.include_router(interviews.router)
```

### 第 8 步：PostgreSQL Checkpointer

**📄 app/agent/checkpointer.py**

```python
"""LangGraph 状态持久化到 PostgreSQL（使用 psycopg 连接池）。"""

from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import settings


@asynccontextmanager
async def postgres_checkpointer() -> AsyncGenerator[AsyncPostgresSaver, None]:
    """创建基于 PG 的 checkpointer，在 lifespan 里用 async with 包住整个应用运行期，退出时关闭连接池。"""
    # SQLAlchemy 的连接串带有 +asyncpg 驱动标记，psycopg 需要的是标准 postgresql:// 格式
    conninfo = settings.database_url.replace("+asyncpg", "")
    async with AsyncConnectionPool(
        conninfo=conninfo,
        max_size=10,  # 这个池是独立于 SQLAlchemy 连接池的，计算 PG 总连接数时别忘了它
        # 这三个参数是 LangGraph 官方文档要求的
        # autocommit：每次写 checkpoint 立即生效；prepare_threshold=0：关闭预编译语句，兼容 PgBouncer 等连接池
        # row_factory=dict_row：查询结果按列名返回 dict，LangGraph 内部按列名取值
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        # open=False：构造时不立即建连，交给 async with 在事件循环中打开
        # （psycopg_pool 已弃用“在构造函数里打开异步连接池”，显式传 open=True 会发出弃用警告）
        open=False,
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()  # 首次运行时自动创建 checkpoint 相关的表（幂等）
        yield saver
```

在 `app/main.py` 中修改 `lifespan`：

**📄 app/main.py**

```python
"""FastAPI 应用入口：应用工厂 + 生命周期管理。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from app.agent.checkpointer import postgres_checkpointer
from app.agent.interview.graph import set_checkpointer
from app.api.router import api_router
from app.api.routes import health
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import redis_client
from app.db.session import engine
from app.services.storage import storage


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """应用生命周期：yield 之前是启动逻辑，之后是关闭时的清理逻辑。"""
    app.state.redis = redis_client
    await storage.ensure_bucket()
    # yield 放在 async with 里面：整个应用运行期间连接池保持打开，应用关闭时自动关闭
    async with postgres_checkpointer() as saver:
        set_checkpointer(saver)  # 面试图使用 PG 持久化状态
        logger.info("应用启动: env={}", settings.app_env)
        yield
    # 走到这里说明应用正在关闭（checkpointer 的连接池已在上面退出 async with 时关闭）
    await redis_client.aclose()
    await engine.dispose()
    logger.info("应用已关闭")


def create_app() -> FastAPI:
    """应用工厂：组装中间件、异常处理和路由，测试里也可以用它创建独立的应用实例。"""
    setup_logging()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        # 生产环境关闭接口文档，避免暴露全部接口结构
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
    )
    # 测试中用 ASGITransport 时 lifespan 不一定执行，这里提前挂上，保证 app.state.redis 始终可用
    app.state.redis = redis_client

    # 中间件：后添加的在外层。RequestContext 放最外层，保证 CORS 预检请求也有 request_id
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)

    # 健康检查不加 /api/v1 前缀，方便负载均衡和容器探针直接访问
    app.include_router(health.router)
    app.include_router(api_router, prefix=settings.api_prefix)
    return app


# 模块级实例：uvicorn app.main:app 启动时找的就是这个变量
app = create_app()
```

> 启动后查看 PG：`\dt` 中会多出 `checkpoints`、`checkpoint_blobs`、`checkpoint_writes`、`checkpoint_migrations` 几张表，它们由 LangGraph 自己管理。

### 第 9 步：⚠️ 让 Alembic 忽略 LangGraph 的表

这些表不在我们的 ORM 模型里，下次执行 `alembic revision --autogenerate` 时，Alembic 会认为它们“多余”，**生成删除这 4 张表的迁移**。一旦执行，所有进行中的面试都会丢失。

用 `include_name` 告诉 Alembic 忽略它们。整个替换 `alembic/env.py`：

**📄 alembic/env.py**

```python
"""Alembic 运行环境（异步版）：数据库地址读项目配置，表结构读 ORM 模型。"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

import app.models  # noqa: F401  导入所有模型，让表注册到 Base.metadata
from app.core.config import settings
from app.db.base import Base

# alembic.ini 对应的配置对象
config = context.config
# configparser 会把 % 当作插值符号，密码里有 % 时需要转义成 %%
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

# 按 alembic.ini 里的 [loggers] 配置初始化日志
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# autogenerate 拿它和数据库现状做对比，算出需要的迁移
target_metadata = Base.metadata

# 不归 Alembic 管理的表：LangGraph checkpointer 自己建表、自己迁移
EXCLUDED_TABLES = {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    """Alembic 对比数据库时的过滤钩子：返回 False 的对象会被完全忽略（不建、不删、不改）。"""
    if type_ == "table":
        return name not in EXCLUDED_TABLES
    # 表下面的索引、列、约束也要一起排除，否则仍会生成删除索引之类的迁移
    if type_ in ("index", "column", "unique_constraint", "foreign_key_constraint"):
        return parent_names.get("table_name") not in EXCLUDED_TABLES
    return True  # schema 等其他类型照常处理


def run_migrations_offline() -> None:
    """离线模式：不连数据库，只输出 SQL（alembic upgrade head --sql），给 DBA 审核用。"""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,  # 把参数直接渲染进 SQL 文本，输出的脚本可以直接执行
        compare_type=True,  # 检测列类型变化（如 String(32) → String(64)）
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """在线模式下真正执行迁移；Alembic 的 API 是同步的，由 run_sync 在同步上下文中调用。"""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_name=include_name,  # 在线模式也要排除，autogenerate 走的就是这里
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """创建异步引擎并连接数据库，把同步的迁移逻辑交给 run_sync 执行。"""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,  # 迁移是一次性任务，不需要连接池，用完即关
    )
    async with connectable.connect() as connection:
        # run_sync：在异步连接上以同步方式运行回调，桥接 Alembic 的同步 API
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """在线模式：连接真实数据库执行迁移（alembic upgrade head 默认走这里）。"""
    asyncio.run(run_async_migrations())


# alembic 命令加载本文件时直接执行：根据是否带 --sql 选择离线或在线模式
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

验证：启动一次后端（让 LangGraph 建好表），然后执行 autogenerate，输出中**不应该**出现 `Detected removed table 'checkpoints'`：

```bash
uv run alembic revision --autogenerate -m "check no drift"
# 如果生成的 upgrade() 里只有 pass，说明模型和数据库完全一致，删掉这个空迁移文件即可
```

> 📌 这是一条通用经验：**数据库里任何不由 Alembic 管理的表**（第三方库的表、DBA 手动建的表），都要加入排除名单。

### 第 10 步：测试

**📄 tests/test_interview.py**

```python
"""模拟面试测试：替换掉各个智能体（不调用大模型），只验证流程编排。"""

import pytest
from httpx import AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.interview import agents
from app.agent.interview.graph import set_checkpointer
from app.agent.interview.schemas import Evaluation, Question, QuestionPlan, Report

API = "/api/v1/interviews"


@pytest.fixture(autouse=True)
def memory_graph() -> None:
    """测试中 lifespan 不一定执行，图没有被初始化：这里用内存 checkpointer 编译，不依赖 PG 的 checkpoint 表。"""
    set_checkpointer(InMemorySaver())


@pytest.fixture
def fake_agents(monkeypatch: pytest.MonkeyPatch) -> None:
    """把三个智能体替换成确定性的假实现：结果可预测、不花钱、不依赖网络。"""

    async def plan(profile: str, resume: str, n: int) -> QuestionPlan:
        """假出题官：固定出“问题0、问题1……”。"""
        return QuestionPlan(questions=[Question(topic=f"T{i}", question=f"问题{i}", difficulty=2) for i in range(n)])

    async def evaluate(question: str, answer: str, profile: str) -> Evaluation:
        """假评估官：回答“不太清楚”就判定含糊并要求追问，其余都算答得好。"""
        vague = answer == "不太清楚"
        return Evaluation(
            score=3 if vague else 8, feedback="需要补充" if vague else "不错",
            need_follow_up=vague, follow_up_question=f"能具体说说{question}吗？" if vague else "",
        )

    async def report(qa: list[dict]) -> Report:
        """假报告官：返回固定报告，weak_topics 用于验证画像合并。"""
        return Report(overall_score=70, summary="整体良好", strengths=["基础扎实"],
                      weak_topics=["分布式事务"], suggestions=["多做项目"])

    # 能替换成功，是因为图的节点里写的是 agents.xxx(...)，每次调用时才去模块上查找函数
    monkeypatch.setattr(agents, "plan_questions", plan)
    monkeypatch.setattr(agents, "evaluate_answer", evaluate)
    monkeypatch.setattr(agents, "write_report", report)


async def _session(client: AsyncClient, mode: str = "interview") -> int:
    """辅助函数：创建一个指定模式的聊天会话，返回会话 id。"""
    return (await client.post("/api/v1/sessions", json={"mode": mode})).json()["data"]["id"]


async def test_full_interview_flow(auth_client: AsyncClient, fake_agents: None) -> None:
    """完整流程：出题 → 含糊回答触发追问 → 追问上限后进入下一题 → 生成报告 → 画像和聊天记录同步。"""
    sid = await _session(auth_client)
    turn = (await auth_client.post(API, json={"session_id": sid, "num_questions": 2})).json()["data"]
    iid = turn["interview"]["id"]
    assert turn["next_question"] == "问题0" and turn["last_evaluation"] is None

    # 第 1 题回答含糊 → 追问
    turn = (await auth_client.post(f"{API}/{iid}/answer", json={"answer": "不太清楚"})).json()["data"]
    assert turn["is_follow_up"] is True and turn["next_question"] == "能具体说说问题0吗？"

    # 追问还是含糊 → 不再追问（最多 1 次），进入第 2 题
    turn = (await auth_client.post(f"{API}/{iid}/answer", json={"answer": "不太清楚"})).json()["data"]
    assert turn["next_question"] == "问题1" and turn["is_follow_up"] is False

    # 第 2 题答好 → 生成报告，面试结束
    turn = (await auth_client.post(f"{API}/{iid}/answer", json={"answer": "答得很好"})).json()["data"]
    assert turn["next_question"] is None
    assert turn["interview"]["status"] == "finished"
    assert turn["interview"]["report"]["overall_score"] == 70
    assert len(turn["interview"]["qa"]) == 3  # 问题0 + 追问 + 问题1

    # 结束后不能再回答
    assert (await auth_client.post(f"{API}/{iid}/answer", json={"answer": "x"})).status_code == 409
    # 薄弱点自动合并进画像
    profile = (await auth_client.get("/api/v1/users/me/profile")).json()["data"]
    assert "分布式事务" in profile["weak_topics"]
    # 面试过程写进了聊天记录
    msgs = (await auth_client.get(f"/api/v1/sessions/{sid}/messages")).json()["data"]["items"]
    # 第一条是开场的“问题0”，最后一条是结束总结
    assert msgs[0]["content"].endswith("问题0") and "面试结束" in msgs[-1]["content"]


async def test_only_in_interview_session(auth_client: AsyncClient, fake_agents: None) -> None:
    """在非 interview 模式的会话里开始面试，应返回 400。"""
    sid = await _session(auth_client, mode="study")
    assert (await auth_client.post(API, json={"session_id": sid})).status_code == 400


async def test_other_user_cannot_answer(auth_client: AsyncClient, fake_agents: None, client: AsyncClient) -> None:
    """防越权：另一个用户用自己的 token 回答别人的面试，应返回 404。"""
    sid = await _session(auth_client)
    iid = (await auth_client.post(API, json={"session_id": sid})).json()["data"]["interview"]["id"]
    await client.post("/api/v1/auth/register", json={"username": "eve", "password": "Secret123"})
    token = (await client.post("/api/v1/auth/login", json={"username": "eve", "password": "Secret123"})).json()["data"]["access_token"]
    resp = await client.post(f"{API}/{iid}/answer", json={"answer": "x"}, headers={"Authorization": f"Bearer {token}"})
    # 查询条件带了 user_id，别人的面试对 eve 来说就是“不存在”
    assert resp.status_code == 404
```

---

## ✅ 验收标准

1. `uv run pytest -v` 全部通过
2. 用真实 Key 完整走一遍：新建 interview 会话 → `POST /interviews` → 根据 `next_question` 回答 → ……→ 拿到报告
3. **重启后继续**：面试进行到一半时重启后端服务，再继续 `POST /interviews/{id}/answer`，面试能接着进行（状态保存在 PG 的 checkpoint 表中）
4. 查看某场面试的所有检查点：
   ```sql
   SELECT checkpoint_id, metadata->>'step' AS step, metadata->'writes' AS writes
   FROM checkpoints WHERE thread_id = '<interview.thread_id>' ORDER BY checkpoint_id;
   ```
5. 打印 mermaid 流程图，放进 Obsidian 中查看

> 💡 前端可以做“模拟面试模式”了：开始 → 一问一答 → 报告页。需要时告诉我“生成第 15 课的前端代码”。

---

## 🤔 思考题

1. `ask` 节点中如果在 `interrupt()` 之前调用了大模型生成问题，恢复执行时会发生什么？应该怎么改？
2. 现在一次回答要等评估官（以及下一题的面试官）都执行完才返回，大约需要 5~10 秒。怎么用 `graph.astream(stream_mode="messages")` 把评估的过程流式推给前端？
3. 想加一个“流程总控（Supervisor）”智能体，由它根据用户输入决定进入学习、刷题还是面试流程，图要怎么改？
