"""模拟面试接口模型。"""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel

class InterviewStart(BaseModel):
    """开始面试的请求体。"""

    session_id: int = Field(gt=0)
    # 题目数量上限 10：每道题都要调用多次大模型，限制住单场面试的耗时和成本
    num_questions: int = Field(default=3, ge=1, le=10)
    
class InterviewAnswer(BaseModel):
    """提交回答的请求体。"""

    # max_length 防止超长输入撑爆提示词（和 token 费用）
    answer: str = Field(min_length=1, max_length=5000)
    
class InterviewOut(ORMModel):
    """面试详情的响应模型，ORMModel 支持直接从 ORM 对象转换。"""

    id: int
    session_id: int
    status: str
    num_questions: int
    current_question: str | None
    qa: list[dict]
    report: dict | None
    created_at: datetime
    
class InterviewTurn(BaseModel):
    """每一轮的返回：上一题的点评（如果有）+ 下一题，或者最终报告。"""

    interview: InterviewOut
    last_evaluation: dict | None = None  # 第一轮还没有回答，所以为 None
    next_question: str | None = None  # 为 None 表示面试已结束，前端据此切换到报告页
    is_follow_up: bool = False  # 前端可以用它把追问显示成不同的样式
    