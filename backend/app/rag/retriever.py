"""向量检索：按用户隔离，可限定分类或指定文件，带相似度阈值。"""

from dataclasses import dataclass

from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeChunk
from app.rag.embedder import embed_query

MIN_SCORE = 0.35  # 余弦相似度阈值：低于它的片段视为不相关。不同 Embedding 模型要分别调整

@dataclass
class Hit:
    """一条检索命中：切片信息 + 相似度分数（0~1，越大越相似）。"""

    chunk_id: int  # knowledge_chunks.id：命中的是哪一个切片，调试、去重、日志里定位用
    resource_id: int  # 来自哪个上传文件：前端可据此跳到原文件，或按文件聚合命中结果
    file_name: str  # 文件名（表里冗余存的）：回答时标注“引用来源：xxx.pdf”，不用再查 resources 表
    content: str  # 切片原文：真正拼进提示词交给大模型看的内容
    # 相似度 = 1 - 余弦距离（SQL 里 1 - (embedding <=> 问题向量)）。
    # 理论范围 -1~1，常见 Embedding 模型实际多在 0~1；低于 min_score 的在 search 返回前已过滤掉
    score: float
    
async def has_knowledge(db: AsyncSession, user_id: int) -> bool:
    """用户还没有任何知识库内容时，跳过检索（省一次 Embedding 调用）。"""
    
    # SELECT EXISTS(...)：找到一行就停止扫描，比 COUNT(*) 快得多
    return bool(await db.scalar(select(exists().where(KnowledgeChunk.user_id == user_id))))

async def search(
    db: AsyncSession,  # 数据库会话，由调用方传入（接口里是 get_db，worker 里是 task_session）
    # 当前用户 id：必填且一定会加进 WHERE，是数据隔离的底线 —— 无论其他参数怎么传，都查不到别人的切片
    user_id: int,
    query: str,  # 用户的问题原文；函数内部先把它向量化，再和库里的切片向量比余弦距离
    # 最多返回几条：太少可能漏掉关键信息，太多会把不相关内容塞进提示词、浪费 token
    top_k: int = 5,
    # 只在这些文件里查（如“针对我刚上传的这份 PDF 提问”）；None / 空列表 = 不限文件
    resource_ids: list[int] | None = None,
    # 只查这些分类（如面试官只查 ["resume"]）；None / 空列表 = 不限分类。与 resource_ids 同时传时是 AND 关系
    categories: list[str] | None = None,
    # 相似度下限：低于它的视为不相关直接丢弃，所以返回条数可能少于 top_k，甚至为空
    min_score: float = MIN_SCORE,
) -> list[Hit]:
    """在当前用户的切片中做向量检索，返回分数不低于 min_score 的前 top_k 条。"""
    
    # 直接导入函数调用；以后写测试要 monkeypatch 它时，需改回 from app.rag import embedder + embedder.embed_query
    # 把单条检索问题转成向量
    query_vec = await embed_query(query)
    # 只是“拼出”一段 SQL 表达式：knowledge_chunks.embedding <=> :query_vec，此时不做任何计算；
    # 存成变量是因为后面要用两次：SELECT 里取出距离算分数、ORDER BY 里按距离排序。
    # 必须是 cosine_distance（<=>），与 HNSW 索引的 vector_cosine_ops 一致，否则索引用不上、退化成全表计算
    # <=> 的含义 余弦距离，值越小越相似：0 表示方向完全相同，1 表示无关，2 表示方向完全相反
    distance = KnowledgeChunk.embedding.cosine_distance(query_vec)
    # user_id 过滤是数据隔离的底线：无论其他条件怎么传，都只能查到自己的切片
    # 每行结果是 (KnowledgeChunk 对象, 距离) 两个元素；label 给计算列起名（SQL 里的 AS distance）
    stmt = select(KnowledgeChunk, distance.label("distance")).where(KnowledgeChunk.user_id == user_id)
    if resource_ids:
        stmt = stmt.where(KnowledgeChunk.resource_id.in_(resource_ids))
    if categories:
        stmt = stmt.where(KnowledgeChunk.doc_category.in_(categories))
    
    # 过滤条件 + HNSW：开启迭代扫描，候选不够时继续往下找（pgvector ≥ 0.8）
    await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    rows = (await db.execute(stmt.order_by(distance).limit(top_k))).all()
    
    # 每行是 (KnowledgeChunk 对象, 距离) 元组；距离转成相似度，保留 4 位小数
    hits = [
        Hit(
            chunk.id,
            chunk.resource_id,
            chunk.file_name,
            chunk.content,
            round(1 - dist, 4),
        )
        for chunk, dist in rows
    ]
    # 阈值在 Python 里过滤（原因见下方表格），所以返回条数可能少于 top_k
    return [h for h in hits if h.score >= min_score]
