# 简面智能体 · 运行镜像
# 单进程同时提供前端与 API（apps/web 由 FastAPI 挂载），无需额外 Web 服务器。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 先装依赖，利用镜像层缓存：改代码不必重装依赖
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 容器内必须监听 0.0.0.0，默认的 127.0.0.1 在容器外不可达
ENV HOST=0.0.0.0 \
    PORT=8000 \
    JIANMIAN_ENV=prod \
    JIANMIAN_DEBUG=0

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/config',timeout=2).status==200 else 1)"

CMD ["python", "run.py"]
