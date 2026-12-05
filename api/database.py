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

import os
from pathlib import Path
from typing import Generator, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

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


def init_db() -> None:
    """建表（幂等）。"""
    from api import models  # noqa: F401  —— 触发模型注册

    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：按请求提供会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ping() -> dict:
    """连接探针：给观测台展示数据库状态。"""
    info = {
        "url": DATABASE_URL.replace(DATABASE_URL.split("://")[0] + "://", "", 1)
        if "://" in DATABASE_URL
        else DATABASE_URL,
        "driver": "sqlite" if IS_SQLITE else "postgresql",
        "ok": False,
    }
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        info["ok"] = True
    except Exception as exc:  # 探针失败不影响主流程
        info["error"] = "{}: {}".format(type(exc).__name__, exc)
    return info


def session_scope() -> Optional[Session]:
    """后台任务用的短会话（调用方负责 close）。"""
    return SessionLocal()
