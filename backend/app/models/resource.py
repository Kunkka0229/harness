"""文件资源元数据（文件本体在对象存储中）。"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

class Resource(IdMixin, TimestampMixin, Base):
    """一条上传文件的元数据记录；文件内容本身按 object_key 存在对象存储里。"""
    
    __tablename__ = "resources"
    __table_args__ = (
        # 用户级去重：代码层先查一次，数据库唯一约束兜底
        UniqueConstraint("user_id", "sha256"),
        {"comment": "文件资源元数据"},
    )
    
    # 文件属于哪个用户。所有查询都带 user_id 条件，防止访问别人的文件
    # ondelete="CASCADE"：删除用户时数据库自动删掉他的文件记录（对象存储里的文件需要另行清理）
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    # 文件大类：由扩展名白名单 ALLOWED_TYPES 推出来，也是 object_key 的第二段目录（user_1/image/...）
    kind: Mapped[str] = mapped_column(String(16), comment="file 文档 / image 图片 / audio 音频")
    # 用户上传时的原始文件名，只用于展示和下载时的文件名；不参与存储路径，避免路径穿越和特殊字符问题
    file_name: Mapped[str] = mapped_column(String(255), comment="原始文件名")
    # MIME 类型，如 application/pdf、image/png；预签名 URL 访问时作为响应头，浏览器据此决定预览还是下载
    content_type: Mapped[str] = mapped_column(String(128))  # 后端按扩展名映射的标准 MIME，不是前端传的
    # 文件大小，单位字节。前端可以格式化成 KB / MB 显示
    size: Mapped[int] = mapped_column(BigInteger, comment="字节数")  # BigInteger：int4 最大约 2GB，大文件会溢出
    # 文件内容的“指纹”：内容相同哈希就相同，和文件名无关。配合上面的唯一约束实现同一用户内去重
    sha256: Mapped[str] = mapped_column(String(64))  # SHA-256 十六进制摘要固定 64 个字符
    # 文件在对象存储里的位置，格式 user_{id}/{kind}/{sha256}{扩展名}。只给后端用，不返回给前端
    # 前端要访问文件时，后端用它生成临时的预签名 URL
    object_key: Mapped[str] = mapped_column(String(512), comment="对象存储中的 key")
    # 用途：general 普通文件 / avatar 头像。头像会强制永久保存，并写到 users.avatar 上
    purpose: Mapped[str] = mapped_column(String(16), default="general", comment="general / avatar")
    # 保留策略：temporary 2 小时 / long 30 天 / permanent 永久，上传时据此算出下面的 expire_at
    retention: Mapped[str] = mapped_column(String(16), default="long", comment="temporary / long / permanent")
    # 过期时间：NULL 表示永久。第 08 课的定时任务会按这个字段清理
    # timezone=True → PG 的 timestamptz，带时区，不会有差 8 小时的问题
    # index=True：定时任务按 expire_at < now() 扫描过期文件，建索引避免全表扫描
    expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    # 第 13 课 RAG 解析状态：none 不需要解析 / pending / processing / done / failed
    # default 是 Python 端插入时的默认值；server_default 写进表结构，直接写 SQL 插入时也生效
    parse_status: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    # 文档分类（第 13 课 RAG 用）：resume 简历 / study_material 学习资料 / general 其他
    # 可以为空：图片、音频等不需要解析的文件没有分类
    doc_category: Mapped[str | None] = mapped_column(String(32), comment="resume / study_material / general")
    