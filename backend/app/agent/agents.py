"""智能体注册表：每个智能体对应一个场景。第 15 课的多智能体编排会用到全部这些角色。"""

# 智能体名 → {scene: 所属场景（决定拼接哪个公共模板）, name: 中文名（给管理后台展示）}
AGENTS: dict[str, dict[str, str]] = {
    "study_tutor": {"scene": "study", "name": "学习导师"},
    "interview_host": {"scene": "interview", "name": "面试官"},
    "interview_evaluator": {"scene": "interview", "name": "面试评估官"},
    "quiz_generator": {"scene": "quiz", "name": "出题官"},
    "note_assistant": {"scene": "note", "name": "笔记助手"},
    "router": {"scene": "workflow", "name": "意图路由"},
}

# 会话模式 → 默认使用的智能体
MODE_AGENT: dict[str, str] = {
    "study": "study_tutor",
    "interview": "interview_host",
    "note": "note_assistant",
}
