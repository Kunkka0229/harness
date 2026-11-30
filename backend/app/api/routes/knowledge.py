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
    
    # 为什么不直接返回 Hit：Hit 是 dataclass（内部数据结构），HitOut 是对外契约（接口文档、字段校验）；
    # 两者分开后，内部改 Hit 不会意外改变接口返回给前端的字段
    chunk_id: int  # 切片 id：前端列表渲染时可作为 v-for 的 key
    resource_id: int  # 所属文件 id：前端可据此调 GET /files/{id} 拿下载链接，跳转查看原文件
    file_name: str  # 文件名：结果卡片上显示“来自 xxx.pdf”
    content: str  # 切片原文：命中的那一段文字，前端直接展示
    score: float  # 相似度（1 - 余弦距离，保留 4 位小数），越大越相关；前端可显示成百分比或排序依据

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
