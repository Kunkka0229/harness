"""健康检查：给 K8s / 负载均衡 / 监控系统用。"""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import DbSession, RedisDep

router = APIRouter(prefix="/health", tags=["health"])

@router.get("/live", summary="存活检查")
async def live() -> dict[str, str]:
    """只要进程能响应就算活着，不检查任何依赖。"""
    return {"status": "ok"}

@router.get("/ready", summary="就绪检查")
async def ready(db: DbSession, redis: RedisDep):
    """检查数据库是否连通；不通返回 503，让负载均衡暂时摘掉这个实例。"""

    checks: dict[str, str] = {}
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = type(exc).__name__
        
    try:
        await redis.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = type(exc).__name__
            
    healthy = all(v == "ok" for v in checks.values())
    
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "ok" if healthy else "unavailable", "checks": checks},
    )
