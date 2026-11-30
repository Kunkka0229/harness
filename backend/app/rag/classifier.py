"""文档分类：关键词计分。显式指定的分类优先。

分类结果写进 knowledge_chunks.doc_category，检索时用来过滤：
比如面试官智能体只查 resume，学习导师优先查 study_material。
"""

# 分类取值用常量而不是到处手写字符串：拼错时 IDE 会直接报错，而 "resum" 这种字符串拼错不会
RESUME = "resume"  # 简历
STUDY = "study_material"  # 学习资料（教材、笔记、题目）
GENERAL = "general"  # 其他 / 识别不出来时的兜底
CATEGORIES = {RESUME, STUDY, GENERAL}  # 合法分类集合，用来校验用户显式传入的值

# 关键词表：命中越多，越像这一类。用元组（tuple）而不是列表：内容固定不变，元组表达“只读”
# 简历特征：简历模板里几乎必有的小节标题
_RESUME_KEYWORDS = ("工作经历", "项目经历", "教育背景", "个人信息", "求职意向", "专业技能", "自我评价", "联系方式", "实习经历")
# 学习资料特征：教材 / 讲义常见的章节和题型用词
_STUDY_KEYWORDS = ("第一章", "第一节", "知识点", "练习题", "定义", "定理", "例题", "课程", "总结")

def infer_category(text: str, explicit: str | None = None) -> str:
    """推断文档分类：用户上传时指定了合法分类就直接用，否则按关键词命中数打分。由入库流水线调用。"""
    
    if explicit in CATEGORIES:  # 非法值（如拼错）会被忽略，转为自动识别
        return explicit
    head = text[:3000]  # 只看开头部分：简历的特征都集中在前面，也能节省计算
    # True 在 sum 里当 1 计算，相当于统计命中了几个关键词
    resume = sum(kw in head for kw in _RESUME_KEYWORDS)
    study = sum(kw in head for kw in _STUDY_KEYWORDS)
    if resume == study == 0:  # 链式比较：两者都为 0
        return GENERAL
    return RESUME if resume >= study else STUDY  # 平局时偏向简历
    