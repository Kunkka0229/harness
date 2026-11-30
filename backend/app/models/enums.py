"""业务枚举。用 IntEnum/StrEnum：既能当数字/字符串存库，代码里又有名字可读。"""

from enum import IntEnum, StrEnum


class MessageStatus(IntEnum):
    """消息状态，存库为整数（chat_messages.status）。

    IntEnum 继承自 int：MessageStatus.DONE == 0 为 True，
    可以直接写入整数列、参与比较；读库拿到的 0/1/2 也能用 MessageStatus(x) 转回枚举。
    """

    DONE = 0  # 已完成：内容完整生成并落库（用户消息写入即为 DONE）
    STREAMING = 1  # 生成中：助手回复正在流式输出，内容还不完整
    FAILED = 2  # 失败：生成中途出错或被中断，前端可据此提示/重试


class Role(StrEnum):
    """消息角色，取值与 OpenAI 协议的 role 字段一致。

    StrEnum 继承自 str：Role.USER == "user" 为 True，
    拼 LLM 请求的 messages 时可直接当字符串用，无需 .value。
    """

    USER = "user"  # 用户发送的消息
    ASSISTANT = "assistant"  # 模型生成的回复
    SYSTEM = "system"  # 系统提示词，用于设定模型的行为/人设
