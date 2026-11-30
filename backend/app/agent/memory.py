"""记忆层：从数据库加载历史消息，并按“条数 + 字符预算”裁剪。"""

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ChatMessage
from app.models.enums import MessageStatus, Role

async def load_history(
    db: AsyncSession,
    session_id: int,
    max_messages: int = 20,
    max_chars: int = 8000,
) -> list[BaseMessage]:
    """加载会话的历史消息并裁剪，返回 LangChain 消息列表（从旧到新）。ChatService.prepare 调用。

    max_messages：最多取最近多少条；max_chars：所有历史消息内容的总字符预算。
    """
    
    # 倒序取最近 N 条：数据库只返回需要的行，不用把整个会话都查出来
    rows = list(
        await db.scalars(
            select(ChatMessage)
            .where(
                ChatMessage.session_id == session_id,
                ChatMessage.status == MessageStatus.DONE,  # 失败的、生成中的消息不放进上下文
                ChatMessage.role.in_([Role.USER, Role.ASSISTANT]), # system 提示词每次重新生成，不从历史里取
            )
            .order_by(ChatMessage.id.desc())
            .limit(max_messages)
        )
    )
    
    # 从最新的消息往前累加，超出字符预算就停止：优先保留最近的上下文
    picked: list[ChatMessage] = []
    total = 0
    for row in rows:
        total += len(row.content)
        if total > max_chars:
            break
        picked.append(row)
    picked.reverse() # 查询是倒序的，翻转回“从旧到新”，发给模型的顺序必须是时间正序

    # 历史必须从 user 消息开始，否则部分模型会报“消息顺序不合法”
    while picked and picked[0].role != Role.USER:
        picked.pop(0)
    
    # 数据库行 → LangChain 消息对象：user → HumanMessage，assistant → AIMessage
    return [HumanMessage(content=r.content) if r.role == Role.USER else AIMessage(content=r.content) for r in picked]
    