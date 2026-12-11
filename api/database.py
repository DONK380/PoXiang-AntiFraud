"""破相 PoXiang · 数据访问层。

优先使用环境变量 ``DATABASE_URL``（兼容 Supabase / PostgreSQL），
未配置时自动降级到本地 SQLite ``data/poxiang.db``。

用法：
    from api.database import SessionLocal, init_db

    init_db()
    with SessionLocal() as db:
        db.add(...)
        db.commit()
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Generator, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

logger = logging.getLogger("poxiang.db")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
LOCAL_DB = DATA_DIR / "poxiang.db"


def _normalize_url(raw: str) -> str:
    """把常见的 Postgres URL 归一化为 SQLAlchemy + psycopg 驱动格式。"""
    url = raw.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def database_url() -> str:
    raw = os.getenv("DATABASE_URL", "").strip()
    if raw:
        return _normalize_url(raw)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return "sqlite:///{}".format(LOCAL_DB.as_posix())


DATABASE_URL = database_url()
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine = create_engine(
    DATABASE_URL,
    future=True,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False} if IS_SQLITE else {},
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


# 新增列的最小迁移：``create_all`` 只建新表，老库不会自动补列。
# 不用 Alembic（不引新依赖），SQLite / PostgreSQL 都支持 ADD COLUMN。
_NEW_COLUMNS = {
    "video_detections": {"sufficiency": "VARCHAR(16) DEFAULT 'ok'"},
    "honeypot_logs": {"report_id": "VARCHAR(32) DEFAULT ''"},
}


def _add_missing_columns() -> None:
    """给已存在的老表补新列；任何失败都静默，不阻断建表与服务启动。"""
    from sqlalchemy import inspect

    try:
        inspector = inspect(engine)
    except Exception:
        return
    for table, columns in _NEW_COLUMNS.items():
        try:
            existing = {col["name"] for col in inspector.get_columns(table)}
        except Exception:
            continue
        for name, ddl in columns.items():
            if name in existing:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE {} ADD COLUMN {} {}".format(table, name, ddl)))
            except Exception:
                pass


_EVIDENCE_PREV_INDEX = "ux_judicial_evidences_prev_hash"


def _ensure_evidence_unique_prev() -> None:
    """prev_hash 唯一：并发追加时第二个事务会撞约束，由 evidence_add 重试。

    比 ``SELECT ... FOR UPDATE`` 可靠 —— 尾部追加场景锁不住「还没插入的行」，
    表空时更是无行可锁（两个事务都读到 GENESIS）。唯一索引让分叉从
    「静默脏数据」变成「可捕获的 IntegrityError」，再由上层重试收敛。

    ``create_all`` 只建新表，老库不会自动加约束，所以这里显式补一次。
    """
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS {} ON judicial_evidences(prev_hash)".format(
                        _EVIDENCE_PREV_INDEX
                    )
                )
            )
    except Exception:  # 老库若已有重复数据，索引建不起来也不能让服务起不来
        logger.exception("prev_hash 唯一索引创建失败")
        return
    _verify_evidence_unique_prev()


def _verify_evidence_unique_prev() -> None:
    """确认唯一索引真的存在 —— 它是证据链并发保护的最后一层。

    为什么必须单独确认：``_ensure_evidence_unique_prev`` 的异常被吞掉（不能让服务起不来），
    而模型里又刻意没有 ``unique=True``（避免建出两个同列唯一索引）。两条叠加的结果是：
    索引一旦没建出来，证据链就只剩 ``_EVIDENCE_LOCK``（仅单进程）与 PG advisory lock
    （需 PG）两层，**SQLite 多进程/多副本场景下会静默分叉**。

    这里用 ERROR 级日志把这件事喊出来。不在这里 raise 的原因：``init_db`` 的调用方
    （``api.server.lifespan``）把异常整体 try/except 掉了，raise 并不会阻止服务开始接流量，
    只会让日志更难读。真正需要硬性 fail-fast 时应改 lifespan 的降级策略，不在本函数职责内。
    """
    from sqlalchemy import inspect as sa_inspect

    try:
        names = {idx["name"] for idx in sa_inspect(engine).get_indexes("judicial_evidences")}
    except Exception:
        logger.exception("读取 judicial_evidences 索引清单失败，无法确认 prev_hash 唯一索引")
        return
    if _EVIDENCE_PREV_INDEX not in names:
        logger.error(
            "prev_hash 唯一索引 %s 缺失：证据链第三层并发保护未生效"
            "（SQLite 多进程/多副本下链可能静默分叉），请检查建表权限与库内重复数据",
            _EVIDENCE_PREV_INDEX,
        )


def init_db() -> None:
    """建表（幂等），并给老库补齐本轮新增列与唯一索引。"""
    from api import models  # noqa: F401  —— 触发模型注册

    Base.metadata.create_all(bind=engine)
    _add_missing_columns()
    _ensure_evidence_unique_prev()


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：按请求提供会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _safe_db_target() -> str:
    """给前端展示的数据库位置：永不含用户名与密码。

    ``DATABASE_URL`` 在 PostgreSQL 下形如 ``postgresql+psycopg://user:pass@host:5432/db``，
    原实现直接把 scheme 剥掉返回，等于把生产库账号密码挂在 ``/health`` 上。
    这里只回 host:port/database 三元组，SQLite 一律模糊成 ``sqlite (local)``（不回显绝对路径）。
    """
    if IS_SQLITE:
        return "sqlite (local)"
    try:
        u = make_url(DATABASE_URL)
        return "{}:{}/{}".format(
            u.host or "unknown", u.port or 5432, (u.database or "").lstrip("/")
        )
    except Exception:
        return "postgresql (配置不可解析)"


def ping() -> dict:
    """连接探针：给观测台展示数据库状态。"""
    info = {
        "url": _safe_db_target(),
        "driver": "sqlite" if IS_SQLITE else "postgresql",
        "ok": False,
    }
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        info["ok"] = True
    except Exception as exc:  # 探针失败不影响主流程
        # 只记异常类型：驱动层的报错原文常带完整连接串（含密码），不能回给前端
        info["error"] = type(exc).__name__
    return info


def session_scope() -> Optional[Session]:
    """后台任务用的短会话（调用方负责 close）。"""
    return SessionLocal()
