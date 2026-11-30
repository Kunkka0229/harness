"""把指定用户设为管理员：uv run python -m scripts.set_admin <username>"""

import asyncio
import sys

from sqlalchemy import update

from app.db.session import SessionLocal, engine
from app.models import User

async def main(username: str) -> None:
    """把用户名为 username 的用户设为管理员。"""
    
    # 脚本不在 FastAPI 请求里，没有依赖注入，需要自己创建会话
    async with SessionLocal() as db:
        result = await db.execute(update(User).where(User.username == username).values(is_superuser=True))
        await db.commit()
        # rowcount：UPDATE 影响的行数，0 说明没有这个用户
        print("已设为管理员" if result.rowcount else f"用户 {username} 不存在")
    
    # 脚本退出前关闭连接池，否则 asyncio.run 结束时可能报 “Event loop is closed” 警告
    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))  # sys.argv[1]：命令行第一个参数，即用户名