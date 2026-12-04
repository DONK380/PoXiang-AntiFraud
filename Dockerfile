# ============================================================
# 破相 PoXiang · 生产镜像（v5.0 云原生 · Vue 3 + FastAPI 单容器）
#
# 两阶段构建：
#   1) node:20-alpine 编译 Vue 前端 → /frontend/dist
#   2) python:3.11-slim 装后端依赖、预置 MediaPipe 模型，再把 dist 拷进来
#
# 一个镜像同时承载：Vue 静态站点 + FastAPI（同源，无跨域）
# 另可由 compose / K8s 覆盖 command 起 Streamlit（双轨并行）
# ============================================================

# ---------- Stage 1：前端构建 ----------
FROM node:20-alpine AS frontend

WORKDIR /frontend

# 先只拷依赖清单，命中缓存；package-lock.json 保证可复现安装
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build && test -f dist/index.html


# ---------- Stage 2：运行镜像 ----------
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
    PYTHONPATH=/app \
    PORT=7860

WORKDIR /app

# ---- 依赖层：单独 copy requirements，命中 Docker 层缓存 ----
COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && pip install -r requirements.txt

# ---- 应用层：代码变更只重建这一层 ----
COPY api/ ./api/
COPY modules/ ./modules/
COPY data/ ./data/
# 演示样本（370KB，<5MB）：前端「一键加载演示样本」直接读 /app/assets/demo
COPY assets/ ./assets/
COPY app.py ./
COPY .streamlit/ ./.streamlit/
COPY scripts/prefetch_models.py ./scripts/prefetch_models.py

# ---- 模型预置：11MB 视觉模型打进镜像，首次鉴伪从 85s 降到约 4s ----
# 放在 USER 切换之前执行，下载完成后统一 chown 给 uid 10001
RUN mkdir -p /app/models /app/evidence \
    && python scripts/prefetch_models.py \
    && useradd --create-home --uid 10001 poxiang \
    && chown -R poxiang:poxiang /app

# ---- 前端产物：来自 Stage 1，由 FastAPI 同源托管 ----
COPY --from=frontend /frontend/dist ./frontend/dist

USER poxiang

# 7860 = 单容器全栈（Vue + API），8501 = Streamlit 角色
EXPOSE 7860 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import os,urllib.request,sys; port=os.getenv('PORT','7860'); sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/health' % port, timeout=4).status == 200 else 1)"

# 默认全栈角色；Streamlit 由 compose / K8s 覆盖 command
CMD ["sh", "-c", "uvicorn api.server:app --host 0.0.0.0 --port ${PORT:-7860}"]
