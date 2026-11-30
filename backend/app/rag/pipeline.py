"""入库流水线：下载 → 解析 → 分类 → 切片 → 向量化 → 写库，并维护 parse_status。"""

from pathlib import Path

from fastapi.concurrency import run_in_threadpool
from loguru import logger
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeChunk, Resource
from app.rag.chunker import split_text
from app.rag.classifier import infer_category
from app.rag.embedder import embed_texts
from app.rag.parser import UnsupportedDocumentError, extract_text
from app.services.storage import storage

async def ingest_resource(db: AsyncSession, resource_id: int) -> int:
    """返回写入的切片数。失败时把状态置为 failed 并重新抛出异常（由调用方决定是否重试）。"""

    res = await db.get(Resource, resource_id)
    # 资源已被删除（任务排队期间用户删了）或不是文档类：静默跳过，不算失败
    if res is None or res.kind != "file":
        return 0
    res.parse_status = "processing"
    await db.commit()  # 先单独提交状态，前端轮询时能马上看到“处理中”

    try:
        data = await storage.get_bytes(res.object_key)
        # 解析是 CPU 密集型操作，放到线程池执行，不阻塞事件循环
        text = await run_in_threadpool(extract_text, data, Path(res.file_name).suffix)
        if not text.strip():
            raise UnsupportedDocumentError("没有提取到任何文本")
        
        # res.doc_category 是上传时用户指定的分类（可能为空），优先于自动识别
        category = infer_category(text, res.doc_category)
        chunks = split_text(text)
        # 先算完向量再动数据库：调用外部接口耗时长，不要在此期间持有删除切片产生的行锁
        vectors = await embed_texts(chunks)
        # 覆盖写：同一个资源重新解析时，先删除旧的切片
        await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.resource_id == res.id))
        # add_all 接受任意可迭代对象，这里传生成器表达式；chunk_index 记录切片在原文中的顺序
        db.add_all(
            KnowledgeChunk(
                user_id=res.user_id, 
                resource_id=res.id, 
                file_name=res.file_name,
                doc_category=category, 
                chunk_index=i, 
                content=chunk, 
                embedding=vec,
            )
            for i, (chunk, vec) in enumerate(zip(chunks, vectors, strict=True))
        )
        res.parse_status, res.doc_category = "done", category
        await db.commit()  # 切片和状态在同一个事务中提交：要么都成功，要么都不生效
        # loguru 用 {} 占位、参数单独传：日志级别被过滤时不会白白格式化字符串
        logger.info("入库完成 resource={} category={} chunks={}", res.id, category, len(chunks))
        return len(chunks)
    except Exception:
        # 先回滚：清掉本次事务里未提交的删除/插入，会话才能继续执行新的语句
        await db.rollback()
        # rollback 之后 ORM 对象已失效，用一条 UPDATE 语句更新状态
        await db.execute(update(Resource).where(Resource.id == resource_id).values(parse_status="failed"))
        await db.commit()
        logger.exception("入库失败 resource={}", resource_id)  # exception() 会自动附带完整堆栈
        raise  # 原样抛出，Celery 根据异常类型决定是否重试
    
