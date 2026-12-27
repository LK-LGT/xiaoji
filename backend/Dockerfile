FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 排班/考勤调度使用本地时间，必须带 tzdata，否则容器里 TZ 不生效。
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
# 镜像源可用构建参数覆盖（国内 ECS 直连 pypi.org 常挂起）：
#   docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple backend
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --upgrade pip -i "$PIP_INDEX_URL" \
    && pip install -r requirements.txt -i "$PIP_INDEX_URL"

COPY . .

# 数据卷：SQLite 库、导出产物、知识库文件都落在 /app/data
VOLUME ["/app/data"]

EXPOSE 8000

# 先迁移到 head，再启动；生产环境应把 DATABASE_URL / ALEMBIC_EXPECT_TARGET
# 指向 PostgreSQL。
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
