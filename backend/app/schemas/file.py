"""文件资源模型。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from app.schemas.common import ORMModel
from app.services.storage import storage

# Literal 类型：只允许这几个字符串值，传别的 FastAPI 自动返回 422，/docs 里还会显示成下拉框
Purpose = Literal["general", "avatar"]
Retention = Literal["temporary", "long", "permanent"]

class ResourceOut(ORMModel):
    """文件详情响应：从 Resource ORM 对象转换而来，附带一个临时访问 URL。"""

    # 字段名必须和 Resource 模型的属性名一致：from_attributes=True 按名字 getattr 取值
    id: int  # 文件 ID，查询详情、删除、聊天时引用附件都用它
    kind: str  # 文件大类：file 文档 / image 图片 / audio 音频，前端可据此选图标或预览方式
    file_name: str  # 上传时的原始文件名，用于列表展示
    content_type: str  # MIME 类型，如 application/pdf、image/png，前端判断能否在线预览
    size: int  # 文件大小（字节），前端自行格式化成 KB / MB
    purpose: str  # 用途：general 普通文件 / avatar 头像
    retention: str  # 保留策略：temporary 2 小时 / long 30 天 / permanent 永久
    # 过期时间，null 表示永久保存；datetime 会序列化成 ISO 8601 字符串，如 "2026-12-22T10:00:00Z"
    expire_at: datetime | None
    # RAG 解析状态（第 13 课）：none 不需要解析 / pending 排队中 / processing 解析中 / done 完成 / failed 失败
    # 前端可以据此显示“解析中…”并轮询
    parse_status: str
    doc_category: str | None  # 文档分类（第 13 课）：resume / study_material / general，图片等文件为 null
    created_at: datetime  # 上传时间
    # 对象存储里的 key：exclude=True 表示参与校验（从 ORM 对象读出来，供下面的 url 计算使用），但不输出到 JSON
    # 不返回给前端的原因：它暴露了存储的目录结构，而且前端拿到也没用（桶是私有的，必须用预签名 URL 访问）
    object_key: str = Field(exclude=True)  # 内部字段，不返回给前端
    
    @computed_field  # 计算字段：会出现在响应里
    @property
    def url(self) -> str:
        """序列化时现算一个预签名 URL：每次请求都拿到新的、1 小时有效的链接。"""
        # 只是本地计算签名，不发网络请求，所以放在序列化阶段调用也不会拖慢接口
        return storage.presigned_url(self.object_key)
    
class UploadResult(BaseModel):
    """上传接口的响应体。"""

    file: ResourceOut
    is_duplicate: bool  # True 表示之前上传过相同内容，复用了原文件
    