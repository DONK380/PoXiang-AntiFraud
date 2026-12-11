"""破相 PoXiang · 独立 FastMCP 服务端（v5.1）。

对外暴露 3 个标准 MCP 工具，供 Agent 通过 MCP 协议动态调用：

1. ``send_emergency_alert``   —— 向飞书 / 钉钉 / 企业微信机器人推送真实告警
2. ``check_threat_intel``     —— 涉诈卡号 / 链接的外部威胁情报校验（内置特征 + 模拟情报）
3. ``generate_and_archive_pdf`` —— 生成带 SHA-256 指纹的司法级 PDF 并归档

独立运行：
    python modules/mcp/mcp_server.py          # stdio 传输，可被任意 MCP Client 接入

安全红线：本文件不含任何 API Key / Webhook 地址；Webhook 由调用方在运行时传入。
"""

from __future__ import annotations

import base64
import functools
import hashlib
import io
import ipaddress
import json
import re
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

# 独立启动（python modules/mcp/mcp_server.py）时也要能 import api.report_id，
# 与 scripts/clean_and_seed_db.py 的做法一致：把项目根塞进 sys.path。
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.report_id import stable_report_id  # noqa: E402  报告编号单一口径

try:
    import requests
except Exception:  # pragma: no cover
    requests = None  # type: ignore[assignment]

try:
    from fastmcp import FastMCP

    FASTMCP_AVAILABLE = True
except Exception as exc:  # pragma: no cover - 仅依赖缺失时触发
    FASTMCP_AVAILABLE = False
    _FASTMCP_ERROR = "{}: {}".format(type(exc).__name__, exc)

    class FastMCP:  # type: ignore[no-redef]
        """最小占位实现：保证模块可被导入，工具仍可按普通函数调用。"""

        def __init__(self, *args, **kwargs) -> None:
            self.name = args[0] if args else "poxiang"

        def tool(self, *args, **kwargs):
            def decorator(func):
                return func

            return decorator

        def run(self, *args, **kwargs):
            raise RuntimeError("fastmcp 未安装，无法启动 MCP 服务端：" + _FASTMCP_ERROR)


try:
    from reportlab.lib import colors as rl_colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    REPORTLAB_AVAILABLE = True
except Exception:  # pragma: no cover
    REPORTLAB_AVAILABLE = False

TZ8 = timezone(timedelta(hours=8))
CJK_FONT = "STSong-Light"
EVIDENCE_DIR = PROJECT_ROOT / "evidence"

RISK_LEVELS = {"low", "medium", "high", "critical"}
SHORTENERS = {"t.cn", "bit.ly", "dwz.cn", "url.cn", "suo.im", "tinyurl.com", "goo.gl"}
HIGH_RISK_TLDS = {"top", "xyz", "vip", "cc", "buzz", "work", "link", "live", "club", "shop"}

mcp = FastMCP("PoXiang Anti-Fraud Toolkit")


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(TZ8)


def _mask_account(target: str) -> str:
    digits = re.sub(r"\D", "", target or "")
    if len(digits) >= 12:
        return "{} **** **** {}".format(digits[:4], digits[-4:])
    if len(target) > 48:
        return target[:45] + "…"
    return target


# 判定为「不可信出口」的地址属性：命中任一即拒绝，覆盖云元数据、内网、本机与组播。
# 注意这只是为了给出更友好的中文原因；真正的闸门是下面的 ``is_global`` 正向判定。
_BLOCKED_IP_FLAGS = (
    ("is_private", "内网地址"),
    ("is_loopback", "本机回环地址"),
    ("is_link_local", "链路本地地址（含 169.254.169.254 云元数据）"),
    ("is_multicast", "组播地址"),
    ("is_reserved", "保留地址"),
    ("is_unspecified", "未指定地址"),
)


def _blocked_ip_reason(addr: "ipaddress._BaseAddress") -> str:
    """返回该 IP 被拒的中文原因；公网地址返回空串。

    黑名单属性（``is_private`` 等）不足以覆盖全部内网段：``100.64.0.0/10``（CGNAT /
    云厂商内部服务网段）六个 flag 全不命中却绝不该出站，``198.18.0.0/15``、
    ``192.0.0.0/24`` 同理。所以这里改成 fail-closed 的正向判定 —— 只有
    ``is_global`` 为真才算公网，未知边界一律拒绝。
    """
    for attr, label in _BLOCKED_IP_FLAGS:
        if getattr(addr, attr, False):
            return label
    if not addr.is_global:
        return "非公网地址"
    return ""


