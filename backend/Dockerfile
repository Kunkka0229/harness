# syntax=docker/dockerfile:1

# ==================== 构建阶段：安装依赖 ====================
# slim 版基础镜像：只含运行 Python 的最小系统，比完整版小很多
FROM python:3.13-slim AS builder
# 直接从 uv 官方镜像拷贝可执行文件，比 pip install uv 更快；固定版本保证构建可复现
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /uvx /bin/

# UV_COMPILE_BYTECODE：安装时预编译 .pyc，容器启动更快
# UV_LINK_MODE=copy：缓存挂载在另一个文件系统上，无法硬链接，改为复制
# UV_PYTHON_DOWNLOADS=0：使用镜像自带的 Python，不让 uv 另外下载
ENV UV_COMPILE_BYTECODE=1 \
  UV_LINK_MODE=copy \
  UV_PYTHON_DOWNLOADS=0

WORKDIR /app
# 构建参数：docker compose 中 worker 传 INSTALL_OCR=true，API 镜像保持默认 false
ARG INSTALL_OCR=false

# 先只拷贝依赖声明安装依赖：代码改动不会让这一层失效，重新构建只需要几秒
RUN --mount=type=cache,target=/root/.cache/uv \
  --mount=type=bind,source=uv.lock,target=uv.lock \
  --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
  if [ "$INSTALL_OCR" = "true" ]; then \
  uv sync --locked --no-install-project --no-default-groups --group ocr; \
  else \
  uv sync --locked --no-install-project --no-default-groups; \
  fi

# 再拷贝项目代码（.dockerignore 排除了 .venv、.env 等），代码变动只会让这一层及之后的层失效
COPY . .

# ==================== 运行阶段：只保留运行需要的东西 ====================
FROM python:3.13-slim
# ARG 的作用域只在当前阶段，新的 FROM 之后要重新声明才能使用
ARG INSTALL_OCR=false

# PaddleOCR 依赖的系统库（只有 worker 镜像需要）
RUN if [ "$INSTALL_OCR" = "true" ]; then \
  apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
  && rm -rf /var/lib/apt/lists/*; \
  fi

# 创建普通用户 app（uid 1000），后面用它运行服务
RUN useradd --create-home --uid 1000 app
# 只从构建阶段拷贝 /app（包含 .venv 和代码），uv 和下载缓存都不会进入最终镜像
COPY --from=builder --chown=app:app /app /app

# 把 .venv/bin 放到 PATH 最前面：直接执行 uvicorn、celery、alembic 就是虚拟环境里的版本
# PYTHONUNBUFFERED=1：日志不缓冲、立即输出，docker logs 才能实时看到
ENV PATH="/app/.venv/bin:$PATH" \
  PYTHONUNBUFFERED=1 \
  APP_ENV=production

USER app
WORKDIR /app
# EXPOSE 只是声明文档，真正的端口映射在 docker-compose 的 ports 里
EXPOSE 8000

# 默认启动 API；migrate、worker、beat 在 compose 中用 command 覆盖
# --forwarded-allow-ips "*"：信任任意来源的转发头，前提是容器只能经由反向代理访问
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*"]
