# ============================================================
# 破相 PoXiang · 生产镜像（v5.0 云原生）
# 同一镜像同时承载 FastAPI 后端与 Streamlit 前端，
# 由 docker-compose / K8s 通过 command 区分角色，减少镜像体积与构建时间。
# ============================================================
FROM python:3.11-slim AS runtime

# ---- 运行期系统依赖（MediaPipe LiteRT 需要 EGL，OpenCV 需要 GLib）----
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libgl1 \
        libglib2.0-0 \
        libegl1 \
        libgles2 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

WORKDIR /app

# ---- 依赖层：单独 copy requirements，命中 Docker 层缓存 ----
COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && pip install -r requirements.txt

# ---- 应用层：代码变更只重建这一层 ----
COPY api/ ./api/
COPY modules/ ./modules/
COPY data/ ./data/
COPY app.py ./
COPY .streamlit/ ./.streamlit/

# MediaPipe 模型首次运行会下载到 models/（已 gitignore），预建目录并交给非 root 用户
RUN mkdir -p /app/models /app/evidence \
    && useradd --create-home --uid 10001 poxiang \
    && chown -R poxiang:poxiang /app

USER poxiang

EXPOSE 8000 8501

# 默认以 API 角色启动；前端由 compose / K8s 覆盖 command
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "api.server:app", "--host", "0.0.0.0", "--port", "8000"]
