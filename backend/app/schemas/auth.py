"""认证相关模型。

请求模型（前端 → 后端）：LoginRequest / RefreshRequest / LogoutRequest，前端传的是 JSON，继承 BaseModel
响应模型（后端 → 前端）：TokenPair，由我们自己构造，不来自数据库，所以也不需要 ORMModel
"""

from pydantic import BaseModel, Field

class LoginRequest(BaseModel):
    """登录请求。"""

    # 只校验长度，不套用注册时的强度规则：老用户的密码可能是规则变严之前设的，强校验会让他们登不上
    # min_length=1 拦住空字符串；max_length 防止超长密码拖慢 Argon2 计算
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)

class RefreshRequest(BaseModel):
    """用 refresh_token 换一对新令牌（令牌轮换：旧的 refresh 用过即作废）。"""

    refresh_token: str

class LogoutRequest(BaseModel):
    """登出请求。access_token 从 Authorization 请求头拿，这里只需要 refresh_token。"""

    # 可选：传了就顺便吊销 refresh，使它无法再换新令牌；
    # 不传也能登出，只是 access 进黑名单，refresh 要等自然过期
    refresh_token: str | None = None

class TokenPair(BaseModel):
    """登录、刷新成功后返回的双令牌。"""

    access_token: str   # 短期令牌（分钟级），每次请求放在 Authorization: Bearer <token> 头里
    refresh_token: str  # 长期令牌（天级），只用来调 /auth/refresh 换新令牌，不用于访问业务接口
    token_type: str = "bearer"  # OAuth2 规范字段，告诉前端请求头前缀用 Bearer
    expires_in: int  # access_token 有效秒数，前端可以据此提前刷新
