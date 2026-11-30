"""对象存储封装（S3 协议，兼容 RustFS / 阿里云 OSS / 腾讯云 COS / AWS S3）。

boto3 是同步 SDK，网络调用统一放到线程池执行，不阻塞事件循环。
"""

from datetime import timedelta
from typing import Any, BinaryIO

import boto3  # AWS 官方 SDK，客户端库，不需要启动服务
from botocore.config import Config  # botocore 是 boto3 的底层库，客户端的高级配置在这里
from botocore.exceptions import ClientError  # 服务端返回错误（404、403 等）时抛出的异常
from fastapi.concurrency import run_in_threadpool

from app.core.config import settings

# 客户端配置：模块加载时创建一次，所有客户端共用
_CONFIG = Config(
    signature_version="s3v4",  # 必须显式指定：自定义 endpoint 时 boto3 生成的预签名 URL 默认是旧的 V2 签名
    # 地址风格：path → http://host/bucket/key（自建存储）；virtual → http://bucket.host/key（阿里云 OSS 必须用）
    s3={"addressing_style": settings.s3_addressing_style},
    max_pool_connections=50,  # 默认只有 10 个连接，线程池并发上传时会不够用
    # boto3 1.36 起默认给每次上传计算 CRC32 校验和。RustFS、AWS 都支持，但部分 S3 兼容服务（尤其旧版本）不支持，
    # 改为“仅在接口要求时计算”，换存储厂商时少踩一个坑
    request_checksum_calculation="when_required",
    response_checksum_validation="when_required",
)

# 返回 Any：boto3 的方法是运行时动态生成的，没有类型提示
# 写成函数而不是直接创建：第 16 课要用不同的 endpoint 再创建一个“对外地址”的客户端
def _client(endpoint: str) -> Any:
    return boto3.client(
        "s3",  # 服务名：boto3 能操作所有 AWS 服务，这里指定 S3
        endpoint_url=endpoint, # 生产环境如 https://oss-cn-hangzhou.aliyuncs.com
        # 参数名带 aws_ 前缀只是历史原因，填任何 S3 兼容服务的密钥都可以（本地是 rustfsadmin）
        aws_access_key_id=settings.s3_access_key,  # 相当于用户名
        aws_secret_access_key=settings.s3_secret_key,  # 相当于密码，只用来计算签名，不会明文发出去
        region_name=settings.s3_region, # 生产环境如 cn-hangzhou
        config=_CONFIG,
    )

