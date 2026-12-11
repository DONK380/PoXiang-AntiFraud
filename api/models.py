"""破相 PoXiang · ORM 模型（SQLAlchemy 2.0）。

四张表覆盖业务闭环：
- ``video_detections``   视频鉴伪历史（含完整报告 JSON）
- ``honeypot_logs``      蜜罐对话与涉诈情报
- ``judicial_evidences`` 司法哈希链（prev_hash → hash）
- ``antifraud_kb``       反诈知识库（content_hash 唯一，供清洗与检索）
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import DateTime, Float, Integer, JSON, String, Text, Index
from sqlalchemy.orm import Mapped, mapped_column

from api.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class VideoDetection(Base):
    __tablename__ = "video_detections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    filename: Mapped[str] = mapped_column(String(255), default="")
    risk_score: Mapped[float] = mapped_column(Float, default=0.0)
    verdict: Mapped[str] = mapped_column(String(160), default="")
    bpm: Mapped[float] = mapped_column(Float, default=0.0)
    snr_db: Mapped[float] = mapped_column(Float, default=0.0)
    quality: Mapped[float] = mapped_column(Float, default=0.0)
    frames: Mapped[int] = mapped_column(Integer, default=0)
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0)
    physical_risk: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # 数据充分性：ok / insufficient（画面条件不足时前端显示「暂无法判断」而不是低风险）
    sufficiency: Mapped[str] = mapped_column(String(16), default="ok")
    payload: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)


class ImageDetection(Base):
    """图片 / 截图鉴伪历史（原实现不落库，导致 PDF 端点无处取结论）。"""

    __tablename__ = "image_detections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    filename: Mapped[str] = mapped_column(String(255), default="")
    risk_score: Mapped[float] = mapped_column(Float, default=0.0)
    verdict: Mapped[str] = mapped_column(String(160), default="")
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0)
    sufficiency: Mapped[str] = mapped_column(String(16), default="ok")
    payload: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)


class HoneypotLog(Base):
    __tablename__ = "honeypot_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 一会话一编号：首轮生成，后续轮次复用（PDF 端点按 session_id 回查）
    report_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    session_id: Mapped[str] = mapped_column(String(48), index=True, default="")
    turn_index: Mapped[int] = mapped_column(Integer, default=0)
    utterance: Mapped[str] = mapped_column(Text, default="")
    reply: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str] = mapped_column(String(120), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    persona: Mapped[str] = mapped_column(String(120), default="")
    llm_used: Mapped[bool] = mapped_column(default=False)
    entities: Mapped[Dict[str, List[str]]] = mapped_column(JSON, default=dict)
    mcp_calls: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)


class JudicialEvidence(Base):
    __tablename__ = "judicial_evidences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(64), default="鉴伪结论")
    content: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(64), default="analyst-01")
    # prev_hash 的唯一性**只在** database._ensure_evidence_unique_prev() 里建
    # （索引名 ux_judicial_evidences_prev_hash），这里刻意不写 unique=True：
    # 两处都声明会在新库上建出两个同列唯一索引（内联 UNIQUE 约束 + 显式索引），
    # 每次 INSERT 白维护一份，排障时两个名字还容易误判。单一事实来源，也和老库迁移逻辑一致。
    prev_hash: Mapped[str] = mapped_column(String(64), default="GENESIS")
    hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)


class AntifraudKB(Base):
    __tablename__ = "antifraud_kb"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entry_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, default="")
    scene: Mapped[str] = mapped_column(String(255), default="")
    category: Mapped[str] = mapped_column(String(120), index=True, default="未分类")
    risk_level: Mapped[str] = mapped_column(String(16), default="medium")
    scam_script: Mapped[str] = mapped_column(Text, default="")
    counter_strategy: Mapped[str] = mapped_column(Text, default="")
    keywords: Mapped[List[str]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(64), default="antifraud_kb.json")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)

    __table_args__ = (Index("ix_kb_category_risk", "category", "risk_level"),)
