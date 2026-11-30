"""提示词层：系统提示词 + 组装消息列表。第 11 课起数据库模板优先，这里的默认值作为兜底。"""

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

# 会话模式 → 系统提示词。括号里相邻的字符串会被 Python 自动拼接成一个字符串，便于分行书写
DEFAULT_SYSTEM_PROMPTS: dict[str, str] = {
    "study": (
        "你是一位耐心的技术导师。回答要求：\n"
        "1. 先给出一句话结论，再分点展开\n"
        "2. 涉及代码时给出可运行的最小示例\n"
        "3. 结尾提出一个帮助巩固理解的追问"
    ),
    "interview": (
        "你是一位严格但友善的技术面试官。规则：\n"
        "1. 每次只问一个问题，等候选人回答后再点评\n"
        "2. 点评要指出回答中的亮点和遗漏\n"
        "3. 根据回答质量动态调整下一题的难度"
    ),
    "note": "你是一位笔记整理助手，帮助用户把零散内容整理成结构清晰的 Markdown 笔记。",
}

def build_messages(system_prompt: str, history: list[BaseMessage], user_input: str) -> list[BaseMessage]:
    """最终发给模型的消息顺序：system → 历史 → 本轮问题。"""
    
    # SystemMessage / HumanMessage 对应 OpenAI 协议的 system / user 角色，*history 把历史列表展开插在中间
    return [SystemMessage(content=system_prompt), *history, HumanMessage(content=user_input)]
    