class ObjectStorage:
    """对外只暴露 ensure_bucket / put / get_bytes / remove / presigned_url，业务代码不直接接触 boto3。"""

    def __init__(self) -> None:
        self.bucket = settings.s3_bucket  # 所有文件放在这一个桶里，靠 key 前缀 user_{id}/ 区分用户
        # boto3 client 是线程安全的，内部自带连接池，整个进程共用一个即可
        self.client = _client(settings.s3_endpoint)
         # 预签名只在本地计算签名、不发请求，所以可以用一个“对外地址”的客户端来签名
        self.public_client = _client(settings.s3_public_endpoint or settings.s3_endpoint)
    
    async def ensure_bucket(self) -> None:
        """确保桶存在：不存在就创建。应用启动时（lifespan）调用一次。

        幂等：调用多少次结果都一样，桶已存在时什么也不做。
        S3 协议没有“桶是否存在”的专门接口，标准做法是发 HEAD 请求探测：
        存在 → 200；不存在 → 404；没权限 → 403。
        """
        try:
            # HEAD 请求只返回状态码、不返回内容，是最轻量的探测方式
            # boto3 是同步的，放进线程池执行，避免阻塞事件循环
            await run_in_threadpool(self.client.head_bucket, Bucket=self.bucket)
        except ClientError as exc:
            # exc.response 是服务端返回的错误信息，Code 是错误码字符串
            # HEAD 请求没有响应体，所以不存在时拿到的是 "404"；有些服务会返回 "NoSuchBucket"，两种都算不存在
            if exc.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                raise  # 403 等其他错误说明密钥或权限配置有问题，不能当作“不存在”去创建，直接抛出
            await run_in_threadpool(self.client.create_bucket, Bucket=self.bucket)
    
    async def put(self, key: str, data: BinaryIO, length: int, content_type: str) -> None:
        """上传一个对象（同 key 已存在则覆盖）。

        - key：对象在桶里的“路径”，如 user_1/file/<sha256>.pdf。S3 没有真正的目录，斜杠只是 key 的一部分，
        控制台按斜杠把它显示成文件夹
        - data：类文件对象（如 UploadFile.file），boto3 会边读边发，不需要先把整个文件读成 bytes
        - length：字节数。传给 ContentLength 后 boto3 不必为了算长度先把流读一遍，也能让服务端校验是否传完整
        - content_type：存进对象元数据，之后用预签名 URL 访问时作为响应头返回，
        浏览器据此决定是直接显示图片/PDF 还是下载
        """
        # run_in_threadpool(函数, *参数, **关键字参数)：把同步的 put_object 丢进线程池执行，
        # 当前协程在等待期间让出事件循环，其他请求照常处理
        await run_in_threadpool(
            self.client.put_object,
            Bucket=self.bucket, 
            Key=key, 
            Body=data, 
            ContentLength=length, 
            ContentType=content_type,
        )
        
    async def get_bytes(self, key: str) -> bytes:
        """把整个对象读进内存并返回 bytes。用于后端需要处理文件内容的场景（如第 13 课解析 PDF）。

        - key：要读取的对象 key，即数据库 resources.object_key 字段
        注意：只适合几十 MB 以内的文件；给前端下载请用 presigned_url，流量不经过后端。
        对象不存在时 boto3 抛 ClientError（错误码 NoSuchKey），由调用方决定如何处理。
        """
        # 定义一个内部同步函数，把“发请求 + 读流 + 关闭”这几步打包成一次，整体放进线程池。
        # 如果只把 get_object 放进线程池、再在协程里 read()，读流这一步仍会阻塞事件循环
        def _read() -> bytes:
            """在线程池里执行的同步部分：下载对象并读完响应体。"""
            
            # get_object 返回 dict，元数据（ContentType、ContentLength 等）和 Body（StreamingBody 流）都在里面
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
            with resp["Body"] as body:  # 读完自动关闭流，把 HTTP 连接还回连接池
                return body.read()
        
        return await run_in_threadpool(_read)

    async def remove(self, key: str) -> None:
        """删除一个对象。删除文件记录（FileService.delete）和定时清理过期文件时调用。

        - key：要删除的对象 key
        """
        # S3 协议的删除本身就是幂等的：对象不存在也返回成功
        await run_in_threadpool(self.client.delete_object, Bucket=self.bucket, Key=key)
    
    def presigned_url(self, key: str, expires: timedelta = timedelta(hours=1)) -> str:
        """生成一个临时下载链接，前端拿着它直接访问对象存储，不经过后端。

        - key：要授权访问的对象 key
        - expires：有效期，默认 1 小时。用 timedelta 而不是裸秒数，调用方写 timedelta(minutes=10) 更不容易搞错单位
        Schema 的 computed_field（ResourceOut.url、UserOut.avatar_url）在序列化响应时调用它。
        """
        # 纯本地计算签名、不发网络请求，所以是同步方法，不需要放线程池
        # 用 public_client 签名：URL 中的主机名会参与签名，必须是浏览器实际访问的地址
        return self.public_client.generate_presigned_url(
            "get_object",  # 授权的操作：只允许 GET 下载这个对象，拿到链接的人不能上传或删除
            Params={"Bucket": self.bucket, "Key": key},  # 签名绑定了 bucket + key，改 URL 里的路径签名就失效
            ExpiresIn=int(expires.total_seconds()),  # boto3 要的是整数秒
        )
        
storage = ObjectStorage()
