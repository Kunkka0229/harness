"""用户画像模型。在入口处就约束好长度和数量，这是防提示词注入的第一道防线。"""

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.common import ORMModel

# 单个标签：去掉首尾空白，1~32 个字符
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]

# 继承 BaseModel：数据来自前端 JSON，不需要从 ORM 对象读取
class ProfileIn(BaseModel):
    """保存画像的请求体（PUT 整体替换，所有字段都会写入）。"""

    # 字段都有默认值，前端没传的字段会被写成 None 或 []，即“清空”。PUT 是整体替换，前端要把完整画像都发上来
    # 文本字段的 max_length 与数据库列的 String(n) 一致：超长在入口直接 422，不会等到写库时报错
    target_job: str | None = Field(default=None, max_length=64)  # 目标岗位，如“Python 后端”
    years_experience: str | None = Field(default=None, max_length=32)  # 工作年限，自由填写，如“3 年”“应届”
    target_level: str | None = Field(default=None, max_length=32)  # 目标级别：初级 / 中级 / 高级
    # 用在 list 上的 max_length 限制的是元素个数；每个元素的长度由 Tag 自己约束
    # default_factory=list：每次新建一个空列表，避免多个实例共用同一个可变默认值
    target_skills: list[Tag] = Field(default_factory=list, max_length=20)  # 想掌握的技能标签，如 ["FastAPI", "Redis"]
    # 薄弱点：用户可以手动填写，模拟面试结束后也会把报告里的 weak_topics 合并进来（最多保留 10 个）
    weak_topics: list[Tag] = Field(default_factory=list, max_length=10)

# 继承 ORMModel（from_attributes=True）：可以直接用 UserProfile ORM 对象构造，按属性名取值
class ProfileOut(ORMModel):
    """画像响应模型。"""

    # 不加 Field 约束：数据来自自己的数据库，入库前已校验过；响应模型只负责决定返回哪些字段
    target_job: str | None
    years_experience: str | None
    target_level: str | None
    # 数据库里是 JSONB 数组，取出来就是 list[str]；没有数据时是 []（server_default '[]'），不会是 None
    target_skills: list[str]
    weak_topics: list[str]