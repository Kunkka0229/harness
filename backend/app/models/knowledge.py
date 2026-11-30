"""知识库切片：文本 + 向量。"""

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import settings
from app.db.base import Base, IdMixin, TimestampMixin

# IdMixin 提供自增主键 id，TimestampMixin 提供 created_at / updated_at，Base 是所有模型的基类
class KnowledgeChunk(IdMixin, TimestampMixin, Base):
    """知识库切片表：一行 = 一段文本 + 它的向量，检索时按 user_id 过滤后做向量相似度排序。

    数据从哪来：用户上传文件（resources 表一行）→ 后台解析出全文 → 切成几百字一段
    → 每段调 Embedding 模型得到向量 → 每段写入本表一行。所以一个文件对应本表多行。
    """

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        # 名字传 None 让 SQLAlchemy 按命名约定自动生成；联合索引服务于“某用户某类文档”的过滤
        Index(None, "user_id", "doc_category"),
        # HNSW 近似最近邻索引，按余弦距离组织；没有它，每次检索都要和全表所有向量逐一计算
        Index(
            "ix_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",  # 索引类型：HNSW（图结构的近似最近邻）
            # 操作符类决定距离算法：必须和查询时用的 cosine_distance（<=>）一致，否则索引不会被用上
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        # 元组最后一个元素可以是 dict，用来传表级参数（这里是表注释）
        {"comment": "RAG 文本切片"},
    )
    
    # 冗余存 user_id：检索时直接 WHERE user_id = ?，不用再 JOIN resources 表做权限过滤
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    # 来自哪个上传文件；ondelete=CASCADE：删文件时它的所有切片由数据库自动删掉。
    # 这正是用 pgvector 的好处：向量和业务数据在同一个库里，能用外键保证一致；
    # 若用独立的向量数据库（Milvus 等），就得自己写代码同步删除，容易漏删留下“幽灵切片”
    # index=True：按文件查/删切片时用
    resource_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("resources.id", ondelete="CASCADE"), index=True)
    file_name: Mapped[str] = mapped_column(String(255))  # 冗余文件名：回答时展示引用来源，不用再查 resources
    doc_category: Mapped[str] = mapped_column(String(32))  # resume / study_material / general
    chunk_index: Mapped[int] = mapped_column(Integer)  # 在原文中的顺序，从 0 开始
    # 切片原文：检索命中后，把它拼进提示词交给大模型（向量只用来找，真正给模型看的是这段文字）
    content: Mapped[str] = mapped_column(Text)
    # content 的向量表示，即那 1024 个数字（维度来自配置 embedding_dims）。
    # pgvector 提供的 Vector 列类型，Python 侧用 list[float] 读写；维度在建表时固定，
    # 换一个维度不同的 Embedding 模型，就得改表结构并把所有切片重新向量化
    # 向量
    embedding: Mapped[list[float]] = mapped_column(Vector(settings.embedding_dims))
    