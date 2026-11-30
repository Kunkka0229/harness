"""用户业务逻辑。"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import hash_password
from app.models import User
from app.schemas.user import UserCreate, UserUpdate

class UserService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
    
    async def get(self, user_id: int) -> User:
        user = await self.db.get(User, user_id)  # 按主键查询，有一级缓存
        if user is None:
            raise NotFoundError("用户不存在")
        return user
    
    async def get_by_username(self, username: str) -> User | None:
        # scalar = 取结果第一行的第一列，查不到返回 None；等价于 (await db.execute(stmt)).scalar()
        # 按非主键条件查询只能用 select，不能用 db.get；username 有唯一约束，最多一行，scalar 安全
        return await self.db.scalar(select(User).where(User.username == username))
    
    async def create(self, data: UserCreate) -> User:
        # 1. 先查一次：给出友好提示
        if await self.get_by_username(data.username):
            raise ConflictError("用户名已被占用", error="USERNAME_TAKEN")
        
        user = User(
            username=data.username,
            password_hash=await hash_password(data.password),
            nickname=data.nickname or data.username,
        )
        self.db.add(user)
        try:
            # 2. 提交事务：可能触发唯一约束冲突
            await self.db.commit()
        except IntegrityError:
            # 2. 数据库唯一约束兜底：并发注册同一个用户名时走到这里
            # 先回滚事务，否则后续的 db 操作会报错
            await self.db.rollback()
            raise ConflictError("用户名已被占用", error="USERNAME_TAKEN") from None
        
        await self.db.refresh(user)  # 读回数据库生成的 id、created_at
        return user
    
    async def update(self, user: User, data: UserUpdate) -> User:
        # exclude_unset：只更新前端真正传了的字段（PATCH 语义）
        # 没传 → 不在 dict 里，保持原值；显式传 null → 在 dict 里，值为 None，表示清空
        # 安全性靠 UserUpdate 当白名单：前端多传 is_active / password_hash 会被 Pydantic 直接丢弃
        for field, value in data.model_dump(exclude_unset=True).items():
            # setattr(obj, "nickname", v) 等价于 user.nickname = v，属性名用变量传，新增字段无需改这里
            # SQLAlchemy 会记录被改的属性，提交时只 UPDATE 这些列
            setattr(user, field, value)

        await self.db.commit()       # 写入数据库
        await self.db.refresh(user)  # 重新读取，拿到数据库更新后的 updated_at
        return user