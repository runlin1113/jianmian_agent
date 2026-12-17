# 简面智能体 · 运行镜像
# 单进程同时提供前端与 API（apps/web 由 FastAPI 挂载），无需额外 Web 服务器。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 先装依赖，利用镜像层缓存：改代码不必重装依赖
COPY requirements-runtime.lock.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements-runtime.lock.txt

COPY jianmian ./jianmian
COPY apps/web ./apps/web
COPY knowledge/jobs ./knowledge/jobs
COPY run.py ./run.py

RUN useradd --system --create-home --uid 10001 jianmian \
    && mkdir -p /var/lib/jianmian \
    && chown -R jianmian:jianmian /var/lib/jianmian

# 容器内必须监听 0.0.0.0，默认的 127.0.0.1 在容器外不可达
# 数据文件（预算库、岗位库）放在持久卷 /var/lib/jianmian；不挂卷时也能启动，
# 但重启后预算会清零，生产环境请按 docs/上线运行手册.md 挂载卷。
ENV HOST=0.0.0.0 \
    PORT=8000 \
    JIANMIAN_ENV=prod \
    JIANMIAN_DEBUG=0 \
    WEB_CONCURRENCY=1 \
    JIANMIAN_ALLOW_LOCAL_MODEL=0 \
    JIANMIAN_MODEL_PROVIDER=deepseek \
    JIANMIAN_BUDGET_DB=/var/lib/jianmian/budget.sqlite3 \
    JIANMIAN_JOB_DB=/var/lib/jianmian/jobs.sqlite3

USER 10001:10001
VOLUME ["/var/lib/jianmian"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8000')+'/readyz',timeout=2).status==200 else 1)"]

CMD ["python", "run.py"]