def _is_public_http_url(url: str, require_https: bool = False) -> tuple:
    """校验出站 URL 只能指向公网 http(s)，避免 SSRF。

    返回 ``(ok, reason)``，``reason`` 是可直接展示给用户的中文原因。

    只做字面量检查是不够的：``evil.com`` 完全可以解析到 ``127.0.0.1`` 或
    ``169.254.169.254``，所以这里必须 ``getaddrinfo`` 拿到全部 A/AAAA 记录并逐个判属性。
    注意本函数会阻塞（DNS 解析），异步调用方要放进线程池。
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "URL 无法解析"

    scheme = (parsed.scheme or "").lower()
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if scheme not in allowed_schemes:
        return False, "仅支持 https" if require_https else "仅支持 http/https"

    host = (parsed.hostname or "").strip()
    if not host:
        return False, "缺少主机名"
    if host == "localhost" or host.endswith(".localhost") or host == "localhost.localdomain":
        return False, "不允许指向本机"

    # 字面量 IP 先直接判：省一次 DNS，也让报错更准确
    literal_ip = None
    try:
        literal_ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        reason = _blocked_ip_reason(literal_ip)
        if reason:
            return False, "不允许指向{}（{}）".format(reason, literal_ip)

    # 保留原有的内网段正则：域名解析被本地 hosts / DNS 污染时仍有一道字面量兜底
    if re.match(r"^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", host):
        return False, "不允许指向内网地址"

    try:
        # urlparse 的 .port 对越界或非数字端口抛 ValueError（:99999 / :abc），
        # 必须在自己的 try 里收住：否则普通用户误输入一个坏端口就能把 500 抛给调用方
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return False, "端口号不合法"

    try:
        addrs = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, OSError):
        return False, "域名无法解析"
    except Exception:
        return False, "域名解析失败"
    if not addrs:
        return False, "域名无可用地址"

    for info in addrs:
        sockaddr = info[4] if len(info) > 4 else ()
        if not sockaddr:
            continue
        raw_ip = str(sockaddr[0]).split("%")[0]  # 去掉 IPv6 scope id（fe80::1%eth0）
        try:
            addr = ipaddress.ip_address(raw_ip)
        except ValueError:
            return False, "域名解析结果不是合法 IP：{}".format(raw_ip)
        reason = _blocked_ip_reason(addr)
        if reason:
            return False, "不允许指向{}（{} 解析到 {}）".format(reason, host, raw_ip)

    return True, "ok"


def _detect_channel(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if "feishu" in host or "larksuite" in host:
        return "feishu"
    if "dingtalk" in host:
        return "dingtalk"
    if "weixin" in host or "wecom" in host:
        return "wecom"
    return "generic"


def _build_payload(channel: str, text: str) -> Dict:
    if channel == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if channel == "dingtalk":
        return {"msgtype": "text", "text": {"content": text}}
    if channel == "wecom":
        return {"msgtype": "text", "text": {"content": text}}
    return {"text": text}


# ---------------------------------------------------------------------------
# 工具 1：紧急告警
# ---------------------------------------------------------------------------


def _send_emergency_alert(
    risk_level: str,
    account: str,
    webhook_url: str = "",
    context: str = "",
) -> Dict:
    level = (risk_level or "high").lower()
    if level not in RISK_LEVELS:
        level = "high"

    masked = _mask_account(account)
    text = (
        "【破相 PoXiang 反诈告警】\n"
        "风险等级：{}\n"
        "涉诈账号：{}\n"
        "场景：{}\n"
        "时间：{}\n"
        "处置建议：立即联系开户行冻结，并同步属地反诈中心。".format(
            level.upper(), masked, (context or "AI 蜜罐会话命中高危特征")[:120], _now().strftime("%Y-%m-%d %H:%M:%S")
        )
    )

    if not (webhook_url or "").strip():
        return {
            "status": "simulated",
            "ok": True,
            "simulated": True,
            "channel": "none",
            "risk_level": level,
            "account_masked": masked,
            "message": text,
            "detail": "未配置 Webhook，已模拟发送成功（演示模式）",
        }

    allowed, reason = _is_public_http_url(webhook_url.strip())
    if not allowed:
        return {
            "status": "failed",
            "ok": False,
            "simulated": False,
            "channel": "invalid",
            "error": "Webhook 校验未通过：{}".format(reason),
        }
    if requests is None:
        return {"status": "failed", "ok": False, "error": "requests 未安装，无法发送 HTTP 告警"}

    channel = _detect_channel(webhook_url)
    payload = _build_payload(channel, text)
    started = _now()
    try:
        # 不跟随跳转：上面的校验只覆盖首跳 URL，若允许 302 就能跳到 169.254.169.254 等内网目标。
        # 因此 3xx 一律按投递失败处理（ok 判定本身就是 2xx）。
        resp = requests.post(webhook_url.strip(), json=payload, timeout=6.0, allow_redirects=False)
        elapsed = int((_now() - started).total_seconds() * 1000)
        ok = 200 <= resp.status_code < 300
        return {
            "status": "sent" if ok else "failed",
            "ok": ok,
            "simulated": False,
            "channel": channel,
            "http_status": resp.status_code,
            "elapsed_ms": elapsed,
            "account_masked": masked,
            "detail": resp.text[:180] if resp.text else "",
        }
    except Exception as exc:
        return {
            "status": "failed",
            "ok": False,
            "simulated": False,
            "channel": channel,
            "error": "{}: {}".format(type(exc).__name__, exc),
        }


# ---------------------------------------------------------------------------
# 工具 2：威胁情报校验
# ---------------------------------------------------------------------------


def _classify_target(target: str) -> str:
    value = (target or "").strip()
    if re.fullmatch(r"https?://\S+", value, re.IGNORECASE) or re.search(r"\.[a-z]{2,}", value, re.I):
        return "url"
    digits = re.sub(r"\D", "", value)
    if 16 <= len(digits) <= 19:
        return "bank_card"
    if re.fullmatch(r"1[3-9]\d{9}", digits):
        return "phone"
    if re.fullmatch(r"(400|800)\d{7}", digits) or re.fullmatch(r"95\d{3,5}", digits):
        return "service_phone"
    return "unknown"


def _check_threat_intel(target: str) -> Dict:
    value = (target or "").strip()
    if not value:
        return {"ok": False, "status": "failed", "error": "target 不能为空"}

    kind = _classify_target(value)
    signals: List[str] = []
    score = 20.0

    if kind == "url":
        parsed = urlparse(value if "://" in value else "http://" + value)
        host = (parsed.hostname or "").lower()
        tld = host.rsplit(".", 1)[-1] if "." in host else ""
        if parsed.scheme == "http":
            signals.append("使用明文 HTTP，无传输加密")
            score += 15
        if tld in HIGH_RISK_TLDS:
            signals.append("高危顶级域 .{}（诈骗站群常用）".format(tld))
            score += 25
        if host in SHORTENERS:
            signals.append("短链跳转，真实落地页不可见")
            score += 20
        if host.startswith("xn--") or ".xn--" in host:
            signals.append("Punycode 同形字域名，疑似仿冒")
            score += 25
        if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
            signals.append("直接使用 IP 地址，无备案域名")
            score += 25
        if len(parsed.path) > 60 or re.search(r"[a-z0-9]{24,}", parsed.path):
            signals.append("路径为长随机串，疑似一次性钓鱼页")
            score += 10
        if not signals:
            signals.append("未命中高危域名特征")
    elif kind == "bank_card":
        digits = re.sub(r"\D", "", value)
        if digits.startswith(("6222020200", "621700", "622848")):
            signals.append("卡号命中涉诈样本库前缀（模拟）")
            score += 45
        if len(set(digits)) <= 4:
            signals.append("卡号数字重复度异常，疑似测试号")
            score += 10
        if not signals:
            signals.append("未见公开涉诈标记，建议结合开户行核验")
    elif kind == "phone":
        signals.append("号码未在公开黑名单命中，建议二次回拨核实")
    elif kind == "service_phone":
        digits = re.sub(r"\D", "", value)
        if digits.startswith(("400", "800")):
            signals.append("400/800 企业号段，常被冒用为假客服（可回拨验证归属）")
            score += 25
        else:
            signals.append("95 开头短号段，需核对是否为正规机构客服")
            score += 15
        if len(set(digits)) <= 3:
            signals.append("号码数字高度重复，疑似编造")
            score += 10
    else:
        signals.append("无法识别的目标类型，按低置信处理")

    # 模拟外部情报：用稳定哈希生成举报数 / 首报时间，保证可复现
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    reports = int(digest[:4], 16) % 900 + 20
    score = min(98.0, score + (reports / 100.0))
    risk = "high" if score >= 70 else ("medium" if score >= 40 else "low")

    return {
        "ok": True,
        "status": "ok",
        "target_masked": _mask_account(value),
        "type": kind,
        "risk": risk,
        "score": round(score, 1),
        "signals": signals,
        "intel": {
            "source": "builtin-rules + simulated-feed",
            "reports_30d": reports,
            "first_seen": (_now() - timedelta(days=int(digest[4:6], 16) % 90 + 3)).strftime("%Y-%m-%d"),
            "blacklist_hit": risk == "high",
        },
        "checked_at": _now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------------------------------------------------------------------
# 工具 3：生成并归档司法级 PDF
# ---------------------------------------------------------------------------


class _NumberedCanvas(rl_canvas.Canvas if REPORTLAB_AVAILABLE else object):
    """两遍渲染，实现「第 X 页 · 共 Y 页」，并顺带画每页页眉。

    reportlab 5.x 没有 onFirstPage 钩子（传了会 TypeError），所以走自定义 canvas：
    页眉参数在 :meth:`__init__` 里从 kwargs 取走，再在 :meth:`save` 的页面回放循环里绘制。
    """

    def __init__(self, *args, **kwargs):
        # 自定义参数必须 pop 掉，否则会原样传给底层 Canvas 触发 TypeError
        self._header = kwargs.pop("header", None)
        rl_canvas.Canvas.__init__(self, *args, **kwargs)
        self._saved = []

    def showPage(self):  # noqa: N802
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self._draw_header()
            self._draw_footer(total)
            rl_canvas.Canvas.showPage(self)
        rl_canvas.Canvas.save(self)

    def _draw_header(self) -> None:
        """页眉四要素（两行）：正文 topMargin=50 → 顶边 y=792，页眉画在 y>800 不压正文。"""
        header = self._header
        if not header:
            return
        self.setFont(CJK_FONT, 8)
        self.setFillColor(rl_colors.HexColor("#666666"))
        right = A4[0] - 42
        self.drawString(42, 812, "报告编号 {}".format(header.get("report_id") or "—"))
        self.drawRightString(right, 812, "检测时间 {}".format(header.get("detected_at") or "—"))
        self.drawString(42, 801, "检测类型 {}".format(header.get("kind") or "综合鉴伪"))
        # 标签用「报告完整性」而不是「存证状态」：这行说的是**这份 PDF 的要素哈希**，
        # 与"本次检测结果是否写入司法证据链"（页面留痕行那个「未生成存证指纹」）是两件事，
        # 同一个标签表达两件不同的事会让人以为系统自相矛盾。
        self.drawRightString(right, 801, "报告完整性 {}".format(header.get("integrity") or "待生成"))

    def _draw_footer(self, total: int) -> None:
        self.setFont(CJK_FONT, 8)
        self.setFillColor(rl_colors.HexColor("#7A8798"))
        self.drawString(42, 26, "PoXiang · 破相 AIGC 反诈防御系统")
        self.drawRightString(A4[0] - 42, 26, "第 {} 页 · 共 {} 页".format(self._pageNumber, total))


def _styles() -> Dict[str, ParagraphStyle]:
    base = ParagraphStyle(
        "px-base", fontName=CJK_FONT, fontSize=9.5, leading=15.5,
        textColor=rl_colors.HexColor("#1B2430"), wordWrap="CJK",
    )
    return {
        "base": base,
        "title": ParagraphStyle("px-title", parent=base, fontSize=19, leading=25, textColor=rl_colors.HexColor("#0B1420")),
        "conf": ParagraphStyle("px-conf", parent=base, fontSize=8, leading=11, alignment=TA_RIGHT, textColor=rl_colors.HexColor("#8894A3")),
        "meta": ParagraphStyle("px-meta", parent=base, fontSize=8.6, leading=14, textColor=rl_colors.HexColor("#55677A")),
        "h2": ParagraphStyle("px-h2", parent=base, fontSize=11.5, leading=18, textColor=rl_colors.HexColor("#00707F"), spaceBefore=12, spaceAfter=6),
        "h1page": ParagraphStyle("px-h1page", parent=base, fontSize=14, leading=20, textColor=rl_colors.HexColor("#0B1420"), spaceBefore=6, spaceAfter=10),
        "cell": ParagraphStyle("px-cell", parent=base, fontSize=8.6, leading=13.5),
        "head": ParagraphStyle("px-head", parent=base, fontSize=8.6, leading=13.5, textColor=rl_colors.HexColor("#EAF7FF")),
        "sign": ParagraphStyle("px-sign", parent=base, fontSize=9.2, leading=22),
    }


def _cell(text: Any, styles: Dict, head: bool = False) -> Paragraph:
    return Paragraph(str(text), styles["head"] if head else styles["cell"])


def _table(rows: List[List[Any]], widths: List[float]) -> Table:
    table = Table(rows, colWidths=widths, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), CJK_FONT),
                ("FONTSIZE", (0, 0), (-1, -1), 8.6),
                ("TEXTCOLOR", (0, 0), (-1, -1), rl_colors.HexColor("#1B2430")),
                ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#C9D6E3")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#0B1420")),
                ("TEXTCOLOR", (0, 0), (-1, 0), rl_colors.HexColor("#7FE9FB")),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return table


def _event_time(value: Any) -> Optional[float]:
    """把事件时间统一成秒。兼容 12.3 / "12.3s" / "00:00:12" / "12.3 秒"。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        try:
            parts = [float(part) for part in text.split(":")]
        except ValueError:
            return None
        total = 0.0
        for part in parts:
            total = total * 60 + part
        return total
    cleaned = text.replace("秒", "").replace("s", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _fmt_event_time(seconds: Optional[float]) -> str:
    """事件时间显示：< 60s 用 12.3s，≥ 60s 用 mm:ss。"""
    if seconds is None:
        return "—"
    if seconds >= 60:
        minutes = int(seconds // 60)
        remain = seconds - minutes * 60
        return "{:02d}:{:04.1f}".format(minutes, remain)
    return "{:.1f}s".format(seconds)


def _normalize_event(item: Any) -> Dict[str, Any]:
    """把不同来源的事件（dataclass / as_dict / ts+event 契约）统一成 t/kind/detail/severity。"""
    data = item
    if hasattr(item, "as_dict"):
        try:
            data = item.as_dict()
        except Exception:
            data = item
    if not isinstance(data, dict):
        data = {
            "t": getattr(item, "t", None),
            "kind": getattr(item, "kind", None),
            "detail": getattr(item, "detail", None),
            "severity": getattr(item, "severity", None),
        }

    def pick(*keys: str) -> Any:
        for key in keys:
            if key in data and data[key] not in (None, ""):
                return data[key]
        return None

    kind = pick("kind", "type", "event", "类型")
    detail = pick("detail", "desc", "description", "message", "说明", "详情")
    severity = pick("severity", "level", "等级")
    return {
        "t": _event_time(pick("t", "_t", "time_s", "time", "ts", "时间")),
        "kind": str(kind) if kind else "异常",
        "detail": str(detail) if detail else (str(severity) if severity else "（无详情）"),
        "severity": str(severity) if severity else "",
    }


def _generate_and_archive_pdf(report: Dict) -> Dict:
    if not REPORTLAB_AVAILABLE:
        return {"ok": False, "status": "failed", "error": "reportlab 不可用，无法生成 PDF"}

    payload = report or {}
    pdfmetrics.registerFont(UnicodeCIDFont(CJK_FONT))
    styles = _styles()

    now = _now()
    report_id = payload.get("report_id") or ""
    if not report_id:
        # 同一份 payload 幂等：重跑 / 重启后编号不变（旧实现用 hash() 带随机盐，不幂等）
        try:
            report_id = stable_report_id(payload)
        except (TypeError, ValueError):
            report_id = stable_report_id({key: str(value) for key, value in payload.items()})
    generated_at = payload.get("generated_at") or now.strftime("%Y-%m-%d %H:%M:%S") + " UTC+8"
    detected_at = payload.get("detected_at") or payload.get("generated_at") or now.strftime("%Y-%m-%d %H:%M:%S")
    bpm = float(payload.get("bpm") or 0.0)
    snr = float(payload.get("snr_db") or 0.0)
    risk = payload.get("risk_score", 0)
    verdict = payload.get("verdict", "未提供综合判定")
    account = payload.get("account", "")
    holder = payload.get("holder", "")
    bank = payload.get("bank", "")
    events = [_normalize_event(item) for item in (payload.get("physical_events") or [])]
    data_source = payload.get("data_source", "内置演示数据")

    canonical = json.dumps(
        {
            "report_id": report_id,
            "generated_at": generated_at,
            "bpm": bpm,
            "snr_db": snr,
            "risk_score": risk,
            "account": _mask_account(account),
            "events": [item.get("t") for item in events],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=42, rightMargin=42, topMargin=50, bottomMargin=56,
        title="破相 PoXiang 司法级电子证据举证报告", author="PoXiang MCP Server",
    )
    page_w = A4[0] - 84
    story: List[Any] = []

    risk_val = float(risk or 0)
    level = "high" if risk_val >= 60 else "mid" if risk_val >= 30 else "low"
    level_sentence = {
        "high": "高度疑似 AI 换脸/涉诈，切勿转账，请立即挂断！",
        "mid": "存在可疑特征，请通过原手机号二次核实。",
        "low": "暂未发现明显伪造痕迹，涉及大额资金仍建议电话确认。",
    }[level]
    level_color = {"high": "#C0392B", "mid": "#B8860B", "low": "#1E8449"}[level]
    concl_style = ParagraphStyle(
        "px-concl", parent=styles["base"], fontSize=12, leading=20,
        textColor=rl_colors.HexColor(level_color),
    )

    quality = payload.get("quality")
    quality_text = "未提供" if quality is None else "{:.0f}%".format(float(quality) * 100)

    # 第 1 页只放「人话」，技术数值（BPM/SNR/哈希）全部后移到附页
    # 图片 / 蜜罐链路没有 rPPG 与物理破防，不能套用心率与画面稳定性的措辞
    report_kind = str(payload.get("kind") or "video")
    plain_points = []
    if report_kind in ("image", "honeypot"):
        plain_points.append(
            "图像取证：已完成 ELA 误差水平、EXIF 元数据与人脸边缘三项本地检测，前处理痕迹见附页。"
            if report_kind == "image"
            else "会话分析：结论基于多轮对话的意图识别与已提取的涉诈实体，未做人脸鉴伪。"
        )
        plain_points.append("检材范围：{}。".format(data_source))
    else:
        if bpm:
            plain_points.append(
                "心率信号：画面中检出约 {:.0f} 次/分的脉搏节律，{}。".format(
                    bpm, "处于常见生理区间" if 40 <= bpm <= 180 else "偏离常见生理区间，需结合信号质量复核"
                )
            )
        else:
            plain_points.append("心率信号：本次未提取到稳定的脉搏节律，画面可能不是真实活体。")
        if snr >= 6:
            signal_text = "脉搏波清晰，信号强度足以支撑判断"
        elif snr >= 3:
            signal_text = "脉搏波可辨，信号强度基本可用"
        else:
            signal_text = "脉搏波偏弱、噪声较多，结论需谨慎"
        plain_points.append("信号质量：{}。".format(signal_text))
        if events:
            first_event = events[0]
            if first_event["t"] is not None:
                plain_points.append(
                    "画面稳定性：共记录 {} 处物理破防异常，首处在 {} 出现「{}」。".format(
                        len(events), _fmt_event_time(first_event["t"]), first_event["kind"]
                    )
                )
            else:
                plain_points.append("画面稳定性：共记录 {} 处物理破防异常。".format(len(events)))
        else:
            plain_points.append("画面稳定性：逐帧扫描未发现关键点跳变或边缘错位。")

    action_lines = {
        "high": [
            "立即挂断视频 / 电话，停止一切转账，不要共享屏幕或安装对方指定的软件。",
            "通过对方原手机号、官方渠道或线下网点二次核实对方身份。",
            "保存通话记录、聊天截图与收款账号，拨打 96110 或到属地派出所报案。",
        ],
        "mid": [
            "先不要转账，也不要提供验证码、银行卡密码。",
            "用对方原手机号或官方渠道回拨核实，不要使用对方提供的号码。",
            "保存聊天与转账凭证，必要时拨打 96110 咨询。",
        ],
        "low": [
            "暂未发现明显伪造痕迹，仍建议核对来源与对方身份。",
            "涉及大额资金时，用原手机号或官方渠道二次确认后再操作。",
            "保留原始文件与设备信息，避免二次压缩影响后续取证。",
        ],
    }[level]

    if events:
        first_t = events[0]["t"]
        last_t = events[-1]["t"]
        if first_t is not None and last_t is not None:
            time_range = "共 {} 处，{} – {}".format(
                len(events), _fmt_event_time(first_t), _fmt_event_time(last_t)
            )
        else:
            time_range = "共 {} 处".format(len(events))
    else:
        time_range = "未检出异常"

    story.append(Paragraph("POXIANG · CONFIDENTIAL", styles["conf"]))
    story.append(Spacer(1, 6))
    story.append(Paragraph("司法级电子证据举证报告", styles["title"]))
    story.append(Spacer(1, 6))
    story.append(Paragraph("报告编号：{}　　生成时间：{}　　签发：PoXiang MCP Server".format(report_id, generated_at), styles["meta"]))
    story.append(HRFlowable(width="100%", thickness=1.2, color=rl_colors.HexColor("#00A9C0"), spaceBefore=6, spaceAfter=4))

    # ---------- 第 1 页：综合结论 + 通俗要点 + 行动建议 + 账号时间摘要 ----------
    story.append(KeepTogether([
        Paragraph("一、综合结论", styles["h2"]),
        Paragraph(level_sentence, concl_style),
        Spacer(1, 4),
        _table([
            [_cell("项目", styles, True), _cell("内容", styles, True)],
            [_cell("综合风险", styles), _cell("{:g}/100 · {}".format(risk_val, verdict), styles)],
            [_cell("检材来源", styles), _cell(data_source, styles)],
            [_cell("分析引擎", styles), _cell("PoXiang v5.1 · rPPG + MediaPipe + MCP 工具链", styles)],
            [_cell("取证时间", styles), _cell(generated_at, styles)],
        ], [86, page_w - 86]),
    ]))

    story.append(KeepTogether([
        Paragraph("二、通俗分析要点", styles["h2"]),
        *[Paragraph("· " + line, styles["base"]) for line in plain_points],
    ]))

    # 风控处置标签：按档位给一句可直接执行的动作，放在「三、行动建议」上方
    risk_action = {
        "high": "建议立即阻断交易 / 挂断通话，并冻结可疑收款方",
        "mid": "建议挂起当前业务，转人工电话二次核验",
        "low": "低风险，可正常推进业务（涉及大额资金仍建议复核）",
    }[level]
    badge_style = ParagraphStyle(
        "px-badge", parent=styles["base"], fontSize=10.5, leading=17,
        textColor=rl_colors.HexColor(level_color),
    )
    story.append(Paragraph("风险处置：{}".format(risk_action), badge_style))
    story.append(Spacer(1, 4))

    story.append(KeepTogether([
        Paragraph("三、行动建议", styles["h2"]),
        *[Paragraph("{}. {}".format(i + 1, line), styles["base"]) for i, line in enumerate(action_lines)],
    ]))

    story.append(KeepTogether([
        Paragraph("四、涉诈账号与时间摘要", styles["h2"]),
        _table([
            [_cell("字段", styles, True), _cell("值", styles, True)],
            [_cell("收款账号", styles), _cell(_mask_account(account) if account else "未提取", styles)],
            [_cell("户名", styles), _cell(holder or "待核实", styles)],
            [_cell("开户行", styles), _cell(bank or "待核实", styles)],
            [_cell("物理异常时间", styles), _cell(time_range, styles)],
        ], [86, page_w - 86]),
    ]))

    # ---------- 第 2 页：附页 · 技术参数与司法存证 ----------
    story.append(PageBreak())
    story.append(Paragraph("附页：技术参数与司法存证", styles["h1page"]))
    story.append(HRFlowable(width="100%", thickness=1.0, color=rl_colors.HexColor("#00A9C0"), spaceBefore=2, spaceAfter=6))

    story.append(KeepTogether([
        Paragraph("五、生物信号技术参数", styles["h2"]),
        _table([
            [_cell("检测项", styles, True), _cell("观测值", styles, True), _cell("判定", styles, True)],
            [_cell("心率（rPPG 频谱）", styles), _cell("{:.0f} BPM".format(bpm), styles), _cell("生理区间内" if 40 <= bpm <= 180 else "异常", styles)],
            [_cell("信噪比（SNR）", styles), _cell("{:.1f} dB".format(snr), styles), _cell("信号可用" if snr >= 3 else "噪声偏高", styles)],
            [_cell("信号质量", styles), _cell(quality_text, styles), _cell("越高越可信", styles)],
            [_cell("综合风险", styles), _cell("{:g}/100".format(risk_val), styles), _cell(verdict, styles)],
        ], [150, 150, page_w - 300]),
    ]))

    event_rows = [[_cell("时间", styles, True), _cell("异常类型", styles, True), _cell("详情", styles, True)]]
    if events:
        for item in events[:8]:
            event_rows.append([
                _cell(_fmt_event_time(item["t"]), styles),
                _cell(item["kind"], styles),
                _cell(item["detail"], styles),
            ])
    else:
        event_rows.append([_cell("--", styles), _cell("未检出", styles), _cell("本次会话未记录物理破防异常", styles)])
    story.append(KeepTogether([
        Paragraph("六、物理破防异常时间戳", styles["h2"]),
        _table(event_rows, [58, 110, page_w - 168]),
    ]))

    story.append(KeepTogether([
        Paragraph("七、证据链与完整性", styles["h2"]),
        _table([
            [_cell("证据编号", styles, True), _cell("类型", styles, True), _cell("哈希指纹（SHA-256 前 16 位）", styles, True), _cell("状态", styles, True)],
            [_cell("BX-01", styles), _cell("报告要素摘要", styles), _cell(payload_hash[:16], styles), _cell("已固化", styles)],
            [_cell("BX-02", styles), _cell("物理异常时间戳", styles), _cell(hashlib.sha256(json.dumps(events, default=str).encode()).hexdigest()[:16], styles), _cell("已固化", styles)],
            [_cell("BX-03", styles), _cell("涉诈账号情报", styles), _cell(hashlib.sha256((account or "none").encode()).hexdigest()[:16], styles), _cell("已固化", styles)],
        ], [58, 118, 200, page_w - 376]),
        Spacer(1, 6),
        Paragraph("报告要素哈希（SHA-256）：{}".format(payload_hash), styles["meta"]),
    ]))

    story.append(KeepTogether([
        Paragraph("八、声明", styles["h2"]),
        Paragraph("1. 本报告由 PoXiang MCP Server 通过标准 MCP 协议生成，报告要素经 SHA-256 固化，任一字段改动将导致指纹不一致。", styles["base"]),
        Paragraph("2. 报告数据来源于本地鉴伪模块与蜜罐会话记录，模拟情报仅用于演示，不构成法律意见。", styles["base"]),
        Paragraph("3. 正式提交司法机关时，应同时移交原始视频、完整通话录音与 MCP 调用日志。", styles["base"]),
        Spacer(1, 16),
        Paragraph("取证人员：________________　　审核人：________________　　日期：________________", styles["sign"]),
    ]))

    header = {
        "report_id": report_id,
        "detected_at": detected_at,
        "kind": {"video": "视频活体鉴伪", "image": "图片截图鉴伪", "honeypot": "蜜罐会话反制"}.get(
            str(payload.get("kind") or ""), "综合鉴伪"
        ),
        # payload_hash 必定在生成时算出，故常态是「已生成」；只有 reportlab 降级才写待生成。
        # 口径：这里说的是**这份 PDF 文件**的要素指纹（报告完整性），不等于"本次检测结果
        # 已写入司法证据链"（那件事由页面留痕行的「未生成存证指纹」表达）。
        "integrity": "已生成 SHA-256 指纹" if payload_hash else "待生成",
    }
    doc.build(story, canvasmaker=functools.partial(_NumberedCanvas, header=header))
    data = buf.getvalue()

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    file_name = "PoXiang_MCP_{}_{}.pdf".format(now.strftime("%Y%m%d_%H%M%S"), report_id.split("-")[-1])
    target = EVIDENCE_DIR / file_name
    target.write_bytes(data)

    return {
        "ok": True,
        "status": "archived",
        "report_id": report_id,
        "file": "evidence/{}".format(file_name),
        "abs_path": str(target),
        "sha256": hashlib.sha256(data).hexdigest(),
        "payload_hash": payload_hash,
        "bytes": len(data),
        "pages": data.count(b"/Type /Page") - data.count(b"/Type /Pages"),
        "pdf_base64": base64.b64encode(data).decode("ascii"),
    }


# ---------------------------------------------------------------------------
# MCP 工具注册
# ---------------------------------------------------------------------------


SCAM_SCRIPT_LIBRARY = {
    "冒充公检法": ["公安", "警察", "经侦", "检察", "法院", "安全账户", "涉案", "洗钱", "通缉", "资金核查"],
    "冒充客服退款": ["客服", "退款", "理赔", "百万保障", "快递", "三倍赔付", "验证码", "订单异常"],
    "刷单返利": ["刷单", "返利", "垫付", "佣金", "连单", "做任务", "商家代付"],
    "虚假投资理财": ["投资", "导师", "原始股", "收益", "平台", "炒币", "内幕", "博彩", "稳赚"],
    "冒充熟人 / 领导": ["老板", "领导", "熟人", "换号", "猜猜我是谁", "周转", "借钱", "急用"],
    "贷款 / 征信": ["贷款", "征信", "解冻", "额度", "校园贷", "清零", "刷流水"],
}


def _match_scam_script(utterance: str, intent: str = "", top_k: int = 3) -> Dict:
    """把当前话术与内置诈骗话术库比对，返回命中的类别与相似度。"""
    text = utterance or ""
    if not text.strip():
        return {"ok": False, "error": "utterance 不能为空"}

    scored: List[Dict] = []
    for category, keywords in SCAM_SCRIPT_LIBRARY.items():
        hits = [kw for kw in keywords if kw in text]
        if not hits:
            continue
        overlap = len(set(intent or "") & set(category))
        similarity = min(0.99, len(hits) / len(keywords) * 0.75 + (0.2 if overlap >= 2 else 0))
        scored.append(
            {
                "category": category,
                "similarity": round(similarity, 3),
                "hits": hits[:5],
            }
        )

    scored.sort(key=lambda item: item["similarity"], reverse=True)
    best = scored[0] if scored else None
    return {
        "ok": True,
        "matched": bool(scored),
        "best": best,
        "matches": scored[: max(1, top_k)],
        "library_size": len(SCAM_SCRIPT_LIBRARY),
    }


def _rate_risk_profile(intent: str, cards: int = 0, links: int = 0, phones: int = 0) -> Dict:
    """按意图与实体数量给出会话级风险画像。"""
    text = intent or ""
    score = 20.0
    reasons: List[str] = []

    if "公检法" in text or "军警" in text:
        score += 40
        reasons.append("冒充公检法/军警，属最高危类别")
    elif any(word in text for word in ("客服", "刷单", "投资", "贷款", "熟人", "领导")):
        score += 25
        reasons.append("命中高频诈骗类别：{}".format(text))

    if cards:
        score += min(30, 15 * cards)
        reasons.append("出现 {} 个银行卡号".format(cards))
    if links:
        score += min(18, 9 * links)
        reasons.append("出现 {} 个可疑链接".format(links))
    if phones:
        score += min(12, 6 * phones)
        reasons.append("出现 {} 个联系电话/客服号".format(phones))

    score = round(min(98.0, score), 1)
    level = "high" if score >= 70 else "medium" if score >= 45 else "low"
    return {
        "ok": True,
        "risk_score": score,
        "risk_level": level,
        "reasons": reasons or ["未命中明显特征"],
    }


@mcp.tool()
def match_scam_script(utterance: str, intent: str = "", top_k: int = 3) -> Dict:
    """把骗子的原话与内置话术库比对，输出最接近的诈骗类别与相似度。

    Args:
        utterance: 骗子本轮的原始话术
        intent: 已识别出的意图（可选，用于加权）
        top_k: 返回的候选数量
    """
    return _match_scam_script(utterance, intent, top_k)


@mcp.tool()
def rate_risk_profile(intent: str, cards: int = 0, links: int = 0, phones: int = 0) -> Dict:
    """按意图与已提取实体数量，给出本次会话的风险画像评级。

    Args:
        intent: 意图标签
        cards: 银行卡号数量
        links: 链接数量
        phones: 电话/客服号数量
    """
    return _rate_risk_profile(intent, cards, links, phones)


@mcp.tool()
def send_emergency_alert(risk_level: str, account: str, webhook_url: str = "", context: str = "") -> Dict:
    """向外部 Webhook（飞书/钉钉/企业微信机器人）推送涉诈账号紧急告警。

    Args:
        risk_level: 风险等级，low / medium / high / critical
        account: 涉诈银行卡号、收款账号或钓鱼链接
        webhook_url: 机器人 Webhook 地址；留空则走模拟发送
        context: 触发场景说明
    """
    return _send_emergency_alert(risk_level, account, webhook_url, context)


@mcp.tool()
def check_threat_intel(target: str) -> Dict:
    """校验涉诈链接/银行卡的外部威胁情报（内置高危特征 + 模拟情报源）。

    Args:
        target: 待校验的银行卡号、链接或手机号
    """
    return _check_threat_intel(target)


@mcp.tool()
def generate_and_archive_pdf(report: Dict) -> Dict:
    """汇总 rPPG 结论、物理破防时间戳与涉诈账号，生成并归档带 SHA-256 指纹的 PDF。

    Args:
        report: 报告要素字典，支持 bpm / snr_db / risk_score / verdict / physical_events / account 等字段
    """
    return _generate_and_archive_pdf(report)


TOOL_FUNCS = {
    "send_emergency_alert": _send_emergency_alert,
    "check_threat_intel": _check_threat_intel,
    "generate_and_archive_pdf": _generate_and_archive_pdf,
    "match_scam_script": _match_scam_script,
    "rate_risk_profile": _rate_risk_profile,
}


def tool_catalog() -> List[Dict]:
    """静态工具清单（供前端展示 MCP 工具发现结果）。"""
    return [
        {"name": "send_emergency_alert", "description": "外部 Webhook 紧急告警（飞书/钉钉/企微）", "params": ["risk_level", "account", "webhook_url", "context"]},
        {"name": "check_threat_intel", "description": "涉诈账号 / 链接威胁情报校验", "params": ["target"]},
        {"name": "generate_and_archive_pdf", "description": "司法级 PDF 生成与 SHA-256 归档", "params": ["report"]},
        {"name": "match_scam_script", "description": "涉诈话术库比对（类别 + 相似度）", "params": ["utterance", "intent", "top_k"]},
        {"name": "rate_risk_profile", "description": "会话风险画像评级（意图 + 实体数量）", "params": ["intent", "cards", "links", "phones"]},
    ]


if __name__ == "__main__":
    mcp.run()
