"""破相 PoXiang · FastAPI 微服务接口层（v5.1）。

把核心能力以标准 RESTful API 暴露，供容器 / K8s / 第三方系统调用：

- ``GET  /health``                  健康检查（K8s liveness / readiness 探针）
- ``POST /api/v1/detect/video``     视频鉴伪（rPPG + MediaPipe 流水线）
- ``POST /api/v1/honeypot/chat``    蜜罐对话（LangGraph + ChromaDB）
- ``POST /api/v1/kb/evolve``        RAG 自进化沉淀
- ``GET  /docs``                    Swagger / OpenAPI 文档（FastAPI 自带）

设计约束：
1. **不导入 streamlit / app.py**，避免 Web 前端依赖拖进 API 容器；
2. 所有 CPU 密集调用（OpenCV / MediaPipe / LangGraph）走线程池，不阻塞事件循环；
3. 业务失败返回中文 detail，不把 traceback 抛给调用方。

本地启动：
    uvicorn api.server:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError

from api.database import IS_SQLITE, SessionLocal, init_db, ping as db_ping
from api.models import AntifraudKB, HoneypotLog, ImageDetection, JudicialEvidence, VideoDetection
from api.report_id import new_report_id, stable_report_id
from modules.agent import honeypot_graph, rag_store
from modules.agent.classify import infer_category
# SSRF 校验复用 MCP 侧同一份实现：mcp_server 只依赖 api.report_id，不会与本模块形成循环 import
from modules.mcp.mcp_server import _is_public_http_url
from modules.vision import mediapipe_check as physical_module
from modules.vision import image_forensics as image_module
from modules.vision import rppg as rppg_module

ENGINE_VERSION = "5.1.0"
ENGINE_LABEL = "PoXiang v{} · rPPG + MediaPipe + LangGraph + FastMCP".format(ENGINE_VERSION)
STARTED_AT = time.time()

# 报告编号 / 检测时间统一按北京时间，和 PDF 页眉、report_id 的切日口径一致
TZ8 = timezone(timedelta(hours=8))


def _now_text() -> str:
    """检测时间文案（UTC+8），供前端合规留痕与 PDF 页眉共用。"""
    return datetime.now(TZ8).strftime("%Y-%m-%d %H:%M:%S")

# Vue 构建产物（多阶段镜像中由 node 阶段产出）；不存在时退化为纯 API 服务
PROJECT_ROOT = Path(__file__).resolve().parents[1]
# 保证 scripts 包可被导入（容器内 PYTHONPATH=/app，本地 uvicorn 也能工作）
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

logger = logging.getLogger("poxiang.api")

# 上传落盘统一放项目内 data/tmp/，绝不写系统临时目录（避免写 C 盘）
_TMP_DIR = PROJECT_ROOT / "data" / "tmp"
_TMP_DIR.mkdir(parents=True, exist_ok=True)

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
# 知识库 JSON 语料（/kb/entries 的条目清单与计数都以它为准）
KB_JSON_PATH = PROJECT_ROOT / "data" / "antifraud_kb.json"
# 演示样本优先取 data/samples（2 正常 + 6 异常的内置对照库），再退化到 assets/demo / test_samples
_SAMPLE_CANDIDATES = (
    PROJECT_ROOT / "data" / "samples",
    PROJECT_ROOT / "assets" / "demo",
    PROJECT_ROOT / "test_samples",
)
SAMPLES_DIR = next((d for d in _SAMPLE_CANDIDATES if d.is_dir()), PROJECT_ROOT / "test_samples")
SAMPLE_MANIFEST = SAMPLES_DIR / "manifest.json"

ALLOWED_SUFFIXES = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
IMAGES_DIR = SAMPLES_DIR / "images"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_UPLOAD_BYTES = 500 * 1024 * 1024  # 与 Streamlit 侧 maxUploadSize 保持一致

# 最近一次数据清洗的统计（启动时自动执行，也可由 /api/v1/kb/clean 触发）
CLEANING_STATE: Dict[str, Any] = {"report": None, "ran_at": None, "error": None}

# 最近一次定时联网采集的结果（由 lifespan 里的后台任务填充，供 /kb/harvest-status 读取）
_LAST_HARVEST: Dict[str, Any] = {"at": None, "inserted": 0, "chain": []}


def _seed_runner():
    """惰性导入清洗脚本；镜像缺文件时返回可读错误，而不是把堆栈抛给调用方。"""
    try:
        from scripts.clean_and_seed_db import run as seed_run

        return seed_run
    except Exception as exc:
        logger.exception("导入 scripts.clean_and_seed_db 失败: %s", exc)
        raise HTTPException(
            status_code=500, detail="清洗脚本不可用（scripts/ 未打进镜像）：{}".format(exc)
        ) from exc


def _harvest_interval_hours() -> float:
    """自动采集周期（小时），来自 AUTO_HARVEST_INTERVAL_HOURS，非法值回落 6 小时。

    默认值必须与 ``.github/workflows/kb_auto_harvest.yml`` 的 cron（0 */6 * * *）一致。
    """
    try:
        return float(os.getenv("AUTO_HARVEST_INTERVAL_HOURS", "6"))
    except ValueError:
        return 6.0


def _auto_harvest_enabled() -> bool:
    """是否启用后台定时采集：pytest 环境一律禁用，周期 <=0 视为关闭。"""
    if os.getenv("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return False
    try:
        return float(os.getenv("AUTO_HARVEST_INTERVAL_HOURS", "6")) > 0
    except ValueError:
        return True  # 环境变量写错时按默认开启，行为与 _harvest_interval_hours 一致


def _run_harvest_once() -> Dict[str, Any]:
    """跑一次真实采集并把结果写进模块级状态；异常由调用方吞掉。"""
    from scripts.web_harvest_kb import harvest

    result = harvest(write_json=True, write_db=True, refresh_rag=True)
    _LAST_HARVEST.update(
        {
            "at": datetime.now(timezone.utc).isoformat(),
            "inserted": int(result.get("inserted", 0)),
            "fetched": int(result.get("fetched", 0)),
            "queries": list(result.get("queries", []) or []),
            "chain": list(result.get("chain", []) or []),
            # Bing 不可用时 keywords_effective=False，前端据此说明「本轮轮询未生效」
            "keywords_effective": bool(result.get("keywords_effective", False)),
            "sources": result.get("sources") or {},
            "error": None,
        }
    )
    return result


async def _auto_harvest_loop() -> None:
    """每 N 小时抓一次真实案例。

    - 不立即执行（等一个周期），避免冷启动多花 5–7 秒；
    - 阻塞的抓取放 ``asyncio.to_thread``，不占事件循环；
    - 任何异常只记日志，绝不拖垮服务。
    """
    hours = _harvest_interval_hours()
    if hours <= 0:
        return
    while True:
        await asyncio.sleep(hours * 3600)
        try:
            result = await asyncio.to_thread(_run_harvest_once)
            logger.info(
                "定时采集完成：inserted=%s fetched=%s queries=%s",
                result.get("inserted"),
                result.get("fetched"),
                result.get("queries"),
            )
        except Exception as exc:  # 静默失败，绝不拖垮服务
            logger.warning("定时采集失败（已忽略）：%s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时建表并把反诈语料清洗入库；失败不阻断服务（降级为纯内存检索）。"""
    try:
        init_db()
        seed_run = _seed_runner()

        stats = await run_in_threadpool(seed_run)
        CLEANING_STATE.update({"report": stats, "ran_at": time.time(), "error": None})
    except Exception as exc:  # 数据库不可用不能导致容器起不来
        logger.exception("启动期数据清洗失败: %s", exc)
        CLEANING_STATE.update(
            {"error": "{}: {}".format(type(exc).__name__, exc), "ran_at": time.time()}
        )

    harvest_task = None
    if _auto_harvest_enabled():
        harvest_task = asyncio.create_task(_auto_harvest_loop())
        logger.info("已启用定时联网采集：每 %s 小时一次", _harvest_interval_hours())
    yield
    if harvest_task is not None:
        harvest_task.cancel()

app = FastAPI(
    title="破相 PoXiang · 反诈鉴伪微服务",
    description=(
        "AIGC 反诈鉴伪与智能体反制的标准 API。\n\n"
        "- **生物活体**：rPPG 绿通道 + FFT 频谱，输出心率 / 信噪比 / 信号质量\n"
        "- **物理破防**：MediaPipe FaceMesh 检测侧脸、遮挡与关键点跳变\n"
        "- **蜜罐反制**：LangGraph 状态机 + ChromaDB 内置反诈话术库\n"
        "- **自进化**：新套路实时沉淀进内存知识库\n\n"
        "交互式文档见 `/docs`，OpenAPI 描述见 `/openapi.json`。"
    ),
    version=ENGINE_VERSION,
    contact={"name": "DONK380", "url": "https://github.com/DONK380/PoXiang-AntiFraud"},
    license_info={"name": "MIT"},
    # 显式关闭 FastAPI 0.165+ 的原生 OpenTelemetry：
    # 本项目不接 OTEL 采集端，且 chromadb 会注册全局 provider 触发其注入逻辑，
    # 在 opentelemetry>=1.46 上会因 `_logs.get_logger` 签名变更直接抛 TypeError。
    telemetry={"tracing": False, "metrics": False, "logs": False},
    lifespan=lifespan,
)

