"""各智能体的结构化输出。Field 的 description 会作为参数说明发给模型，写清楚很重要。"""

from pydantic import BaseModel, Field

# ⚠️ 下面 4 个类会被 with_structured_output 转成工具定义发给模型：
# 类的 docstring 会变成工具描述，所以这里只用 # 注释，不写 docstring

# 出题官输出的单道题
class Question(BaseModel):
    topic: str = Field(description="考察的知识点，如：Python GIL")
    question: str = Field(description="面试问题，口语化，一次只问一件事")
    # ge/le 既写进 JSON Schema 提示模型，也会在解析时校验：模型给出越界值会直接报校验错误
    difficulty: int = Field(ge=1, le=5, description="难度 1~5")
    
# 出题官的完整输出：结构化输出的顶层必须是一个对象，所以用一个类把列表包起来
class QuestionPlan(BaseModel):
    questions: list[Question] = Field(description="按由浅入深排列的面试题")
    
# 评估官对一次回答的打分结果；need_follow_up 决定图里走“追问”还是“下一题”分支
class Evaluation(BaseModel):
    score: int = Field(ge=0, le=10, description="得分 0~10")
    feedback: str = Field(description="对回答的点评：先说亮点，再说遗漏，100 字以内")
    # default_factory=list：每个实例各自新建一个空列表，避免多个实例共用同一个可变默认值
    missing_points: list[str] = Field(default_factory=list, description="回答中遗漏的关键知识点")
    need_follow_up: bool = Field(description="回答是否模糊或不完整，需要追问")
    follow_up_question: str = Field(default="", description="need_follow_up 为 true 时的追问问题")

# 报告官的最终总结；weak_topics 会被合并进用户画像
class Report(BaseModel):
    overall_score: int = Field(ge=0, le=100, description="综合得分 0~100")
    summary: str = Field(description="总体评价，200 字以内")
    strengths: list[str] = Field(description="表现好的方面")
    weak_topics: list[str] = Field(description="需要加强的知识点，每项不超过 10 个字")
    suggestions: list[str] = Field(description="具体的学习建议")
    