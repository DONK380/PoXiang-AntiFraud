"""破相 PoXiang · 知识库条目的文本归一化与去重哈希。

采集管线（``scripts/web_harvest_kb.py``）和 ETL（``scripts/clean_and_seed_db.py``）
必须用**同一个函数**算 ``content_hash``：两边口径不一致会让同一篇文章算出两个 hash，
再叠加 ``antifraud_kb.entry_id`` 唯一索引就会撞 IntegrityError（AF-3040~3044 那次事故）。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

_CONTROL = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]")
_SPACE = re.compile(r"[ \t\u3000]+")


def normalize_text(value: Any) -> str:
    """知识库文本的统一归一化：NFKC → 去控制字符 → 压缩空格 → 去首尾空白。

    与 ``clean_and_seed_db.clean_text`` 完全等价，保证「清洗后再算 hash」和
    「原始文本直接算 hash」得到同一个值。
    """
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = _CONTROL.sub("", text)
    text = _SPACE.sub(" ", text)
    return text.strip()


def content_hash(scene: Any, script: Any) -> str:
    """场景 + 话术的 SHA-256（归一化后计算），采集与 ETL 共用这一个口径。"""
    payload = (normalize_text(scene) + "|" + normalize_text(script)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
