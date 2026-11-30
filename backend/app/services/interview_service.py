"""模拟面试业务：创建/推进 LangGraph 线程，并把过程同步到业务表和聊天记录。"""

import uuid

from langgraph.types import Command
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.interview.graph import get_graph
from app.agent.prompt_render import profile_variables
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models import ChatMessage, Interview, User
from app.models.enums import Role
from app.rag import retriever
from app.services.profile_service import ProfileService
from app.services.session_service import SessionService

MAX_WEAK_TOPICS = 10  # 画像中最多保留的薄弱点数量，太多会让提示词变长、重点不突出

class InterviewService:
    """模拟面试业务服务，由路由层按请求创建，绑定当前数据库会话和登录用户。"""
    
    def __init__(self, db: AsyncSession, user: User) -> None:
        """保存本次请求的数据库会话和当前用户，后续所有查询都按这个用户过滤。"""

        self.db = db
        self.user = user
        
    async def start(self, session_id: int, num_questions: int) -> dict:
        """开始一场面试：建业务记录 → 运行图直到第一次 interrupt → 返回第一道题。"""
        
        # SessionService.get 内部会校验会话属于当前用户，防越权
        session = await SessionService(self.db, self.user).get(session_id)
        if session.mode != "interview":
            raise BadRequestError("只能在面试会话中开始模拟面试")
        
        profile_obj = await ProfileService(self.db, self.user).get()
        # 画像转成 “key: value” 多行文本，直接塞进出题官和评估官的提示词
        profile = "\n".join(f"{k}: {v}" for k, v in profile_variables(profile_obj).items())
        resume = await self._resume_snippets()

        interview = Interview(
            user_id=self.user.id, 
            session_id=session_id,
            thread_id=uuid.uuid4().hex, 
            num_questions=num_questions,
        )
        self.db.add(interview)
        # 先提交拿到 id，再跑图：跑图要调用大模型、耗时较长，不要让事务一直开着
        await self.db.commit()
        
        # ainvoke 会一直执行到第一个 interrupt（ask 节点）才返回；qa 初始化为空列表供 reducer 追加
        result = await get_graph().ainvoke(
            {
                "profile": profile, 
                "resume": resume, 
                "num_questions": num_questions, "qa": []
            },
            config=self._config(interview),
        )
        return await self._apply(interview, result)

    async def answer(self, interview_id: int, answer: str) -> dict:
        """提交一次回答：恢复图的执行，直到下一个问题或最终报告。"""
        
        
        
     # ==================== 内部方法 ====================
    @staticmethod
    def _config(interview: Interview) -> dict:
        """生成 LangGraph 的运行配置：thread_id 决定读写哪一份 checkpoint。"""

        return {"configurable": {"thread_id": interview.thread_id}}

    async def _apply(self, interview: Interview, result: dict) -> dict:
        """把图的运行结果同步到业务表：要么停在下一个问题（interrupt），要么生成了报告（结束）。"""
        
        # 图返回的是完整 State，qa 已经包含历史所有轮次，直接整体覆盖即可
        interview.qa = result.get("qa", [])
        # 还没回答过任何问题（刚开始）时，State 里没有有意义的评估结果
        last_eval = result.get("last_eval") if interview.qa else None
        # turn：本轮要返回给前端的数据（“这一回合”的结果），最后和 interview 一起拼成接口响应。
        # 先放两种情况都有的字段；还在进行中时，下面再补上 next_question / is_follow_up。
        # 例：进行中 {"last_evaluation": {...}, "next_question": "...", "is_follow_up": False}
        #     已结束 {"last_evaluation": {...}}（报告在 interview.report 里）
        turn: dict = {"last_evaluation": last_eval}

        # 海象运算符 :=：取值并判断是否非空，一步完成
        # 有 __interrupt__ = 图停在 ask / follow_up 节点等回答；没有 = 图已走到 END
        if interrupts := result.get("__interrupt__"):
            # 本图同一时刻只会有一个 interrupt，取第一个即可
            # .value 就是节点里 interrupt({...}) 传入的 dict：{question, index, is_follow_up}
            payload = interrupts[0].value
            # 存进业务表：前端刷新页面时，从 interview 上就能知道当前该答哪道题
            interview.current_question = payload["question"]
            # |= 是字典的“原地合并”（Python 3.9+）：把右边的键值并入 turn，同名键用右边的值覆盖。
            # 等价于 turn.update({...})，类似 JS 的 Object.assign(turn, {...})
            turn |= {
                "next_question": payload["question"],
                "is_follow_up": payload["is_follow_up"]
            }
            # 聊天窗口里显示的内容：先点评上一轮回答（第一题时没有），再出下一题
            reply = (f"**点评**：{last_eval['feedback']}\n\n" if last_eval else "") + f"**问题**：{payload['question']}"
        else:
            # 没有 interrupt 说明图已经走到 END：标记结束、保存报告，并把薄弱点反哺画像
            interview.status, interview.report, interview.current_question = "finished", result["report"], None
            # 报告里的薄弱点合并进用户画像，下次出题和学习对话都会参考
            await self._merge_weak_topics(result["report"].get("weak_topics", []))
            reply = f"面试结束！综合得分 **{result['report']['overall_score']}**\n\n{result['report']['summary']}"

        # 面试过程也写进聊天记录，前端的聊天窗口可以直接展示
        self.db.add(ChatMessage(
            session_id=interview.session_id, 
            user_id=self.user.id, 
            role=Role.ASSISTANT,
            content=reply, 
            meta={"interview_id": interview.id},
        ))
        await self.db.commit()
        # commit 后 ORM 对象的属性会过期，refresh 重新加载，避免序列化时触发异步懒加载报错
        await self.db.refresh(interview)
        # **turn：把 turn 的键值展开到新字典里（类似 JS 的 {...turn}），响应是扁平的一层
        return {"interview": interview, **turn}
    
    async def _merge_weak_topics(self, topics: list[str]) -> None:
        """面试发现的薄弱点合并进用户画像：后续的学习和面试都会针对它们（第 12 课的思考题）。"""
        
        if not topics:
            return
        # 函数内导入：只在这里用到，也能避免 schemas 与 services 之间的循环导入
        from app.schemas.profile import ProfileIn
        
        svc = ProfileService(self.db, self.user)
        profile = await svc.get()
        # from_attributes=True：从 ORM 对象的属性构造 Pydantic 模型；还没有画像时用空画像
        data = ProfileIn.model_validate(profile, from_attributes=True) if profile else ProfileIn()
        merged = list(dict.fromkeys([*topics, *data.weak_topics]))[:MAX_WEAK_TOPICS]  # 去重、保持顺序、新的在前
        data.weak_topics = [t[:32] for t in merged]  # 每项截断到 32 字符，防止模型输出过长的“知识点”
        # 保存用户画像
        await svc.upsert(data)
        logger.info("更新薄弱点 user={} topics={}", self.user.id, data.weak_topics)
        
    async def _resume_snippets(self) -> str:
        """从知识库中取出简历相关片段，给出题官参考；失败时降级为空。"""

        try:
            # begin_nested 开一个 SAVEPOINT：检索 SQL 出错只回滚到这里，不会把外层会话变成不可用状态
            async with self.db.begin_nested():
                if not await retriever.has_knowledge(self.db, self.user.id):
                    return ""
                # 用固定的关键词检索简历分类；min_score=0 表示不过滤，相关度不高的片段也给出题官参考
                hits = await retriever.search(
                    self.db, 
                    self.user.id, 
                    "项目经历 工作经历 专业技能", 
                    top_k=4, 
                    categories=["resume"], 
                    min_score=0
                )
            return "\n---\n".join(h.content for h in hits)
        except Exception:
            logger.exception("获取简历片段失败，降级为空")
            return ""
        