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

async def plan_questions(
    profile: str,  # 用户画像的多行文本，每行 "key: value"（目标岗位、技术栈、薄弱点等），由 profile_variables 拼成
    resume: str,  # 从知识库检索到的简历片段，多段之间用 "\n---\n" 分隔；没传简历或检索失败时为空串
    n: int,  # 要出几道题（1~10），即开始面试时前端传的 num_questions
) -> QuestionPlan:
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
    