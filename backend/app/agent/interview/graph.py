"""模拟面试状态图。"""

import operator
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.agent.interview import agents

MAX_FOLLOW_UPS = 1  # 每道题最多追问 1 次

# TypedDict：只是给普通 dict 加类型标注（类似 TS 的 interface），运行时 State 就是一个 dict，用 state["index"] 取值
# total=False：所有字段都可缺省。刚开始只有输入字段，questions、report 等要等对应节点跑完才出现
class InterviewState(TypedDict, total=False):
    """整场面试的共享状态（“面试档案”）：所有节点都读它，并通过返回 dict 更新其中的字段。"""

    # ---- 输入：开始面试时由业务层传入 ainvoke，之后不再改 ----
    profile: str  # 用户画像文本，出题官、评估官都会用
    resume: str  # 简历片段，只给出题官参考；可能为空串
    num_questions: int  # 计划出几道题
    # ---- 过程：各节点边跑边更新 ----
    # 存 dict 而不是 Pydantic 对象：checkpoint 要序列化 State，普通 dict 最稳妥
    questions: list[dict]  # 出题官出的题，每项是 Question.model_dump()：{topic, question, difficulty}
    index: int  # 当前第几题（从 0 开始），next_question 节点 +1
    follow_ups: int  # 当前这道题已经追问了几次
    current_question: str  # 正在问的问题（可能是原题，也可能是追问）
    last_answer: str  # 候选人对 current_question 的回答
    last_eval: dict  # 评估官对 last_answer 的打分，条件边据此决定是否追问
    # Annotated[类型, reducer]：给字段指定合并方式。默认是新值覆盖旧值；
    # 这里指定 operator.add，即 旧列表 + 新列表，节点返回 {"qa": [一条记录]} 就等于追加一条
    qa: Annotated[list[dict], operator.add]  # 整场的问答记录（含原题和追问），每条是 问题 + 回答 + 评分字段，报告官据此写报告
    # ---- 输出 ----
    report: dict  # 报告官的结果 Report.model_dump()，report 节点跑完才有

# ==================== 节点 ====================
async def plan(state: InterviewState) -> dict:
    """出题节点：图的第一步，调用出题官生成题目，并把进度计数器归零。"""
    
    result = await agents.plan_questions(state["profile"], state.get("resume", ""), state["num_questions"])
    # 节点只返回要更新的字段，LangGraph 负责合并进 State（类似 React 的 setState 局部更新）
    return {
        "questions": [q.model_dump() for q in result.questions], 
        "index": 0, 
        "follow_ups": 0
    }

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
    return {
        "current_question": question, 
        "last_answer": answer, 
        "follow_ups": state["follow_ups"] + 1
    }
    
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
    