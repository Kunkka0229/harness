"""提示词模板模型。"""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel

class PromptCreate(BaseModel):
    """新建模板版本的请求体。版本号由后端自动生成，前端不能指定。"""

    # 智能体名，如 study_tutor；max_length 与数据库 String(64) 对齐，超长在接口层就返回 422，而不是等到入库报错
    agent_name: str | None = Field(default=None, max_length=64, description="不传表示创建该场景的公共模板")
    scene: str = Field(max_length=64)  # 业务场景，必填；和 agent_name 一起确定是哪一组模板
    # 模板正文；min_length=1 拦住空模板，max_length 防止误贴超长内容（提示词越长，每次对话的 token 成本越高）
    content: str = Field(min_length=1, max_length=20000)
    # 模板里用到的 {变量} 名列表，如 ["target_job"]；default_factory=list：每个请求生成新列表，不共享同一个 []
    variables: list[str] = Field(default_factory=list)
    description: str | None = Field(default=None, max_length=255)  # 版本说明，如“语气改得更温和”，回滚时据此挑版本
    # 默认 False：先建草稿、确认无误再单独激活；传 True 则创建后立刻切换为生效版本（旧的生效版本自动失效）
    activate: bool = Field(default=False, description="创建后立即生效")

class PromptOut(ORMModel):
    """模板版本的响应模型。"""

    # 字段名必须和 PromptTemplate 模型的属性名一致：ORMModel 开了 from_attributes，按名字从 ORM 对象取值
    id: int  # 模板行主键；激活、回滚某个版本时用它指定
    agent_name: str | None  # 所属智能体；null 表示该场景的公共模板
    scene: str  # 业务场景
    version: int  # 版本号，同一 (agent_name, scene) 下从 1 递增，由后端生成
    content: str  # 模板正文，可能包含 {变量} 占位符（返回的是原始模板，不是渲染后的结果）
    variables: list[str]  # 模板里用到的变量名列表
    description: str | None  # 版本说明
    is_active: bool  # 是否为当前生效版本；同一组里最多一个 true（由部分唯一索引保证）
    created_at: datetime  # 创建时间，序列化成 ISO 8601 字符串；版本列表里可以据此看修改历史
    # 没有返回 created_by / updated_at：管理后台暂时用不到，需要时再加，响应模型只暴露必要字段
    