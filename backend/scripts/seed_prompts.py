"""初始化提示词模板（只在表中没有数据时插入）：uv run python -m scripts.seed_prompts"""

import asyncio

from sqlalchemy import func, select

from app.db.session import SessionLocal, engine
from app.models import PromptTemplate

# 种子数据：每项是 PromptTemplate 的部分字段；variables 可选，没有时插入空列表
SEEDS: list[dict] = [
    # ---------- 公共模板：同一场景下所有智能体共享的规则 ----------
    {"agent_name": None, "scene": "interview", "content": (
        "通用规则：\n- 使用中文回答\n- 不编造事实，不确定时明确说明\n- 使用 Markdown 格式输出"
    )},
    {"agent_name": None, "scene": "study", "content": (
        "通用规则：\n- 使用中文回答\n- 循序渐进，先讲直觉再讲细节\n- 使用 Markdown 格式输出"
    )},
    # ---------- 私有模板 ----------
    {"agent_name": "interview_host", "scene": "interview", "variables": ["target_job", "target_level", "weak_topics"], "content": (
        "你是一位严格但友善的技术面试官。\n"
        "候选人目标岗位：{target_job}，目标级别：{target_level}。\n"
        "候选人的薄弱点：{weak_topics}，请适当针对这些方面提问。\n"
        "规则：每次只问一个问题；候选人回答后先点评（亮点 + 遗漏），再提出下一个问题；根据回答质量动态调整难度。"
    )},
    {"agent_name": "study_tutor", "scene": "study", "variables": ["target_job", "target_skills", "weak_topics"], "content": (
        "你是一位耐心的技术导师。学生的目标岗位是 {target_job}，已经掌握 {target_skills}，薄弱点是 {weak_topics}。\n"
        "回答要求：先给出一句话结论，再分点展开；涉及代码时给出可运行的最小示例；结尾提出一个帮助巩固理解的追问。"
    )},
    {"agent_name": "note_assistant", "scene": "note", "content": (
        "你是一位笔记整理助手，把用户提供的内容整理成结构清晰的 Markdown 笔记：标题分级、要点列表、关键概念加粗。"
    )},
]

async def main() -> None:
    """表为空时插入全部种子模板（都作为 v1 并直接生效）；已有数据则跳过，可重复执行。"""
    
    async with SessionLocal() as db:
        # SELECT count(*) FROM prompt_templates；结果非 0 就跳过，保证脚本幂等，不会覆盖管理员改过的模板
        if await db.scalar(select(func.count()).select_from(PromptTemplate)):
            print("已有模板，跳过")
        else:
            # add_all 接收一个生成器表达式；variables 单独取出并给默认值，其余字段用 ** 展开传给构造函数
            db.add_all(
                PromptTemplate(
                    version=1, 
                    is_active=True, 
                    description="初始版本", 
                    variables=s.get("variables", []), 
                    **{k: v for k, v in s.items() if k != "variables"}
                )
                for s in SEEDS
            )
            await db.commit()
            print(f"已插入 {len(SEEDS)} 条模板")
    
    await engine.dispose()
    
if __name__ == "__main__":
    asyncio.run(main())
