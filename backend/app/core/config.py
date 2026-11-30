"""应用配置：按 APP_ENV 分层读取 .env 文件，再被系统环境变量覆盖。"""


from functools import lru_cache
import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录（app 的上一级），保证无论从哪里启动都能找到 .env
BASE_DIR = Path(__file__).resolve().parents[2]
APP_ENV = os.getenv("APP_ENV", "development")

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # 后面的文件覆盖前面的；系统环境变量优先级最高
        env_file=(BASE_DIR / ".env", BASE_DIR / f".env.{APP_ENV}"),
        env_file_encoding="utf-8",
        extra="ignore",  # .env 里有本类没声明的键时忽略，不报错
    )
    
    # ---------- 基础 ----------
    app_name: str = "AI 面试学习助手"
    app_env: str = APP_ENV
    debug: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173"  # 逗号分隔
    api_prefix: str = "/api/v1"
    
    # ---------- 数据库 ----------
    database_url: str  # 必填，没配置启动即报错
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False  # True 会打印每条 SQL，调试时很有用

    # ---------- Redis ----------
    redis_url: str = "redis://127.0.0.1:6379/0"
    
    # ---------- JWT ----------
    jwt_secret: str  # 必填，生产环境至少 32 位随机字符串
    jwt_algorithm: str = "HS256" # JWT 签名算法
    access_token_expire_minutes: int = 30 # 访问令牌过期时间（分钟）
    refresh_token_expire_days: int = 7 # 刷新令牌过期时间（天）

    # ---------- 对象存储（S3 协议） ----------
    # http://127.0.0.1:9001/rustfs/console/ 
    s3_endpoint: str = "http://127.0.0.1:9000"  # 带协议头；生产环境如 https://oss-cn-hangzhou.aliyuncs.com
    s3_access_key: str = "rustfsadmin"
    s3_secret_key: str = "rustfsadmin"
    s3_bucket: str = "ai-resources" # 存储桶名称；生产环境如 ai-resources
    s3_region: str = "us-east-1"  # 自建存储随便填一个即可；云厂商填真实区域，如 cn-hangzhou
    s3_addressing_style: str = "path"  # path：endpoint/bucket/key（自建存储）；virtual：bucket.endpoint/key（阿里云 OSS 必须用这个）
    upload_max_mb: int = 20

    # ---------- Celery ----------
    celery_broker_url: str = "redis://127.0.0.1:6379/1"  # 和缓存用不同的库，互不影响
    # 任务返回值存放的位置，同样单独用一个 Redis 库
    celery_result_backend: str = "redis://127.0.0.1:6379/2"
    # 下面的时区决定 beat 里 crontab 按哪个时区的钟点触发
    timezone: str = "Asia/Shanghai"

    # ---------- 大模型（OpenAI 兼容协议）----------
    llm_api_key: str = ""  # 留空表示未配置，调用时返回 503 LLM_NOT_CONFIGURED；真实 Key 只放 .env
    llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"  # 阿里百炼
    llm_model: str = "qwen-plus"  # 默认模型名，必须是 base_url 对应厂商支持的名字
    llm_temperature: float = 0.7  # 随机性，0~2，越大越发散
    llm_max_tokens: int = 2048  # 单次回复最多生成的 token 数
    llm_timeout: int = 60  # 秒
    
    # ---------- Embedding ----------
    # 向量模型名（阿里百炼）；换模型通常也要换维度，并重新向量化已有数据
    embedding_model: str = "text-embedding-v4"
    # 向量维度：必须和数据库 vector(N) 列的 N 一致，否则写入时报错
    embedding_dims: int = 1024
    embedding_api_key: str = ""  # 留空则复用 llm_api_key
    embedding_base_url: str = ""  # 留空则复用 llm_base_url

    s3_public_endpoint: str = ""  # 浏览器访问对象存储的地址（如 https://files.example.com），留空则与 s3_endpoint 相同

    # ---------- 可观测性 ----------
    # 两个 Key 都留空时不启用 Langfuse，本地开发和测试不受影响
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "http://localhost:3000"  # Langfuse 服务地址，私有化部署时改成自己的域名
    
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"
    
@lru_cache
def get_settings() -> Settings:
    """进程内单例：第一次调用时加载，之后复用。"""
    return Settings()

settings = get_settings()