# 公开演示场景放开跨域；生产环境请收敛为具体域名
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("POXIANG_CORS_ORIGINS", "*").split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Process-Time"],
)


# ---------------------------------------------------------------------------
# 安全基线：管理员令牌 / 安全响应头 / 进程内限流
# ---------------------------------------------------------------------------

_ADMIN_TOKEN_ENV = "POXIANG_ADMIN_TOKEN"


def _require_admin(request: Request) -> None:
    """高危写操作的可选令牌保护。

    未设置 ``POXIANG_ADMIN_TOKEN`` 时放行（本地演示 / 默认测试模式）；
    设置后必须带 ``X-Admin-Token`` 且用 ``compare_digest`` 比对，防时序侧信道。

    令牌为空即放行是刻意保留的兼容行为：不破坏本地演示与现有单测；
    生产部署**必须**设置该环境变量，否则 /kb/* 写接口对公网开放。
    """
    expected = (os.getenv(_ADMIN_TOKEN_ENV) or "").strip()
    if not expected:
        return
    provided = (request.headers.get("X-Admin-Token") or "").strip()
    # 必须比 bytes：compare_digest 对 str 只支持 ASCII，头里带中文会抛 TypeError（→ 500 而非 401）
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="需要管理员令牌（X-Admin-Token）")


def _warn_if_admin_open() -> None:
    """生产环境未设令牌 = 高危写接口对公网开放，必须在启动日志里喊出来。

    ``_require_admin`` 是 fail-open 的（为了不破坏本地演示），代价是「忘了配」
    在运行时毫无痕迹。k8s 的 Secret 又是 ``optional: true``，少一个 key 就没保护，
    所以这条启动告警是 fail-open 设计唯一的兜底。
    """
    if (os.getenv("POXIANG_ENV") or "").strip().lower() != "production":
        return
    if (os.getenv(_ADMIN_TOKEN_ENV) or "").strip():
        return
    logger.warning(
        "POXIANG_ENV=production 但未设置 %s：/api/v1/kb/* 与 /api/v1/evidence/add 将对任何调用方开放",
        _ADMIN_TOKEN_ENV,
    )


_warn_if_admin_open()


def _apply_security_headers(response):
    """统一注入基础安全响应头（正常响应与限流拒绝两条路径共用）。"""
    response.headers["X-Content-Type-Options"] = "nosniff"
    # 用 CSP frame-ancestors 而不是 X-Frame-Options: DENY。
    # 魔搭 Studio 是以 iframe 嵌入本应用的，DENY 会让整个页面变成"被阻止"的图标
    # （浏览器对被 frame 拒绝的默认表现），线上表现为空间打不开但容器其实活着。
    # frame-ancestors 能指定允许的父级域名，防护等价而不会一刀切封掉嵌入。
    response.headers["Content-Security-Policy"] = (
        "frame-ancestors 'self' https://modelscope.cn https://*.modelscope.cn https://*.ms.show"
    )
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


_RATE_LOCK = threading.Lock()
# 键为 "path:client_ip"，值为该键最近 60 秒内的命中时间戳（单调时钟）
_RATE_HITS: Dict[str, deque] = {}
# 严配额：每条上传/采集接口各 15 次/分钟（按端点计，不按 handler 归一）。
# /liveness/analyze 是 /detect/video 的兼容别名，两条路由各自计数，
# 因此同一 handler 的有效上限是 30/min —— 这是「每接口 15/min」的语义，
# 不是账实不符。收紧要按 handler 归一化建键，属策略变更，别当 bug 顺手改。
# 另：新增别名路由时必须同步加进这个元组，否则它会退化成 60/min 的宽配额。
_RATE_UPLOAD_PATHS = (
    "/api/v1/detect/video",
    "/api/v1/liveness/analyze",
    "/api/v1/detect/image",
    "/api/v1/kb/web-harvest",
)
_RATE_UPLOAD_RPM = 15
# _RATE_HITS 的键数天花板。触顶后新键并入 overflow 桶，内存有界且不重置已有配额。
_RATE_MAX_KEYS = 5_000
_RATE_OVERFLOW_KEY = "/api/__overflow__"

# 证据链写入锁：保护「读尾节点 → 算哈希 → 写新节点」这段临界区。
# **前提是 uvicorn --workers=1**：threading.Lock 只在单个解释器进程内有效，多 worker
# 或多副本下每个进程各有一把，等于没有保护。跨进程/跨副本由 _EVIDENCE_ADVISORY_KEY
# 对应的 PG advisory lock 兜底（SQLite 无对应能力，故 k8s 强制 --workers=1）。
_EVIDENCE_LOCK = threading.Lock()
# pg_advisory_xact_lock 的键，事务结束自动释放。取一个项目内唯一、不与业务语义耦合的常量。
# 注意：单参数形式的 advisory lock 键空间是**整个数据库实例共享**的，
# 同一实例上若别的服务也用了 5510329 会互相阻塞；本项目独占实例时可忽略这点。
_EVIDENCE_ADVISORY_KEY = 5510329


def _is_trusted_peer(host: str) -> bool:
    """前置反代（同机 / 同集群内网）才会带可信的 X-Forwarded-For。

    公网直连方自己塞 XFF 时 peer 是公网 IP，此处返回 False，
    否则一个 ``curl -H "X-Forwarded-For: $RANDOM"`` 就能把限流彻底绕过。
    """
    try:
        addr = ipaddress.ip_address((host or "").split("%")[0])
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


def _rate_limit_rpm() -> int:
    """默认 60 次/分；``<=0`` 或测试环境关闭。

    多副本生产部署时应由 Nginx/Ingress 或 Redis 承担分布式限流，
    这里的进程内滑动窗口只防单实例被刷（键为 path+IP，多副本之间不共享计数）。
    """
    if os.getenv("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return 0
    try:
        return int(os.getenv("POXIANG_RATE_LIMIT_RPM", "60"))
    except ValueError:
        return 60


def _rate_limited(request: Request) -> bool:
    """滑动窗口限流：同一 path + 客户端 IP 在 60 秒内超过配额即拒绝。

    上传类路径（视频 / 图片 / 联网采集）单独走更严的 ``_RATE_UPLOAD_RPM``，
    因为它们最耗 CPU 与带宽。

    真实防刷应在 Ingress / Nginx 层做，这里是**进程内兜底**：单进程、无共享状态，
    多副本之间各自计数。
    """
    rpm = _rate_limit_rpm()
    if rpm <= 0:
        return False
    path = request.url.path
    if not path.startswith("/api/"):
        # 只对 API 限流：静态资源与 SPA 兜底不限流，也**不建键**。
        # 否则 SPA catch-all 让任意伪路径都返回 200，等于给攻击者一个无界的键空间。
        return False
    limit = _RATE_UPLOAD_RPM if path in _RATE_UPLOAD_PATHS else rpm

    # 反代/NAT 后 client.host 是同一个 ingress IP，直接用会把 60/min 变成全站总配额。
    # 但只有可信 peer 才采信 XFF，防止头部伪造绕过：公网直连方自己塞 XFF 时
    # peer 是公网 IP，_is_trusted_peer 返回 False，XFF 被忽略。
    peer = request.client.host if request.client else "unknown"
    # 取最后一跳：它由最近的反代追加，客户端无法控制。
    # 取第一跳会被 `$proxy_add_x_forwarded_for`（追加式）的常见配置打穿 ——
    # 客户端先塞一个伪造值就顶在最前面（`1.2.3.4, 203.0.113.9` 里前者是假的）。
    # 多层 CDN 场景需在 Ingress 层清洗，那超出进程内限流的职责。
    forwarded = (request.headers.get("x-forwarded-for") or "").rsplit(",", 1)[-1].strip()
    client = forwarded if (forwarded and _is_trusted_peer(peer)) else peer

    key = "{}:{}".format(path, client)
    now = time.monotonic()
    with _RATE_LOCK:
        bucket = _RATE_HITS.get(key)
        if bucket is None:
            if len(_RATE_HITS) >= _RATE_MAX_KEYS:
                # 键空间触顶：后续新键共用一个桶，既保内存有界，
                # 也避免「灌伪路径清空字典 → 目标端点恢复满配额」的重置手法。
                bucket = _RATE_HITS.setdefault(_RATE_OVERFLOW_KEY, deque())
            else:
                bucket = _RATE_HITS[key] = deque()
        while bucket and now - bucket[0] > 60.0:
            bucket.popleft()
        if len(bucket) >= limit:
            return True
        bucket.append(now)
    return False


@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    """给每个响应注入处理耗时，前端观测台与压测脚本可直接读取。"""
    if _rate_limited(request):
        rejection = JSONResponse(
            status_code=429,
            content={"detail": "请求过于频繁，请稍后再试"},
            headers={"Retry-After": "60"},
        )
        # 本中间件注册在 CORSMiddleware 之后 → 位于更外层，短路返回的 429 不会经过 CORS，
        # 跨域部署下前端只能看到一条 CORS 错误而读不到 detail。这里手动补上。
        origin = request.headers.get("origin")
        if origin:
            rejection.headers["Access-Control-Allow-Origin"] = origin
            rejection.headers["Vary"] = "Origin"
        return _apply_security_headers(rejection)
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Process-Time"] = "{:.4f}".format(time.perf_counter() - started)
    return _apply_security_headers(response)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """兜底异常：不把堆栈抛给调用方，返回统一结构。"""
    # 对外只给异常类型；完整堆栈必须落日志，否则线上无从定位
    logger.exception("未捕获异常 %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": "服务内部错误：{}".format(type(exc).__name__),
            "path": request.url.path,
        },
    )


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


