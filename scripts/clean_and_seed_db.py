"""破相 PoXiang · 知识库清洗与入库（ETL）。

读取 ``data/antifraud_kb.json``，执行：
1. 文本清洗：去控制字符、压缩空白、去首尾空格
2. 去重：按「场景 + 话术」归一化后的 SHA-256 判重
3. 分类修复：空值 / uncategorized / 未分类 → 依据关键词归类
4. 风险等级标准化：高/中/低、HIGH 等 → high / medium / low
5. 写入 ``antifraud_kb``（content_hash 唯一索引，重复跳过）

CLI：
    python scripts/clean_and_seed_db.py [--force]
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.database import SessionLocal, init_db  # noqa: E402
from api.kb_hash import content_hash  # noqa: E402  与采集管线共用同一 hash 口径
from api.models import AntifraudKB, HoneypotLog  # noqa: E402
from modules.agent.classify import build_title, infer_category, infer_intent, is_dirty  # noqa: E402

KB_JSON = PROJECT_ROOT / "data" / "antifraud_kb.json"

CANONICAL_CATEGORIES = [
    "AI换脸与拟声冒充",
    "冒充老板与财务转账",
    "熟人借钱与换号诈骗",
    "冒充公检法",
    "屏幕共享与远程控制",
    "杀猪盘与虚假投资",
    "刷单返利与兼职",
    "冒充客服退款与理赔",
    "验证码与账户盗刷",
    "贷款征信与校园贷",
]

CATEGORY_KEYWORDS = {
    "AI换脸与拟声冒充": ["换脸", "拟声", "AI", "视频通话", "合成"],
    "冒充老板与财务转账": ["老板", "财务", "转账", "领导"],
    "熟人借钱与换号诈骗": ["熟人", "借钱", "换号", "朋友"],
    "冒充公检法": ["公安", "警察", "检察院", "法院", "洗钱", "涉案"],
    "屏幕共享与远程控制": ["屏幕共享", "远程", "会议", "投屏"],
    "杀猪盘与虚假投资": ["投资", "杀猪盘", "理财", "博彩", "收益"],
    "刷单返利与兼职": ["刷单", "返利", "兼职", "垫付"],
    "冒充客服退款与理赔": ["客服", "退款", "理赔", "快递"],
    "验证码与账户盗刷": ["验证码", "盗刷", "短信", "银行"],
    "贷款征信与校园贷": ["贷款", "征信", "校园贷", "额度"],
}

RISK_MAP = {
    "high": "high", "高": "high", "高危": "high", "高风险": "high", "严重": "high", "critical": "high",
    "medium": "medium", "中": "medium", "中危": "medium", "中风险": "medium", "moderate": "medium",
    "low": "low", "低": "low", "低危": "low", "低风险": "low", "info": "low",
}

_CONTROL = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]")
_SPACE = re.compile(r"[ \t\u3000]+")


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = _CONTROL.sub("", text)
    text = _SPACE.sub(" ", text)
    return text.strip()


def normalize_category(raw: Any, scene: str, script: str, keywords: Iterable[str]) -> Tuple[str, bool]:
    """返回 (分类, 是否修复过)。"""
    value = clean_text(raw)
    if value and value not in {"uncategorized", "Uncategorized", "未分类", "其他", "unknown"}:
        return value, False

    return infer_category(" ".join([scene, script, " ".join(keywords)])), True


def normalize_risk(raw: Any) -> Tuple[str, bool]:
    value = clean_text(raw).lower()
    mapped = RISK_MAP.get(value)
    if mapped:
        return mapped, mapped != value
    return "medium", True


def clean_entries(raw_entries: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    stats = {
        "raw": len(raw_entries),
        "cleaned_text": 0,
        "deduped": 0,
        "fixed_category": 0,
        "fixed_risk": 0,
        "invalid": 0,
    }
    seen = set()
    cleaned: List[Dict[str, Any]] = []

    for item in raw_entries:
        scene = clean_text(item.get("scene"))
        script = clean_text(item.get("scam_script"))
        counter = clean_text(item.get("counter_strategy"))
        if not scene or not script:
            stats["invalid"] += 1
            continue

        raw_keywords = item.get("keywords") or []
        if isinstance(raw_keywords, str):
            raw_keywords = [k for k in re.split(r"[,，;；\s]+", raw_keywords) if k]
        keywords = [clean_text(k) for k in raw_keywords if clean_text(k)]

        category, cat_fixed = normalize_category(item.get("category"), scene, script, keywords)
        risk, risk_fixed = normalize_risk(item.get("risk_level"))

        if any(clean_text(item.get(k)) != (item.get(k) or "") for k in ("scene", "scam_script", "counter_strategy")):
            stats["cleaned_text"] += 1
        stats["fixed_category"] += int(cat_fixed)
        stats["fixed_risk"] += int(risk_fixed)

        digest = content_hash(scene, script)
        if digest in seen:
            stats["deduped"] += 1
            continue
        seen.add(digest)

        cleaned.append(
            {
                "entry_id": clean_text(item.get("id")) or "AF-{:04d}".format(len(cleaned) + 1),
                "scene": scene,
                "category": category,
                "risk_level": risk,
                "scam_script": script,
                "counter_strategy": counter,
                "keywords": keywords,
                "content_hash": digest,
                "source": "antifraud_kb.json",
            }
        )

    return cleaned, stats


def load_raw_entries() -> List[Dict[str, Any]]:
    data = json.loads(KB_JSON.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return list(data.get("entries") or data.get("items") or [])
    return list(data)


def fix_dirty_rows() -> Dict[str, int]:
    """清理历史「未识别 / 未分类」脏数据（数据库层）。"""
    fixed_kb = 0
    fixed_hp = 0
    with SessionLocal() as db:
        for row in db.query(AntifraudKB).all():
            if is_dirty(row.category) or "未识别" in (row.scene or ""):
                text = "{} {}".format(row.scene or "", row.scam_script or "")
                category = infer_category(text)
                row.category = category
                if is_dirty(row.scene) or "未识别" in (row.scene or ""):
                    row.scene = build_title(text, category)
                fixed_kb += 1

        for row in db.query(HoneypotLog).filter(HoneypotLog.intent.like("未识别%")).all():
            row.intent = infer_intent("{} {}".format(row.utterance or "", row.reply or ""))
            fixed_hp += 1

        db.commit()
    return {"kb_dirty_fixed": fixed_kb, "honeypot_dirty_fixed": fixed_hp}


def run(force: bool = False) -> Dict[str, Any]:
    """执行清洗并**幂等**入库（按 entry_id upsert，按 content_hash 去重）。

    ``force=True`` 时清空重建。``force=False`` 的增量路径必须能反复跑：
    同 entry_id 的行只更新字段，绝不裸 INSERT —— 否则叠加 entry_id 唯一索引会撞
    ``UNIQUE constraint failed: antifraud_kb.entry_id``（Vic-2 复现的那次事故）。
    """
    init_db()
    entries, stats = clean_entries(load_raw_entries())

    with SessionLocal() as db:
        if force:
            db.query(AntifraudKB).delete()
            db.flush()

        rows_by_id = {row.entry_id: row for row in db.query(AntifraudKB).all()}
        existing_hashes = {row.content_hash for row in rows_by_id.values()}

        inserted = 0
        updated = 0
        skipped = 0
        for entry in entries:
            current = rows_by_id.get(entry["entry_id"])
            if current is not None:
                # 同一条目：字段有变化就更新（幂等），hash 跟着重算
                changed = False
                for field in ("scene", "category", "risk_level", "scam_script", "counter_strategy", "keywords", "content_hash"):
                    value = entry[field]
                    if getattr(current, field) != value:
                        setattr(current, field, value)
                        changed = True
                if changed:
                    existing_hashes.add(entry["content_hash"])
                    updated += 1
                continue
            if entry["content_hash"] in existing_hashes:
                # 同内容不同 id（历史遗留）：跳过，避免撞 content_hash 唯一索引
                skipped += 1
                continue
            row = AntifraudKB(**entry)
            db.add(row)
            rows_by_id[entry["entry_id"]] = row
            existing_hashes.add(entry["content_hash"])
            inserted += 1
        db.commit()

        stats["inserted"] = inserted
        stats["updated"] = updated
        stats["skipped_existing"] = skipped
        stats["total_in_db"] = db.query(AntifraudKB).count()

    # 无论是否本次入库，都清理历史上「未识别 / 未分类」的脏行
    stats.update(fix_dirty_rows())
    return stats


def main() -> int:
    force = "--force" in sys.argv[1:]
    stats = run(force=force)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
