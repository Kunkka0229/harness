"""文件上传业务：校验 → 哈希 → 去重 → 存对象存储 → 写元数据。"""

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import UploadFile
from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BadRequestError, NotFoundError, PayloadTooLargeError
from app.models import Resource, User
from app.services.storage import storage

# 扩展名 → (类别, 标准 MIME)。白名单：不在这里的一律拒绝
ALLOWED_TYPES: dict[str, tuple[str, str]] = {
    ".pdf": ("file", "application/pdf"),
    ".docx": ("file", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".txt": ("file", "text/plain"),
    ".md": ("file", "text/markdown"),
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".mp3": ("audio", "audio/mpeg"),
    ".wav": ("audio", "audio/wav"),
    ".m4a": ("audio", "audio/mp4"),
}

# 保留策略 → 有效期。None 表示永不过期，对应数据库 expire_at = NULL
RETENTION_TTL: dict[str, timedelta | None] = {
    "temporary": timedelta(hours=2),  # 临时文件，如聊天里随手发的截图
    "long": timedelta(days=30),
    "permanent": None,
}

_CHUNK = 1024 * 1024  # 1MB

class FileService:
    """文件业务服务：每个请求创建一个，绑定当前数据库会话和当前用户，所有查询都限定在该用户名下。"""
    
    def __init__(self, db: AsyncSession, user: User) -> None:
        """由路由函数传入依赖注入得到的 db 会话和当前登录用户。"""
        self.db = db
        self.user = user
        
    # ---------- 内部方法 ----------
    @staticmethod
    def _check_type(filename: str) -> tuple[str, str, str]:
        """按扩展名白名单校验文件类型，返回 (扩展名, 类别, 标准 MIME)。"""
        
        # suffix 取最后一个扩展名（a.tar.gz → .gz），lower() 让 .PDF 和 .pdf 一样处理
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_TYPES:
            raise BadRequestError(f"不支持的文件类型: {ext or '无扩展名'}", error="UNSUPPORTED_FILE_TYPE")
        kind, content_type = ALLOWED_TYPES[ext]
        return ext, kind, content_type
    
    @staticmethod
    async def _hash_and_size(file: UploadFile) -> tuple[int, str]:
        """分块读取：边读边算哈希，边统计大小，超限立即中止，不会把大文件整个读进内存。"""
        limit = settings.upload_max_mb * 1024 * 1024
        h, size = hashlib.sha256(), 0
        await file.seek(0)  # 保险起见从头读，防止调用前文件指针已被移动
        while chunk := await file.read(_CHUNK):
            size += len(chunk)
            if size > limit:
                raise PayloadTooLargeError(f"文件不能超过 {settings.upload_max_mb}MB")
            h.update(chunk)  # 增量更新哈希，结果与一次性对整个文件求哈希相同
        if size == 0:
            raise BadRequestError("文件为空")
        return size, h.hexdigest()  # hexdigest：64 位十六进制字符串，直接存库
    
    @staticmethod
    def _expire_at(retention: str) -> datetime | None:
        """根据保留策略算出过期时间；permanent 返回 None（永不过期）。"""
        
        ttl = RETENTION_TTL[retention]
        return datetime.now(UTC) + ttl if ttl else None
    
    async def _get_by_hash(self, sha256: str) -> Resource | None:
        """查当前用户是否已上传过相同内容的文件（去重用）。"""

        return await self.db.scalar(
            select(Resource).where(Resource.user_id == self.user.id, Resource.sha256 == sha256)
        )

    async def upload(self, file: UploadFile, purpose: str, retention: str) -> tuple[Resource, bool]:
        """上传一个文件：校验 → 算哈希 → 去重 → 存对象存储 → 写数据库元数据。

        - file：FastAPI 的 UploadFile，对应前端 FormData 里的文件字段。
          内容先缓存在内存或临时文件里（SpooledTemporaryFile），用 file.file 可以拿到类文件对象，
          file.filename 是原始文件名（可能为 None，也不可信，只用来取扩展名和展示）
        - purpose：用途，general 普通文件 / avatar 头像。路由层已用 Literal 校验过取值；
          avatar 会强制按 permanent 保存
        - retention：保留策略，temporary 2 小时 / long 30 天 / permanent 永久，
          用它查 RETENTION_TTL 算出 expire_at

        返回 (资源, 是否命中去重)：
        - Resource：新建的或已存在的那条 ORM 记录
        - bool：True 表示该用户之前传过相同内容（sha256 一样），直接复用了原记录，没有重复上传
        返回元组而不是只返回 Resource：路由要据此填 UploadResult.is_duplicate，前端可以提示“文件已存在”
        """
        
        ext, kind, content_type = self._check_type(file.filename or "")
        if purpose == "avatar" and kind != "image":
            raise BadRequestError("头像必须是图片")
        if purpose == "avatar":
            retention = "permanent"  # 头像不能过期
        size, sha256 = await self._hash_and_size(file)
        expire_at = self._expire_at(retention)
        
        # 1. 去重：同一用户上传过相同内容，只更新属性，不重复存储
        existing = await self._get_by_hash(sha256)
        if existing:
            existing.retention, existing.expire_at = retention, expire_at
            if purpose == "avatar":
                existing.purpose = "avatar"
                self.user.avatar = existing.object_key
            await self.db.commit()
            await self.db.refresh(existing)
            return existing, True
        
        # 2. 先上传对象存储，再写数据库
        # key 按“用户/类别/哈希.扩展名”组织：按用户前缀方便统计和批量清理，哈希保证同内容同 key
        object_key = f"user_{self.user.id}/{kind}/{sha256}{ext}"
        # 计算哈希时已经把文件读到末尾，必须回到开头，否则上传的是 0 字节
        await file.seek(0)
        # file.file 是底层的同步文件对象（SpooledTemporaryFile），boto3 需要的就是它
        await storage.put(object_key, file.file, size, content_type)

        resource = Resource(
            user_id=self.user.id, 
            kind=kind, 
            file_name=file.filename, 
            content_type=content_type,
            size=size,
            sha256=sha256, 
            object_key=object_key, 
            purpose=purpose,
            retention=retention, 
            expire_at=expire_at,
        )
        self.db.add(resource)
        if purpose == "avatar":
            self.user.avatar = object_key
        try:
            await self.db.commit()
        except IntegrityError:
            # 并发上传同一个文件：唯一约束兜底，返回已存在的记录
            await self.db.rollback()
            existing = await self._get_by_hash(sha256)
            if existing is None:
                raise
            return existing, True
        
        # refresh：重新从数据库读回 id、created_at 等由数据库生成的字段
        await self.db.refresh(resource)
        logger.info("文件上传成功 user={} key={} size={}", self.user.id, object_key, size)
        return resource, False
    
    async def get(self, resource_id: int) -> Resource:
        """按 id 查询当前用户的文件，查不到抛 404。"""
        # 条件里带上 user_id 防越权：别人的文件 id 也查不到，统一返回 404 而不是 403，不泄露“该 id 存在”
        res = await self.db.scalar(
            select(Resource).where(Resource.id == resource_id, Resource.user_id == self.user.id)
        )
        if res is None:
            raise NotFoundError("文件不存在")
        return res
    
    async def delete(self, resource_id: int) -> None:
        """删除文件：先删数据库记录，再删对象存储里的文件。"""
        
        res = await self.get(resource_id)  # 复用 get，顺带完成权限校验
        # 删的正好是当前头像时，把用户头像清空，避免 avatar 指向不存在的对象
        if self.user.avatar == res.object_key:
            self.user.avatar = None
        await self.db.delete(res)
        await self.db.commit()
        # 先删数据库再删文件：即使删文件失败，也只是留下一个孤儿文件（可以定期清理），
        # 不会出现“数据库里有记录但文件已经没了”的坏数据
        try:
            await storage.remove(res.object_key)
        except Exception:
            logger.exception("删除对象失败，等待定时任务清理: {}", res.object_key)
            