class KbStats(BaseModel):
    backend: str = Field(description="检索后端：chromadb / fallback")
    documents: int = Field(description="知识库条目数")
    categories: int = Field(description="分类数")
    source: str = Field(default="", description="语料来源，如 json:antifraud_kb.json")


class HealthResponse(BaseModel):
    status: str = Field(description="ok / degraded")
    engine: str
    version: str
    uptime_seconds: float
    kb: KbStats
    modules: Dict[str, bool] = Field(description="rppg / mediapipe / langgraph / mcp 可用性")
    resources: Dict[str, Any] = Field(
        default_factory=dict, description="容器实时资源：cpu_percent / memory_mb / threads"
    )
    database: Dict[str, Any] = Field(default_factory=dict, description="数据库连接状态与驱动")


class LivenessReport(BaseModel):
    bpm: float
    snr_db: float
    duration: float
    frames: int
    face_ratio: float
    quality: float
    roi: str
    truncated: bool = False
    static_scene: bool = Field(default=False, description="画面几乎无变化（静态图 / 冻结帧）")
    data_sufficiency: Dict[str, Any] = Field(
        default_factory=dict, description='数据充分性 {"level": "ok|insufficient", "reasons": [...]}'
    )


class PhysicalEventModel(BaseModel):
    t: float
    kind: str
    detail: str
    severity: str = "中"


class PhysicalReport(BaseModel):
    risk_score: float
    verdict: str
    events: List[PhysicalEventModel] = Field(default_factory=list)
    frames: int = 0
    face_ratio: float = 0.0
    error: Optional[str] = Field(default=None, description="物理检测失败时的原因")


class SignalSpectrum(BaseModel):
    freqs: List[float] = Field(default_factory=list, description="频率轴（Hz）")
    mags: List[float] = Field(default_factory=list, description="归一化幅值")
    peak_hz: float = Field(default=0.0, description="峰值频率")


class SignalPayload(BaseModel):
    """rPPG 波形与频谱：供前端绘制真实曲线，而不是示意动画。"""

    times: List[float] = Field(default_factory=list)
    wave: List[float] = Field(default_factory=list)
    reference: List[float] = Field(default_factory=list)
    spectrum: SignalSpectrum = Field(default_factory=SignalSpectrum)


class PipelineStep(BaseModel):
    id: int
    name: str
    ms: int
    detail: str
    status: str = "done"


class DetectResponse(BaseModel):
    request_id: str
    engine: str
    elapsed_ms: int
    risk_score: float
    verdict: str
    detected_at: str = Field(default="", description="检测时间（UTC+8），供合规留痕展示")
    liveness: LivenessReport
    physical: Optional[PhysicalReport] = None
    signal: Optional[SignalPayload] = Field(default=None, description="波形 / 频谱（缺失时为 null）")
    pipeline_steps: List[PipelineStep] = Field(default_factory=list, description="五步解析流水线真实耗时")
    warnings: List[str] = Field(default_factory=list)


class ChatTurn(BaseModel):
    role: str = Field(default="scam", description="scam（骗子）/ ai（替身）")
    content: str = ""


class ChatRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, max_length=48, description="会话标识，用于落库分组")
    utterance: str = Field(min_length=1, max_length=2000, description="骗子本轮话术")
    history: List[ChatTurn] = Field(default_factory=list, description="历史轮次，用于延续上下文")
    turn_index: int = Field(default=0, ge=0, description="轮次序号，用于切换人设与拖延话术")
    api_key: Optional[str] = Field(default=None, description="可选大模型 Key；不填走 RAG 模板兜底")
    base_url: Optional[str] = None
    model: Optional[str] = None


class ChatResponse(BaseModel):
    intent: str
    confidence: float
    reply: str
    persona: str
    llm_used: bool
    report_id: str = Field(default="", description="会话级报告编号（后端生成，首轮固定后续复用）")
    detected_at: str = Field(default="", description="首轮检测时间（UTC+8）")
    entities: Dict[str, List[str]] = Field(default_factory=dict)
    mcp_calls: List[Dict[str, Any]] = Field(default_factory=list)
    trace: List[Dict[str, Any]] = Field(default_factory=list)


class KbEvolveRequest(BaseModel):
    scene: str = Field(min_length=1, max_length=200, description="场景名称")
    scam_script: str = Field(min_length=1, max_length=2000, description="诈骗话术原文")
    counter_strategy: str = Field(min_length=1, max_length=2000, description="反制策略")
    category: str = Field(default="未分类", max_length=100)
    risk_level: str = Field(default="medium", pattern="^(high|medium|low)$")
    keywords: List[str] = Field(default_factory=list)


class KbEvolveResponse(BaseModel):
    entry: Dict[str, Any]
    kb: KbStats
    message: str

class KbSearchResponse(BaseModel):
    query: str
    results: List[Dict[str, Any]] = Field(default_factory=list)
    miss: bool = False
    reason: str = ""
    threshold: float = 0.0
    kb: KbStats

class KbRecentResponse(BaseModel):
    items: List[Dict[str, Any]] = Field(default_factory=list)
    kb: KbStats


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _kb_stats() -> KbStats:
    try:
        stats = rag_store.get_store().stats()
        return KbStats(
            backend=str(stats.get("backend", "unknown")),
            documents=int(stats.get("documents", 0)),
            categories=int(stats.get("categories", 0)),
            source=str(stats.get("source", "")),
        )
    except Exception as exc:  # 知识库异常不能拖垮健康检查
        return KbStats(backend="unavailable: {}".format(type(exc).__name__), documents=0, categories=0)


_CPU_CURSOR = {"times": None, "at": None}


def _process_snapshot() -> Dict[str, Any]:
    """采集当前进程（即容器内主进程）的实时资源占用。

    CPU 采用「距上次采样」的增量口径：psutil 首次调用必为 0，
    而探针通常每 10–30 秒调一次，增量正好反映这段时间的真实负载。
    """
    try:
        proc = psutil.Process()
        now = time.time()
        times = proc.cpu_times()
        mem_mb = proc.memory_info().rss / (1024 * 1024)
        mem_pct = proc.memory_percent()
        threads = proc.num_threads()

        cpu = 0.0
        prev_times, prev_at = _CPU_CURSOR["times"], _CPU_CURSOR["at"]
        if prev_times is not None and prev_at is not None:
            elapsed = max(now - prev_at, 1e-3)
            used = (times.user - prev_times.user) + (times.system - prev_times.system)
            cpu = min(100.0, max(0.0, used / elapsed * 100.0))
        _CPU_CURSOR["times"], _CPU_CURSOR["at"] = times, now

        return {
            "cpu_percent": round(float(cpu), 1),
            "memory_mb": round(float(mem_mb), 1),
            "memory_percent": round(float(mem_pct), 2),
            "threads": int(threads),
            "sampled_at": round(now, 3),
        }
    except Exception as exc:  # 资源采集失败不能拖垮探针
        return {"error": type(exc).__name__}


