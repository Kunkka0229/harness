"""offset 分页工具。"""

from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

async def paginate(
    db: AsyncSession,  # SQLAlchemy 异步会话
    stmt: Select,  # SQLAlchemy 查询语句，必须是 select() 生成的对象，不能是 ORM 对象
    page: int,  # 页码，从 1 开始
    page_size: int # 每页条数，最大 100
) -> dict[str, Any]:
    """传入一个查询语句，返回 PageResult 结构的 dict。"""
    # 第 1 条 SQL：查总数
    # 把原查询包成子查询再 count，保证过滤条件完全一致
    #   SELECT count(*) FROM (SELECT ... FROM chat_sessions WHERE user_id=1 AND mode='study') AS anon_1
    # order_by(None)：去掉原查询的排序，数个数不需要排序，省掉无用的排序开销
    # subquery()：把 stmt 变成可以放进 FROM 里的子查询
    # scalar：结果只有一行一列（总数），直接取出这个数字
    total = await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    # 第 2 条 SQL：查当前页数据
    #   SELECT ... WHERE ... ORDER BY updated_at DESC LIMIT 20 OFFSET 40   （page=3, page_size=20）
    # offset = 跳过前面几页的条数；limit = 本页最多取几条
    # scalars().all()：每行取第一列（ORM 对象），组成列表
    rows = (await db.scalars(stmt.offset((page - 1) * page_size).limit(page_size))).all()
    # total or 0：count 理论上不会返回 None，兜底一下让类型检查器放心
    return {"items": list(rows), "total": total or 0, "page": page, "page_size": page_size}