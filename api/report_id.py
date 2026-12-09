"""破相 PoXiang · 报告编号的「单一生成口径」。

视频 / 图片 / 蜜罐 / PDF 四条链路必须用同一套规则产编号，否则前端展示、数据库列
与 PDF 页眉会各说各话（历史事实：视频是 uuid12、图片是 ``IMG-``、蜜罐前端自造
``HS-``、PDF 是 4 位且 ``hash()`` 带随机盐不幂等，同一份报告重启后编号会变）。

规则：
- 前缀固定 ``PX-``，日期取 UTC+8（与 PDF 的 ``TZ8`` 一致），后缀 6 位大写十六进制；
- 一次性编号（视频 / 图片 / 蜜罐）用 ``new_report_id()``，随机后缀保证唯一；
- 可复现编号（PDF）用 ``stable_report_id(payload)``，同一份 payload 幂等；
- **不接受前端传入的编号**，一律由后端生成，避免伪造与撞号。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

# 与 modules/mcp/mcp_server.py 的 TZ8 保持一致：报告编号按北京时间切日
TZ8 = timezone(timedelta(hours=8))


def today_tag() -> str:
    """当天日期标签 ``YYYYMMDD``（UTC+8）。"""
    return datetime.now(TZ8).strftime("%Y%m%d")


def new_report_id() -> str:
    """一次性报告编号：``PX-YYYYMMDD-XXXXXX``（6 位大写十六进制随机后缀）。"""
    return "PX-{}-{}".format(today_tag(), uuid.uuid4().hex[:6].upper())


def canonical_json(payload: Any) -> str:
    """稳定序列化：键排序 + 无空格分隔 + 保留中文，保证同 payload 得同一 hash。"""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def stable_report_id(payload: Any) -> str:
    """可复现报告编号（PDF 用）：同一 payload 重复生成得到同一个编号。

    ``payload`` 应是「决定这份报告内容」的字段集合，不要塞时间戳 / 随机数，
    否则幂等失效（PDF 页眉的时间另取 ``detected_at`` 字段，不参与编号哈希）。
    """
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return "PX-{}-{}".format(today_tag(), digest[:6].upper())