def _signal_payload(result) -> Optional[SignalPayload]:
    """把 rPPG 结果里的波形 / 参考波 / 频谱压缩成前端可绘制的小数组。"""
    try:
        import numpy as np

        wave = np.asarray(getattr(result, "waveform", []), dtype=float).ravel()
        ref = np.asarray(getattr(result, "reference", []), dtype=float).ravel()
        times = np.asarray(getattr(result, "times", []), dtype=float).ravel()
        if wave.size < 8:
            return None

        fs = float(getattr(result, "fps", 15.0) or 15.0)

        def downsample(arr: np.ndarray, count: int = 160) -> List[float]:
            if arr.size <= count:
                return [round(float(v), 4) for v in arr]
            idx = np.linspace(0, arr.size - 1, count).astype(int)
            return [round(float(arr[i]), 4) for i in idx]

        n = int(min(wave.size, 512))
        seg = wave[-n:] * np.hanning(n)
        mags = np.abs(np.fft.rfft(seg))
        freqs = np.fft.rfftfreq(n, d=1.0 / fs)
        mask = (freqs >= 0.5) & (freqs <= 3.5)
        band_f, band_m = freqs[mask], mags[mask]

        if band_m.size:
            peak_hz = float(band_f[int(np.argmax(band_m))])
            band_m = band_m / (float(band_m.max()) or 1.0)
            step = max(1, band_m.size // 48)
            band_f, band_m = band_f[::step], band_m[::step]
        else:
            peak_hz = float(result.bpm) / 60.0

        return SignalPayload(
            times=downsample(times),
            wave=downsample(wave),
            reference=downsample(ref),
            spectrum=SignalSpectrum(
                freqs=[round(float(x), 3) for x in band_f],
                mags=[round(float(x), 3) for x in band_m],
                peak_hz=round(peak_hz, 3),
            ),
        )
    except Exception:  # 波形是可选的展示层数据，失败不影响检测结论
        return None


def _persist_detection(filename: str, payload: DetectResponse) -> None:
    """鉴伪结果落库；失败只记日志，不影响接口返回。"""
    try:
        with SessionLocal() as db:
            db.add(
                VideoDetection(
                    request_id=payload.request_id,
                    filename=(filename or "")[:255],
                    risk_score=float(payload.risk_score),
                    verdict=payload.verdict,
                    bpm=float(payload.liveness.bpm),
                    snr_db=float(payload.liveness.snr_db),
                    quality=float(payload.liveness.quality),
                    frames=int(payload.liveness.frames),
                    elapsed_ms=int(payload.elapsed_ms),
                    physical_risk=float(payload.physical.risk_score) if payload.physical else None,
                    sufficiency=str(payload.liveness.data_sufficiency.get("level", "ok")),
                    payload=payload.model_dump(),
                )
            )
            db.commit()
    except Exception:  # 落库失败不阻断主流程，但必须留痕
        logger.exception("视频检测落库失败（filename=%s）", filename)


def _persist_image(filename: str, result: Dict[str, Any]) -> None:
    """图片鉴伪结果落库；失败只记日志。原实现完全不落库，导致 PDF 端点无据可取。

    只存结论类字段：ELA 热力图 / 原图预览是 Base64 大对象（单张可达数 MB），
    留在响应里给前端看就够了，不写库（PDF 只用到结论与尺寸）。
    """
    try:
        data_sufficiency = result.get("data_sufficiency") or {}
        ela = result.get("ela") or {}
        image = result.get("image") or {}
        content = result.get("content") or {}
        slim = {
            "request_id": result.get("request_id", ""),
            "filename": result.get("filename", filename),
            "kind": "image",
            "detected_at": result.get("detected_at", ""),
            "elapsed_ms": result.get("elapsed_ms", 0),
            "risk_score": result.get("risk_score", 0.0),
            "verdict": result.get("verdict", ""),
            "labels": result.get("labels", []),
            "points": result.get("points", []),
            "warnings": result.get("warnings", []),
            "data_sufficiency": data_sufficiency,
            "ela": {"block_ratio": ela.get("block_ratio", 0), "max_block": ela.get("max_block", 0)},
            "exif": {
                "present": bool((result.get("exif") or {}).get("present")),
                "camera": (result.get("exif") or {}).get("camera", ""),
                "traces": (result.get("exif") or {}).get("traces", []),
            },
            "content": {"source": content.get("source", ""), "summary": content.get("summary", "")},
            "image": {
                "width": image.get("width", 0),
                "height": image.get("height", 0),
                "size_kb": image.get("size_kb", 0),
            },
        }
        with SessionLocal() as db:
            db.add(
                ImageDetection(
                    request_id=str(result.get("request_id", ""))[:32],
                    filename=(filename or "")[:255],
                    risk_score=float(result.get("risk_score", 0.0) or 0.0),
                    verdict=str(result.get("verdict", ""))[:160],
                    elapsed_ms=int(result.get("elapsed_ms", 0) or 0),
                    sufficiency=str(data_sufficiency.get("level", "ok")),
                    payload=slim,
                )
            )
            db.commit()
    except Exception:  # 落库失败不阻断主流程，但必须留痕
        logger.exception("图片检测落库失败（filename=%s）", filename)


def _session_report(session_id: Optional[str]) -> tuple:
    """一会话一编号：首轮生成，后续轮次按 session_id 从库里取回复用。

    返回 ``(report_id, detected_at)``；库里还没有该会话（首轮）或 DB 不可用时
    退回新编号 + 当前时间，绝不向前端要编号。
    """
    sid = (session_id or "").strip()[:48]
    if sid:
        try:
            with SessionLocal() as db:
                row = (
                    db.query(HoneypotLog)
                    .filter(HoneypotLog.session_id == sid, HoneypotLog.report_id != "")
                    .order_by(HoneypotLog.id.asc())
                    .first()
                )
                if row is not None and row.report_id:
                    created = row.created_at.replace(tzinfo=timezone.utc).astimezone(TZ8)
                    return row.report_id, created.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:  # 查不到就退回新编号，但必须留痕
            logger.exception("会话报告编号查询失败（session_id=%s）", sid)
    return new_report_id(), _now_text()


def _persist_honeypot(request: ChatRequest, response: ChatResponse) -> None:
    """蜜罐一轮对话落库（含意图、实体与 MCP 调用）。"""
    try:
        with SessionLocal() as db:
            db.add(
                HoneypotLog(
                    report_id=(response.report_id or "")[:32],
                    session_id=(request.session_id or "")[:48],
                    turn_index=int(request.turn_index),
                    utterance=request.utterance[:2000],
                    reply=response.reply[:4000],
                    intent=response.intent[:120],
                    confidence=float(response.confidence),
                    persona=response.persona[:120],
                    llm_used=bool(response.llm_used),
                    entities=response.entities,
                    mcp_calls=response.mcp_calls,
                )
            )
            db.commit()
    except Exception:  # 落库失败不阻断主流程，但必须留痕
        logger.exception("蜜罐会话落库失败（session_id=%s）", request.session_id)


def _build_pipeline(rppg_result, physical, physical_s, fusion_s, risk, verdict) -> List[PipelineStep]:
    """把一次检测拆成五步，回填真实耗时与摘要。"""
    timings = getattr(rppg_result, "timings", {}) or {}
    frames = int(timings.get("frames", getattr(rppg_result, "frames_analyzed", 0)))
    fps = timings.get("fps", 0)
    physical_frames = int(getattr(physical, "frames_analyzed", 0)) if physical is not None else 0
    events = len(getattr(physical, "events", [])) if physical is not None else 0

    steps = [
        (1, "视频解码与预处理", timings.get("decode_s", 0.0),
         "{} 帧 @ {} fps · 截取前 15 秒核心片段".format(frames, fps)),
        (2, "抽帧与人脸 ROI 定位", timings.get("roi_s", 0.0),
         "三块 ROI（额头 / 左颊 / 右颊）逐帧采样"),
        (3, "rPPG 生理信号提取", timings.get("signal_s", 0.0),
         "0.7–3.5 Hz 带通滤波 + FFT，心率 {} BPM / SNR {} dB".format(
             round(float(rppg_result.bpm), 1), round(float(rppg_result.snr_db), 2))),
        (4, "MediaPipe 物理破防扫描", physical_s,
         "{} 帧 @ 12 FPS · 物理事件 {} 条".format(physical_frames, events)),
        (5, "多模态加权融合与结论", fusion_s,
         "物理 70% + 信号质量 30% → 风险 {}（{}）".format(risk, verdict)),
    ]
    return [
        PipelineStep(id=i, name=name, ms=int(round(seconds * 1000)), detail=detail)
        for i, name, seconds, detail in steps
    ]


def _combined_risk(liveness, physical) -> tuple:
    """综合风险 = 物理破防 70% + 信号质量缺口 30%（与 app.py 口径一致）。"""
    signal_gap = 100.0 * (1.0 - float(liveness.quality))
    physical_risk = float(physical.risk_score) if physical is not None else 50.0
    risk = max(0.0, min(100.0, 0.7 * physical_risk + 0.3 * signal_gap))

    # 生理信号缺失是决定性证据：静态图、冻结帧、纯图片翻拍都拿不到血流
    if getattr(liveness, "static_scene", False):
        risk = max(risk, 72.0)
    elif float(liveness.quality) < 0.35:
        # 信号质量过低时结论不可靠，至少提示人工复核
        risk = max(risk, 32.0)
    if risk >= 60:
        verdict = "高风险 · 高度疑似合成或物理攻击"
    elif risk >= 30:
        verdict = "中风险 · 存在可疑特征，建议人工复核"
    else:
        verdict = "低风险 · 未发现明显破防特征"
    return round(risk, 1), verdict


def _data_sufficiency(liveness, duration: float) -> Dict[str, Any]:
    """数据充分性必须在后端判：static_scene / face_ratio 前端拿不到，判不准。

    ``insufficient`` 时**不改** risk_score（历史结论仍可复核），只打标记，
    前端据此显示「暂无法判断」而不是把低分读成「安全」。
    """
    reasons: List[str] = []
    if getattr(liveness, "static_scene", False):
        reasons.append("画面几乎无变化，疑似静态图片或冻结帧")
    if float(getattr(liveness, "quality", 0.0) or 0.0) < 0.35:
        reasons.append("可提取的活体信号太弱")
    if float(getattr(liveness, "face_ratio", 0.0) or 0.0) < 0.5:
        # 任务书原写 0.75，但实测内置「正常真人」样本 face_ratio=0.60（Haar 级联召回首帧
        # 偶发丢失），0.75 会把正常样本全判成 insufficient；0.50 只拦真正丢脸严重的画面。
        reasons.append("部分画面未检测到清晰正脸")
    if float(duration or 0.0) < 5.0:
        reasons.append("视频过短，样本不足以判断")
    return {"level": "insufficient" if reasons else "ok", "reasons": reasons}


def _looks_like_image(data: bytes) -> bool:
    """魔数校验：后缀名可随便改，内容是不是图片只能看文件头。

    只做「是不是这四类图片」的判定，不做完整解码——完整解码交给 Pillow（见
    ``modules/vision/image_forensics.py`` 里的 ``MAX_IMAGE_PIXELS`` 解压炸弹防护）。
    空内容一律 False。
    """
    if data.startswith(b"\xff\xd8\xff"):  # JPEG
        return True
    if data.startswith(b"\x89PNG\r\n\x1a\n"):  # PNG
        return True
    if data.startswith(b"BM"):  # BMP
        return True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":  # WEBP
        return True
    return False


def _save_image_upload(upload: UploadFile) -> Path:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in IMAGE_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail="不支持的图片类型：{}。请上传 {}".format(suffix or "未知", " / ".join(sorted(IMAGE_SUFFIXES))),
        )
    tmp = _TMP_DIR / "poxiang-{}{}".format(uuid.uuid4().hex, suffix)
    try:
        payload = upload.file.read(MAX_IMAGE_BYTES + 1)
        if len(payload) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="图片超过 20MB，请先压缩")
        # 写盘前先验魔数：伪造后缀的任意文件不该被落到磁盘上再交给解码器
        if not _looks_like_image(payload):
            raise HTTPException(status_code=415, detail="文件内容不是有效的图片（魔数校验失败）")
        tmp.write_bytes(payload)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail="图片读取失败：{}".format(exc)) from exc
    return tmp


