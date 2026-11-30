"""汇总导出所有模型。Alembic 通过 import 本包来发现全部表。"""

from app.models.user import User
from app.models.chat import ChatMessage, ChatSession
from app.models.resource import Resource
from app.models.prompt import PromptTemplate
from app.models.profile import UserProfile
from app.models.knowledge import KnowledgeChunk
from app.models.interview import Interview

__all__ = [
    "User", 
    "ChatSession", 
    "ChatMessage", 
    "Resource", 
    "PromptTemplate", 
    "UserProfile", 
    "KnowledgeChunk",
    "Interview"
]
