"""文件接口。"""

from typing import Annotated

from fastapi import APIRouter, File, Form, Path, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession
from app.schemas.common import ApiResponse, ok
from app.schemas.file import Purpose, ResourceOut, Retention, UploadResult
from app.services.file_service import FileService
# 直接导入函数；以后写测试要 monkeypatch 它时，需改回 from app.worker.tasks import rag as rag_tasks
from app.worker.tasks.rag import enqueue_ingest

router = APIRouter(prefix="/files", tags=["files"])

# 可复用的路径参数类型：必须是正整数，否则 FastAPI 直接返回 422
FileId = Annotated[int, Path(gt=0)]

@router.post("", response_model=ApiResponse[UploadResult], status_code=status.HTTP_201_CREATED, summary="上传文件")
async def upload(
    user: CurrentUser,
    db: DbSession,
    # UploadFile：FastAPI 把上传内容先放进 SpooledTemporaryFile（小文件在内存、大文件落临时磁盘），不会撑爆内存
    file: Annotated[UploadFile, File(description="文件")],
    purpose: Annotated[Purpose, Form()] = "general",
    retention: Annotated[Retention, Form()] = "long",
    doc_category: Annotated[str | None, Form(description="resume / study_material / general，不传则自动识别")] = None,
):
    """上传文件（multipart/form-data）；文档类文件上传后自动投递后台入库任务。"""
    
    # dup 表示命中了秒传（同一用户已上传过相同内容的文件）
    resource, dup = await FileService(db, user).upload(file, purpose, retention)

    # 文档类资源：标记为待解析并投递后台任务（已经解析成功的重复文件不再处理）
    if resource.kind == "file" and resource.parse_status in ("none", "failed"):
        resource.parse_status = "pending"
        if doc_category:
            resource.doc_category = doc_category
        # 必须先提交再投递：否则 worker 可能在事务提交前就开始执行，读到的还是旧状态
        await db.commit()
        await db.refresh(resource)  # 提交后对象属性已过期，刷新一次，后面序列化返回时不会触发隐式查询
        # delay() 是同步的网络调用（连接 Redis），放到线程池执行
        await run_in_threadpool(enqueue_ingest, resource.id)
            
    return ok({"file": resource, "is_duplicate": dup})

@router.get("/{file_id}", response_model=ApiResponse[ResourceOut], summary="文件详情（含临时访问 URL）")
async def get_file(file_id: FileId, user: CurrentUser, db: DbSession):
    """查看自己的某个文件详情，响应里的 url 是 1 小时有效的预签名链接。"""
    
    return ok(await FileService(db, user).get(file_id))

@router.delete("/{file_id}", response_model=ApiResponse[None], summary="删除文件")
async def delete_file(file_id: FileId, user: CurrentUser, db: DbSession):
    """删除自己的某个文件（数据库记录 + 对象存储文件）。"""
    
    await FileService(db, user).delete(file_id)
    return ok(message="已删除")