def _save_upload(upload: UploadFile) -> Path:
    """把上传流落到临时文件；返回路径，调用方负责删除。"""
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail="不支持的文件类型：{}。请上传 {}".format(
                suffix or "未知", " / ".join(sorted(ALLOWED_SUFFIXES))
            ),
        )

    fd, tmp_name = tempfile.mkstemp(prefix="poxiang_", suffix=suffix, dir=str(_TMP_DIR))
    size = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            while True:
                chunk = upload.file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="视频超过 500MB 上限")
                fh.write(chunk)
    except HTTPException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    except Exception as exc:
        Path(tmp_name).unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="读取上传内容失败：{}".format(exc)) from exc
    finally:
        try:
            upload.file.close()
        except Exception:
            pass

    if size == 0:
        Path(tmp_name).unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="上传文件为空")
    return Path(tmp_name)


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@app.get("/", include_in_schema=False)
def root():
    """有 Vue 构建产物时直接吐首页，否则返回 API 元信息。"""
    index = FRONTEND_DIST / "index.html"
    if index.is_file():
        return FileResponse(index)
    return {
        "service": "PoXiang Anti-Fraud API",
        "version": ENGINE_VERSION,
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health", response_model=HealthResponse, tags=["运维"], summary="健康检查")
def health() -> HealthResponse:
    """K8s liveness / readiness 探针入口；同时供负载均衡与监控使用。"""
    modules = {
        "rppg": bool(getattr(rppg_module, "DEPS_AVAILABLE", False)),
        "mediapipe": bool(getattr(physical_module, "DEPS_AVAILABLE", False)),
        "langgraph": bool(honeypot_graph.graph_status().get("langgraph")),
        "mcp": bool(honeypot_graph.graph_status().get("mcp_bridge")),
    }
    status = "ok" if modules["rppg"] else "degraded"
    return HealthResponse(
        status=status,
        engine=ENGINE_LABEL,
        version=ENGINE_VERSION,
        uptime_seconds=round(time.time() - STARTED_AT, 1),
        kb=_kb_stats(),
        modules=modules,
        resources=_process_snapshot(),
        database=db_ping(),
    )


@app.post(
    "/api/v1/detect/video",
    response_model=DetectResponse,
    tags=["鉴伪"],
    summary="视频活体与物理破防检测",
)
@app.post(
    "/api/v1/liveness/analyze",
    response_model=DetectResponse,
    tags=["鉴伪"],
    summary="视频鉴伪（别名，返回五步流水线耗时）",
    include_in_schema=True,
)
async def detect_video(file: UploadFile = File(..., description="mp4 / mov / avi / mkv / webm，≤500MB")) -> DetectResponse:
    """上传视频，异步执行 rPPG + MediaPipe 流水线并返回结构化报告。

    - rPPG 失败（无人脸 / 视频过短 / 解码失败）返回 **422**，detail 为中文原因；
    - 物理破防失败不阻断整体结果，原因写入 ``physical.error``；
    - 超过 15 秒的视频自动只分析前 15 秒（``liveness.truncated=true``）。
    """
    request_id = new_report_id()
    started = time.perf_counter()
    path = _save_upload(file)

    try:
        try:
            rppg_result = await run_in_threadpool(
                rppg_module.analyze_video, path, sample_fps=15, max_seconds=15.0
            )
        except rppg_module.RppgError as exc:
            raise HTTPException(status_code=422, detail="rPPG 提取失败：{}".format(exc)) from exc
        except Exception as exc:  # 未预期错误也不外泄堆栈
            raise HTTPException(status_code=500, detail="rPPG 分析异常：{}".format(type(exc).__name__)) from exc

        physical_result, physical_error = None, None
        _t_physical = time.perf_counter()
        try:
            physical_result = await run_in_threadpool(
                physical_module.analyze_video, path, sample_fps=12, max_seconds=15.0
            )
        except physical_module.PhysicalCheckError as exc:
            physical_error = str(exc)
        except Exception as exc:
            physical_error = "物理破防检测异常：{}".format(type(exc).__name__)
        physical_s = time.perf_counter() - _t_physical

        _t_fusion = time.perf_counter()
        risk_score, verdict = _combined_risk(rppg_result, physical_result)
        # 完整视频时长（不是被截断后的分析时长），<5s 视为样本不足
        source_duration = float(
            getattr(rppg_result, "source_duration", 0.0) or getattr(rppg_result, "duration", 0.0) or 0.0
        )
        data_sufficiency = _data_sufficiency(rppg_result, source_duration)
        warnings = list(getattr(rppg_result, "warnings", []) or [])
        if physical_error:
            warnings.append("物理破防未完成：{}".format(physical_error))

        pipeline_steps = _build_pipeline(
            rppg_result,
            physical_result,
            physical_s,
            time.perf_counter() - _t_fusion,
            risk_score,
            verdict,
        )

        physical_payload = None
        if physical_result is not None:
            physical_payload = PhysicalReport(
                risk_score=round(float(physical_result.risk_score), 1),
                verdict=physical_result.verdict,
                events=[
                    PhysicalEventModel(
                        t=round(float(ev.t), 2),
                        kind=ev.kind,
                        detail=ev.detail,
                        severity=getattr(ev, "severity", "中"),
                    )
                    for ev in physical_result.events[:50]
                ],
                frames=int(physical_result.frames_analyzed),
                face_ratio=round(float(physical_result.face_ratio), 3),
            )

        response = DetectResponse(
            request_id=request_id,
            engine=ENGINE_LABEL,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            risk_score=risk_score,
            verdict=verdict,
            detected_at=_now_text(),
            liveness=LivenessReport(
                bpm=round(float(rppg_result.bpm), 1),
                snr_db=round(float(rppg_result.snr_db), 2),
                duration=round(float(rppg_result.duration), 2),
                frames=int(rppg_result.frames_analyzed),
                face_ratio=round(float(rppg_result.face_ratio), 3),
                quality=round(float(rppg_result.quality), 3),
                roi=rppg_result.roi,
                truncated=bool(rppg_result.truncated),
                static_scene=bool(getattr(rppg_result, "static_scene", False)),
                data_sufficiency=data_sufficiency,
            ),
            physical=physical_payload,
            signal=_signal_payload(rppg_result),
            pipeline_steps=pipeline_steps,
            warnings=warnings,
        )
        _persist_detection(file.filename or "", response)
        return response
    finally:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


@app.post("/api/v1/detect/image", tags=["鉴伪"], summary="图片 / 截图鉴伪（ELA + EXIF + 边缘伪影）")
async def detect_image(
    file: UploadFile = File(..., description="jpg / png / webp / bmp，≤20MB"),
    use_llm: bool = Query(False, description="配置了 OPENAI_API_KEY 时可开启图文涉诈识别"),
) -> Dict[str, Any]:
    """纯本地取证：ELA 热力图、EXIF 软件痕迹、人脸边缘与频域伪影，秒级返回。"""
    request_id = new_report_id()
    started = time.time()
    path = _save_image_upload(file)
    try:
        result = await run_in_threadpool(image_module.analyze_image, path, use_llm)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("图片鉴伪失败: %s", exc)
        raise HTTPException(status_code=422, detail="图片解析失败：{}".format(exc)) from exc
    finally:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass

    result["request_id"] = request_id
    result["filename"] = file.filename or ""
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    result["engine"] = ENGINE_VERSION
    result["kind"] = "image"
    result["detected_at"] = _now_text()
    _persist_image(file.filename or "", result)
    return result


@app.get("/api/v1/samples/images", tags=["鉴伪"], summary="图片对照样本库")
def list_image_samples() -> Dict[str, Any]:
    manifest = IMAGES_DIR / "manifest.json"
    if not manifest.is_file():
        return {"count": 0, "items": []}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.exception("读取图片样本清单失败: %s", exc)
        return {"count": 0, "items": [], "error": str(exc)}

    items = []
    for item in data.get("items", []):
        path = IMAGES_DIR / str(item.get("file", ""))
        if not path.is_file():
            continue
        entry = dict(item)
        entry["url"] = "/samples/images/{}".format(path.name)
        entry.setdefault("size_kb", round(path.stat().st_size / 1024, 1))
        items.append(entry)
    return {"count": len(items), "items": items}


@app.post(
    "/api/v1/honeypot/chat",
    response_model=ChatResponse,
    tags=["蜜罐"],
    summary="AI 替身反制对话",
)
async def honeypot_chat(payload: ChatRequest) -> ChatResponse:
    """调用 LangGraph 状态机：识别意图 → 检索话术 → 生成反制回复 → 提取涉诈情报。"""
    # 校验必须放在 if payload.api_key 之外：base_url 只有同时传了 api_key 才会被真正使用，
    # 但攻击者可以先不带 key 探测，或后续轮次再补 key —— 只要 base_url 非空就得先过 SSRF 闸门。
    if payload.base_url:
        # DNS 解析是阻塞调用，本函数是 async def，必须放线程池，否则卡死事件循环
        ok, reason = await run_in_threadpool(_is_public_http_url, payload.base_url, True)
        if not ok:
            raise HTTPException(status_code=400, detail="非法的模型接口地址：{}".format(reason))

    config: Dict[str, Any] = {}
    if payload.api_key:
        config = {
            "api_key": payload.api_key,
            "base_url": payload.base_url or "https://api.openai.com/v1",
            "model": payload.model or "gpt-4o-mini",
        }

    history = [{"role": turn.role, "content": turn.content} for turn in payload.history]
    try:
        result = await run_in_threadpool(
            honeypot_graph.run_turn,
            payload.utterance,
            history=history,
            config=config,
            turn_index=payload.turn_index,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail="蜜罐工作流执行失败：{}".format(type(exc).__name__)) from exc

    entities = result.get("entities") or {}
    report_id, detected_at = _session_report(payload.session_id)
    response = ChatResponse(
        intent=str(result.get("intent", "")),
        confidence=float(result.get("confidence", 0.0)),
        reply=str(result.get("reply", "")),
        persona=str(result.get("persona", "")),
        llm_used=bool(result.get("llm_used", False)),
        report_id=report_id,
        detected_at=detected_at,
        entities={
            "cards": list(entities.get("cards", [])),
            "links": list(entities.get("links", [])),
            "phones": list(entities.get("phones", [])),
            "service_phones": list(entities.get("service_phones", [])),
            "accounts": list(entities.get("accounts", [])),
            "keywords": list(entities.get("keywords", [])),
        },
        mcp_calls=list(result.get("mcp_calls", [])),
        trace=list(result.get("trace", [])),
    )
    _persist_honeypot(payload, response)
    return response


@app.post(
    "/api/v1/kb/evolve",
    response_model=KbEvolveResponse,
    status_code=201,
    tags=["知识库"],
    summary="沉淀新套路至知识库",
    # 高危写操作：设置 POXIANG_ADMIN_TOKEN 后必须带 X-Admin-Token（未设置则放行，见 _require_admin）
    dependencies=[Depends(_require_admin)],
)
def kb_evolve(payload: KbEvolveRequest) -> KbEvolveResponse:
    """把新发现的诈骗话术写入当前进程的内存知识库，立即可被检索。"""
    # 未分类 / 未识别 一律按话术推断，避免脏分类进知识库
    category = (payload.category or "").strip()
    if category in ("", "未分类", "未识别", "其他"):
        category = infer_category("{} {}".format(payload.scene, payload.scam_script))

    try:
        entry = rag_store.get_store().add_entry(
            scene=payload.scene,
            scam_script=payload.scam_script,
            counter_strategy=payload.counter_strategy,
            category=category,
            risk_level=payload.risk_level,
            keywords=payload.keywords,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="写入知识库失败：{}".format(type(exc).__name__)) from exc

    return KbEvolveResponse(
        entry=entry,
        kb=_kb_stats(),
        message="已写入 {}，热更新立即生效".format(entry.get("id", "")),
    )


class WebHarvestRequest(BaseModel):
    query: str = Field(default="AI换脸 视频诈骗 最新案例 公安反诈", max_length=200)
    limit: int = Field(default=6, ge=1, le=20)
    use_llm: bool = Field(default=False, description="有 OPENAI_API_KEY 时可开启")


@app.get(
    "/api/v1/kb/search",
    response_model=KbSearchResponse,
    tags=["知识库"],
    summary="语义检索反诈话术",
)
def kb_search(
    q: str = Query(..., min_length=1, max_length=200, description="检索语句"),
    top_k: int = Query(3, ge=1, le=10),
) -> KbSearchResponse:
    """供前端「知识飞轮」面板做实时检索，返回场景、话术与反制策略。"""
    result = rag_store.get_store().search(q, top_k=top_k)
    return KbSearchResponse(
        query=q,
        results=result["results"],
        miss=result["miss"],
        reason=result["reason"],
        threshold=result["threshold"],
        kb=_kb_stats(),
    )


@app.get(
    "/api/v1/kb/recent",
    response_model=KbRecentResponse,
    tags=["知识库"],
    summary="最近沉淀条目",
)
def kb_recent(limit: int = Query(8, ge=1, le=50)) -> KbRecentResponse:
    """返回最近写入知识库的条目（含内置基线语料），用于飞轮面板展示。"""
    store = rag_store.get_store()
    entries = list(getattr(store, "entries", []))
    items: List[Dict[str, Any]] = []
    for entry in entries[-limit:][::-1]:
        items.append(
            {
                "id": entry.get("id", ""),
                "scene": entry.get("scene", ""),
                "category": entry.get("category", ""),
                "risk_level": entry.get("risk_level") or entry.get("risk") or "medium",
                "keywords": list(entry.get("keywords", []) or [])[:6],
                "counter_strategy": str(entry.get("counter_strategy", ""))[:120],
            }
        )
    return KbRecentResponse(items=items, kb=_kb_stats())


# ---------------------------------------------------------------------------
# 数据库：历史记录 / 司法举证 / 数据清洗
# ---------------------------------------------------------------------------


class EvidenceAddRequest(BaseModel):
    kind: str = Field(default="鉴伪结论", max_length=64)
    content: str = Field(min_length=1, max_length=4000)
    operator: str = Field(default="analyst-01", max_length=64)


@app.get("/api/v1/history/videos", tags=["历史"], summary="视频鉴伪历史")
def history_videos(limit: int = Query(20, ge=1, le=100)) -> Dict[str, Any]:
    """按时间倒序返回鉴伪记录，payload 内含完整报告，前端可点击回看。"""
    with SessionLocal() as db:
        total = db.query(VideoDetection).count()
        rows = db.query(VideoDetection).order_by(VideoDetection.id.desc()).limit(limit).all()
        items = [
            {
                "id": row.id,
                "request_id": row.request_id,
                "filename": row.filename,
                "risk_score": row.risk_score,
                "verdict": row.verdict,
                "bpm": row.bpm,
                "snr_db": row.snr_db,
                "quality": row.quality,
                "frames": row.frames,
                "elapsed_ms": row.elapsed_ms,
                "created_at": row.created_at.isoformat() + "Z",
                "payload": row.payload,
            }
            for row in rows
        ]
    return {"items": items, "total": total}


@app.get("/api/v1/history/honeypot", tags=["历史"], summary="蜜罐对话历史")
def history_honeypot(limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
    with SessionLocal() as db:
        total = db.query(HoneypotLog).count()
        rows = db.query(HoneypotLog).order_by(HoneypotLog.id.desc()).limit(limit).all()
        items = [
            {
                "id": row.id,
                "session_id": row.session_id,
                "turn_index": row.turn_index,
                "utterance": row.utterance,
                "reply": row.reply,
                "intent": row.intent,
                "confidence": row.confidence,
                "persona": row.persona,
                "llm_used": row.llm_used,
                "entities": row.entities,
                "mcp_calls": row.mcp_calls,
                "created_at": row.created_at.isoformat() + "Z",
            }
            for row in rows
        ]
    return {"items": items, "total": total}


# ---------------------------------------------------------------------------
# 报告导出：把 MCP 的 generate_and_archive_pdf 用 REST 暴露出来
# （Vue 里的「导出 PDF」只是 window.print()，不是真报告；PDF 此前是死代码）
# ---------------------------------------------------------------------------


def _utc_to_text(value: Optional[datetime]) -> str:
    """DB 里存的是 naive UTC，转 UTC+8 文案，和前端 / PDF 页眉口径一致。"""
    if value is None:
        return _now_text()
    return value.replace(tzinfo=timezone.utc).astimezone(TZ8).strftime("%Y-%m-%d %H:%M:%S")


def _pdf_payload_for_video(request_id: str) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        row = (
            db.query(VideoDetection)
            .filter(VideoDetection.request_id == request_id)
            .order_by(VideoDetection.id.desc())
            .first()
        )
        if row is None:
            return None
        stored = row.payload or {}
        liveness = stored.get("liveness") or {}
        physical = stored.get("physical") or {}
        detected_at = _utc_to_text(row.created_at)
        return {
            "report_id": row.request_id,
            "kind": "video",
            "detected_at": detected_at,
            "generated_at": detected_at,
            "bpm": liveness.get("bpm", row.bpm),
            "snr_db": liveness.get("snr_db", row.snr_db),
            "quality": liveness.get("quality", row.quality),
            "risk_score": stored.get("risk_score", row.risk_score),
            "verdict": stored.get("verdict", row.verdict),
            "physical_events": physical.get("events") or [],
            "data_source": "视频鉴伪记录 {}".format(row.filename or request_id),
            "data_sufficiency": liveness.get("data_sufficiency") or {},
            "account": "",
            "holder": "",
            "bank": "",
        }


def _pdf_payload_for_image(request_id: str) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        row = (
            db.query(ImageDetection)
            .filter(ImageDetection.request_id == request_id)
            .order_by(ImageDetection.id.desc())
            .first()
        )
        if row is None:
            return None
        stored = row.payload or {}
        detected_at = _utc_to_text(row.created_at)
        return {
            "report_id": row.request_id,
            "kind": "image",
            "detected_at": detected_at,
            "generated_at": detected_at,
            "bpm": 0.0,
            "snr_db": 0.0,
            "quality": None,
            "risk_score": stored.get("risk_score", row.risk_score),
            "verdict": stored.get("verdict", row.verdict),
            "physical_events": [],
            "data_source": "图片鉴伪记录 {}（ELA / EXIF / 边缘伪影）".format(row.filename or request_id),
            "data_sufficiency": stored.get("data_sufficiency") or {},
            "account": "",
            "holder": "",
            "bank": "",
        }


def _pdf_payload_for_honeypot(session_id: str) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        rows = (
            db.query(HoneypotLog)
            .filter(HoneypotLog.session_id == session_id)
            .order_by(HoneypotLog.id.asc())
            .all()
        )
        if not rows:
            return None
        best = max(rows, key=lambda r: float(r.confidence or 0.0))
        cards: List[str] = []
        links: List[str] = []
        for row in rows:
            entities = row.entities or {}
            cards.extend(str(c) for c in (entities.get("cards") or []))
            links.extend(str(l) for l in (entities.get("links") or []))
        intent = str(best.intent or "")
        if cards:
            risk, verdict = 72.0, "高风险 · 蜜罐会话命中涉诈收款账号"
        elif intent and not intent.startswith("未识别"):
            risk, verdict = 45.0, "中风险 · 蜜罐会话命中可疑诈骗话术"
        else:
            risk, verdict = 20.0, "低风险 · 本次会话未识别到明确诈骗特征"
        detected_at = _utc_to_text(rows[0].created_at)
        return {
            "report_id": rows[0].report_id or stable_report_id({"session_id": session_id}),
            "kind": "honeypot",
            "detected_at": detected_at,
            "generated_at": detected_at,
            "bpm": 0.0,
            "snr_db": 0.0,
            "quality": None,
            "risk_score": risk,
            "verdict": verdict,
            "physical_events": [],
            "data_source": "蜜罐反制会话 {}（共 {} 轮）".format(session_id, len(rows)),
            "account": cards[0] if cards else "",
            "holder": "",
            "bank": "",
        }


@app.get(
    "/api/v1/report/pdf",
    tags=["鉴伪"],
    summary="服务端生成并下载司法级 PDF 报告",
)
def report_pdf(
    kind: str = Query(..., pattern="^(video|image|honeypot)$", description="video / image / honeypot"),
    request_id: str = Query("", description="视频 / 图片鉴伪编号"),
    session_id: str = Query("", description="蜜罐会话编号"),
) -> FileResponse:
    """按检测记录现生成 PDF（含页眉四要素与 SHA-256 指纹），文件名即报告编号。

    记录不存在返回 404；PDF 依赖缺失返回 503 —— 都不往外抛 500 堆栈。
    """
    if kind == "honeypot":
        if not session_id:
            raise HTTPException(status_code=400, detail="蜜罐报告需要 session_id")
        payload = _pdf_payload_for_honeypot(session_id)
        missing = "会话 {}".format(session_id)
    else:
        if not request_id:
            raise HTTPException(status_code=400, detail="视频 / 图片报告需要 request_id")
        payload = _pdf_payload_for_video(request_id) if kind == "video" else _pdf_payload_for_image(request_id)
        missing = "记录 {}".format(request_id)

    if payload is None:
        raise HTTPException(status_code=404, detail="找不到对应的检测{}".format(missing))

    try:
        # 惰性导入：reportlab / fastmcp 属于可选能力，不影响纯 API 启动
        from modules.mcp.mcp_server import generate_and_archive_pdf

        result = generate_and_archive_pdf(payload)
    except Exception as exc:
        logger.exception("PDF 生成失败: %s", exc)
        raise HTTPException(status_code=503, detail="PDF 生成能力不可用，请确认已安装 reportlab") from exc

    if not result.get("ok"):
        raise HTTPException(
            status_code=503, detail=str(result.get("error") or "PDF 生成失败，请稍后重试")
        )

    path = Path(str(result.get("abs_path", "")))
    if not path.is_file():
        raise HTTPException(status_code=500, detail="PDF 已生成但归档文件缺失")

    return FileResponse(
        path,
        media_type="application/pdf",
        filename="{}.pdf".format(result.get("report_id") or "PoXiang-report"),
    )


@app.get("/api/v1/evidence/list", tags=["举证"], summary="司法哈希链")
def evidence_list(limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
    with SessionLocal() as db:
        total = db.query(JudicialEvidence).count()
        rows = db.query(JudicialEvidence).order_by(JudicialEvidence.id.desc()).limit(limit).all()
        items = [
            {
                "id": row.id,
                "index": row.id,
                "kind": row.kind,
                "content": row.content,
                "operator": row.operator,
                "prev": row.prev_hash,
                "hash": row.hash,
                "ts": row.created_at.isoformat() + "Z",
                # 证据编号的日期段按北京时间（与检测报告编号同口径），别用 UTC 切日
                "date_tag": (row.created_at + timedelta(hours=8)).strftime("%Y%m%d"),
            }
            for row in rows
        ]
        head = rows[0].hash if rows else "GENESIS"
    return {"items": items, "total": total, "head_hash": head}


def _evidence_add_once(payload: EvidenceAddRequest) -> Dict[str, Any]:
    """追加一条证据（单次尝试）。并发保护三层，任一层命中都足以阻止链分叉：

    1. 单进程（``--workers=1``）靠 ``_EVIDENCE_LOCK``；
    2. 跨 worker / 跨副本靠 PostgreSQL 事务级 advisory lock；
    3. 兜底靠 ``judicial_evidences.prev_hash`` 唯一约束 —— 前两层失效时，
       后到的事务会撞 ``IntegrityError``，由 :func:`evidence_add` 重试。

    为什么不能只用 ``SELECT ... FOR UPDATE`` 锁尾行：READ COMMITTED 下阻塞方拿到锁后
    EvalPlanQual 只重判「被 UPDATE 过的行」，而追加场景里尾行从没被改过 → 仍然读到旧尾行
    → 两条新记录指向同一个 ``prev_hash``，链静默分叉；表为空时更直接（无行可锁，都读 GENESIS）。
    唯一约束是唯一能覆盖「还没插入的行」的机制。
    """
    ts = datetime.now(timezone.utc)
    with _EVIDENCE_LOCK:
        with SessionLocal() as db:
            if not IS_SQLITE:
                # 事务级锁：db.commit() 时自动释放，无需显式 unlock。
                # 它的价值是**减少**冲突次数（让大多数请求一次成功），正确性由唯一约束保证。
                db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _EVIDENCE_ADVISORY_KEY})
            last = db.query(JudicialEvidence).order_by(JudicialEvidence.id.desc()).first()
            prev = last.hash if last else "GENESIS"
            digest = hashlib.sha256(
                "{}|{}|{}|{}|{}".format(prev, payload.kind, payload.content, payload.operator, ts.isoformat()).encode("utf-8")
            ).hexdigest()
            row = JudicialEvidence(
                kind=payload.kind,
                content=payload.content,
                operator=payload.operator,
                prev_hash=prev,
                hash=digest,
                created_at=ts.replace(tzinfo=None),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            total = db.query(JudicialEvidence).count()
            item = {
                "id": row.id,
                "index": row.id,
                "kind": row.kind,
                "content": row.content,
                "operator": row.operator,
                "prev": row.prev_hash,
                "hash": row.hash,
                "ts": row.created_at.isoformat() + "Z",
                "date_tag": (row.created_at + timedelta(hours=8)).strftime("%Y%m%d"),
            }
    return {"item": item, "head_hash": digest, "total": total}


@app.post(
    "/api/v1/evidence/add",
    status_code=201,
    tags=["举证"],
    summary="固化一条证据",
    # 往司法证据链追加行比 /kb/clean 更敏感，同样受令牌保护（未配置令牌时放行）
    dependencies=[Depends(_require_admin)],
)
def evidence_add(payload: EvidenceAddRequest) -> Dict[str, Any]:
    """服务端计算 SHA-256；并发冲突由 prev_hash 唯一约束兜底后重试。

    证据链是**追加**语义，两个并发请求读到同一个尾节点就会分叉。唯一约束把这种
    竞争变成 ``IntegrityError``，这里重试 3 次（每次重新读尾、重新算哈希）即可收敛。
    单进程内 ``_EVIDENCE_LOCK`` 已串行化，所以重试实际只在多进程/多副本下触发。
    """
    last_error: Optional[Exception] = None
    for attempt in range(3):
        try:
            return _evidence_add_once(payload)
        except IntegrityError as exc:  # 另一个进程抢先插了同一个 tail
            last_error = exc
            time.sleep(0.03 * (attempt + 1))
    # 3 次都撞说明有持续竞争（或唯一索引建在了脏数据上），交给调用方决定是否重试
    logger.error("证据链并发冲突，重试 3 次仍失败", exc_info=last_error)
    raise HTTPException(status_code=409, detail="证据链写入冲突，请重试")


@app.post(
    "/api/v1/kb/web-harvest",
    tags=["知识库"],
    summary="联网采集最新视频诈骗案例",
    # 高危写操作（会打外网并写库）：设置 POXIANG_ADMIN_TOKEN 后必须带 X-Admin-Token
    dependencies=[Depends(_require_admin)],
)
def kb_web_harvest(payload: WebHarvestRequest) -> Dict[str, Any]:
    """检索 → 结构化 → 去重入库 → 热更新 RAG。

    只采真实公开源（Bing 新闻 / 中新网 / 12321），抓不到就是 0 条，不做任何模板补齐；
    运行期只写数据库与内存索引，不回写仓库 JSON（避免容器内改代码）。
    """
    try:
        from scripts.web_harvest_kb import harvest
    except Exception as exc:
        logger.exception("导入采集脚本失败: %s", exc)
        raise HTTPException(status_code=500, detail="采集脚本不可用：{}".format(exc)) from exc

    try:
        result = harvest(
            query=payload.query,
            limit=payload.limit,
            use_llm=payload.use_llm,
            write_json=False,
            write_db=True,
            refresh_rag=True,
        )
    except Exception as exc:
        logger.exception("联网采集失败: %s", exc)
        raise HTTPException(status_code=500, detail="采集失败：{}".format(exc)) from exc

    result["kb"] = _kb_stats().model_dump()
    return result


@app.get(
    "/api/v1/kb/harvest-status",
    tags=["知识库"],
    summary="联网采集定时任务状态",
)
def kb_harvest_status() -> Dict[str, Any]:
    """返回后台定时采集的开关、周期与上次运行结果（供「知识飞轮」面板展示）。"""
    return {
        "auto_enabled": _auto_harvest_enabled(),
        "interval_hours": _harvest_interval_hours(),
        "last": dict(_LAST_HARVEST),
    }


def _kb_json_entries() -> List[Dict[str, Any]]:
    """直接读 JSON 语料（不读 DB）：DB 与 JSON 曾出现 171 vs 154 的口径漂移，条目清单以 JSON 为准。"""
    try:
        payload = json.loads(KB_JSON_PATH.read_text(encoding="utf-8"))
        return list(payload.get("entries") or [])
    except Exception:
        return []


def _source_bucket(source: Any) -> str:
    """来源归桶：web: 前缀 → web；seed* → seed；其余（含空）→ manual。"""
    value = str(source or "")
    if value.startswith("web:"):
        return "web"
    if value.startswith("seed"):
        return "seed"
    return "manual"


@app.get(
    "/api/v1/kb/entries",
    tags=["知识库"],
    summary="知识库条目清单（按来源筛选）",
)
def kb_entries(
    source: str = Query("all", pattern="^(all|web|manual|seed)$", description="来源筛选"),
    limit: int = Query(100, ge=1, le=500, description="最多返回条数"),
) -> Dict[str, Any]:
    """返回条目清单与各来源计数；计数从 JSON 实时算，避免和 /health 的规模对不上。"""
    entries = _kb_json_entries()
    counts = {"all": len(entries), "web": 0, "manual": 0, "seed": 0}
    for entry in entries:
        counts[_source_bucket(entry.get("source"))] += 1

    picked = [
        entry for entry in entries if source == "all" or _source_bucket(entry.get("source")) == source
    ]
    picked.sort(key=lambda entry: str(entry.get("id", "")))
    items = [
        {
            "id": str(entry.get("id", "")),
            "title": str(entry.get("title") or entry.get("scene", "")),
            "scene": str(entry.get("scene", "")),
            "category": str(entry.get("category", "")),
            "source": str(entry.get("source", "")),
            "risk_level": str(entry.get("risk_level") or entry.get("risk") or "medium"),
            # 历史条目大多没有 url（153/158），前端按 isHttpUrl 判断，空串不会渲染成空链接
            "url": str(entry.get("url") or ""),
        }
        for entry in picked[:limit]
    ]
    return {"total": len(entries), "counts": counts, "items": items}


@app.get("/api/v1/samples", tags=["鉴伪"], summary="内置对照样本库")
def list_samples() -> Dict[str, Any]:
    """返回内置样本清单（正常 / 异常两类，含预期风险），供前端一键切换对比。"""
    if not SAMPLE_MANIFEST.is_file():
        legacy = SAMPLES_DIR / "face_sample_12s.mp4"
        items = (
            [
                {
                    "file": legacy.name,
                    "name": "内置演示样本",
                    "kind": "normal",
                    "expected": "低风险",
                    "desc": "默认真人样本",
                    "size_mb": round(legacy.stat().st_size / (1024 * 1024), 2),
                }
            ]
            if legacy.is_file()
            else []
        )
        return {"count": len(items), "items": items, "source": SAMPLES_DIR.name}

    try:
        manifest = json.loads(SAMPLE_MANIFEST.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.exception("读取样本清单失败: %s", exc)
        return {"count": 0, "items": [], "source": SAMPLES_DIR.name, "error": str(exc)}

    items = []
    for item in manifest.get("items", []):
        path = SAMPLES_DIR / str(item.get("file", ""))
        if not path.is_file():
            continue
        entry = dict(item)
        entry["url"] = "/samples/{}".format(path.name)
        entry.setdefault("size_mb", round(path.stat().st_size / (1024 * 1024), 2))
        items.append(entry)

    return {
        "count": len(items),
        "items": items,
        "source": SAMPLES_DIR.name,
        "resolution": manifest.get("resolution"),
        "fps": manifest.get("fps"),
    }


@app.get("/api/v1/kb/cleaning-report", tags=["知识库"], summary="数据清洗报告")
def kb_cleaning_report() -> Dict[str, Any]:
    with SessionLocal() as db:
        total = db.query(AntifraudKB).count()
        by_category = db.query(AntifraudKB.category, func.count(AntifraudKB.id)).group_by(AntifraudKB.category).all()
        by_risk = db.query(AntifraudKB.risk_level, func.count(AntifraudKB.id)).group_by(AntifraudKB.risk_level).all()
    return {
        "report": CLEANING_STATE.get("report"),
        "ran_at": CLEANING_STATE.get("ran_at"),
        "error": CLEANING_STATE.get("error"),
        "connection": db_ping(),
        "db": {
            "total": total,
            "categories": [{"name": name, "count": count} for name, count in by_category],
            "risks": {name: count for name, count in by_risk},
        },
    }


@app.post(
    "/api/v1/kb/clean",
    tags=["知识库"],
    summary="重新执行清洗",
    # 高危写操作（force=true 会清空重建知识库）：设置 POXIANG_ADMIN_TOKEN 后必须带 X-Admin-Token
    dependencies=[Depends(_require_admin)],
)
def kb_clean(force: bool = Query(False, description="true 则清空重建")) -> Dict[str, Any]:
    seed_run = _seed_runner()

    try:
        stats = seed_run(force=force)
    except Exception as exc:
        logger.exception("重新清洗失败: %s", exc)
        raise HTTPException(status_code=500, detail="清洗失败：{}".format(exc)) from exc
    CLEANING_STATE.update({"report": stats, "ran_at": time.time(), "error": None})
    return {"report": stats, "connection": db_ping()}


# ---------------------------------------------------------------------------
# Vue SPA 同源托管（构建产物存在时才启用，纯 API 部署不受影响）
# ---------------------------------------------------------------------------

if SAMPLES_DIR.is_dir():
    # 演示视频：前端「一键加载演示样本」通过 /samples/xxx.mp4 拉取后复用 detect 接口
    app.mount("/samples", StaticFiles(directory=str(SAMPLES_DIR)), name="samples")

if (FRONTEND_DIST / "index.html").is_file():
    _assets = FRONTEND_DIST / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        """Vue Router history 模式兜底：非 API 路径统一返回 index.html。"""
        reserved = ("api/", "docs", "redoc", "openapi.json", "health", "assets/", "samples/")
        if full_path.startswith(reserved):
            raise HTTPException(status_code=404, detail="Not Found")

        if full_path:
            candidate = (FRONTEND_DIST / full_path).resolve()
            try:
                inside = candidate.is_relative_to(FRONTEND_DIST.resolve())
            except AttributeError:  # Python < 3.9 兜底
                inside = str(candidate).startswith(str(FRONTEND_DIST.resolve()))
            if inside and candidate.is_file():
                return FileResponse(candidate)

        return FileResponse(FRONTEND_DIST / "index.html")
