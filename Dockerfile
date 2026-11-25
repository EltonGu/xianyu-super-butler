FROM python:3.11-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    DOCKER_ENV=true \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

FROM node:20-alpine AS frontend-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN VITE_OUT_DIR=dist npm run build

FROM base AS builder

# 切换到国内镜像，并在遇到偶发 502/连接失败时自动重试（apt 的 Retries 只覆盖单个包，
# 整个 install 会因任一包失败而中断，这里用循环 + --fix-missing 做整体重试）。
RUN set -eux; \
    sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    apt-get update -o Acquire::Retries=5 -o Acquire::http::Timeout=30; \
    for i in 1 2 3 4 5; do \
        apt-get install -y --no-install-recommends --fix-missing \
            -o Acquire::Retries=5 -o Acquire::http::Timeout=30 \
            curl ca-certificates && break || \
        { echo "apt install 失败，第 $i 次重试..."; apt-get update -o Acquire::Retries=5; sleep 3; }; \
    done; \
    rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip

ENV VIRTUAL_ENV=/opt/venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

# 使用国内 PyPI 镜像（阿里云为主，清华/中科大为备用），并启用重试，
# 避免 pypi.org 在部分网络下找不到 aarch64 轮子导致 lxml 等包解析失败。
ENV PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple \
    PIP_EXTRA_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple https://pypi.mirrors.ustc.edu.cn/simple" \
    PIP_RETRIES=5 \
    PIP_TIMEOUT=60 \
    PIP_TRUSTED_HOST="mirrors.aliyun.com pypi.tuna.tsinghua.edu.cn pypi.mirrors.ustc.edu.cn"

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=frontend-builder /frontend/dist ./static

FROM base AS runtime

LABEL maintainer="23Star" \
      version="3.0.0-beta" \
      description="Xianyu account, item, order, reply, and delivery management" \
      repository="https://github.com/23Star/xianyu-super-butler" \
      author="23Star"

RUN set -eux; \
    sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    apt-get update -o Acquire::Retries=5 -o Acquire::http::Timeout=30; \
    for i in 1 2 3 4 5; do \
        apt-get install -y --no-install-recommends --fix-missing \
            -o Acquire::Retries=5 -o Acquire::http::Timeout=30 \
            tzdata curl ca-certificates fonts-dejavu-core fonts-liberation \
            libgl1 libglib2.0-0 xvfb x11-utils nodejs npm && break || \
        { echo "apt install 失败，第 $i 次重试..."; apt-get update -o Acquire::Retries=5; sleep 3; }; \
    done; \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app

ENV VIRTUAL_ENV=/opt/venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

RUN playwright install-deps chromium && \
    playwright install chromium && \
    mkdir -p /app/logs /app/data /app/backups /app/static/uploads/images && \
    chmod 777 /app/logs /app/data /app/backups /app/static/uploads /app/static/uploads/images && \
    chmod +x /app/entrypoint.sh

EXPOSE 8061

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=5 \
    CMD curl -f http://localhost:8061/health || exit 1

CMD ["/app/entrypoint.sh"]
