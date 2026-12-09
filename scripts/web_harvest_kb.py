"""破相 PoXiang · 联网采集最新反诈案例（供 API 与 GitHub Actions 共用）。

流程：
1. 抓取：按 ``SOURCE_CHAIN`` 顺序从公开源取**真实**新闻条目
   （Bing 新闻 RSS / 中国新闻网法治 RSS / 12321 举报中心预警）。
   RSS 统一用 ``feedparser`` 解析（按 XML 声明处理编码，比自写正则稳），
   命中案例过滤的前几条再用 ``trafilatura`` 抓原文正文替代 200 字摘要。
   每条都带真实链接与来源；一个都没抓到就返回 0 条，绝不用模板补齐。
2. 关键词轮询：不显式传 query 时从 ``QUERY_POOL`` 取相邻两个关键词，
   轮次索引持久化到 ``data/harvest_state.json``，反复跑不会一直搜同一个词。
3. 结构化：有 OPENAI_API_KEY 且开启 --use-llm 时用大模型提炼；
   否则走规则引擎（分类关键词匹配 + 风险判定 + 反制模板）。
4. 去重入库：复用 content_hash 唯一逻辑写入 JSON 与数据库，并热更新 RAG 内存索引。

CLI：
    python scripts/web_harvest_kb.py --query "AI换脸 视频诈骗" --limit 8 --write-json
    python scripts/web_harvest_kb.py --limit 10 --write-json     # 走关键词轮询
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, parse_qsl, urlencode, urljoin, urlparse, urlunparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

logger = logging.getLogger(__name__)

try:  # 与 ETL（clean_and_seed_db）共用同一个归一化 + hash 口径
    from api.kb_hash import content_hash as _kb_content_hash
except Exception:  # pragma: no cover - 仅当 api 包不可导入时退回本地实现
    _kb_content_hash = None

try:  # RSS 解析：缺失时降级为「不解析 RSS」，但不能让整个脚本 import 失败
    import feedparser
except Exception:  # pragma: no cover - 依赖已写进 requirements.txt
    feedparser = None

try:  # 正文抽取：fetch_url 内部走 urllib3，不读我们自己的 httpx 代理配置
    import trafilatura
except Exception:  # pragma: no cover - 依赖已写进 requirements.txt
    trafilatura = None

KB_JSON = PROJECT_ROOT / "data" / "antifraud_kb.json"
DEFAULT_QUERY = "电信网络诈骗 案例 警方"

# 关键词轮询池：泛 query 反复搜同一批结果会导致「新增 0 条」，按轮次换词
QUERY_POOL = [
    # 实测 Bing 新闻对「AI换脸 诈骗」返回空 feed，「AI换脸 诈骗 警情」有 11 条
    "AI换脸 诈骗 警情",
    "冒充公检法 案例",
    "刷单返利 警情",
    "屏幕共享 诈骗",
    "杀猪盘 案例",
    "冒充客服 诈骗",
]
QUERIES_PER_RUN = 2  # 每轮取相邻两个关键词，兼顾覆盖面与耗时

# 轮次状态（跨进程持久化，供 CLI / CI / 定时任务共用）
HARVEST_STATE_JSON = PROJECT_ROOT / "data" / "harvest_state.json"

# 正文抓取：只对通过案例过滤的前 N 条抓全文，并给整次 harvest 设总时限
ARTICLE_MAX_DOCS = 5
ARTICLE_TIMEOUT_S = 10
ARTICLE_BUDGET_S = 20.0

# 12321 预警：列表页只有标题，正文必须再打详情页；抽不到正文（【图解】类）就跳过该条
WARN_12321_BUDGET_S = 20.0
WARN_12321_MAX_PAGES = 10  # 只翻最前面几篇详情页：列表页条目常有重复/图解稿，全翻太慢
MIN_BODY_LEN = 100  # 短于这个长度视为「没有正文」，宁可丢弃也不拿标题凑条目

# 纯图片/视频稿：正文是图或播放器，详情页的 div.textCon 是空的，打请求纯属浪费。
# 标题命中这些词就直接跳过，不占详情页次数、也不占抓取时限。
# 注意「视频」是宽词：文字稿标题里也常有「视频诈骗/视频通话」，只收明确的视频稿标记。
WARN_12321_VISUAL_HINTS = ("【图解】", "图解", "【视频】", "视频：", "微视频", "图集")

# 正文已经够长（详情页全文）就不要再抓一遍：既省一次请求，也避免走代理空等超时。
ENOUGH_BODY_LEN = 800

# 正义网·法治频道：固定 URL 的备用源，Bing 抽风时补量。
# 实测列表 10 条/页，前三页去重 24 条、反诈相关约 37.5%，正文 2000+ 字深度稿。
# 该站直连比走代理快一个数量级（1324ms → 285ms）且走代理会 read timeout，
# 所以它的请求走 _get_direct（trust_env=False），不复用 _get() 的代理分支。
JCRB_FZ = "https://www.jcrb.com/fz/"
JCRB_MAX_PAGES = 3  # 列表页翻页深度（1 个主列表 + index_1/index_2）
JCRB_DETAIL_MAX = 8  # 单次最多抓几篇详情页正文，防止异常情况下打爆站点
JCRB_TIMEOUT_S = 8.0
JCRB_BUDGET_S = 25.0
# 列表条目链接形如 ./202612/t20261208_1070210.html，日期就藏在文件名里
_JCRB_ITEM_RE = re.compile(
    r'<a[^>]*href="([^"]*t(20\d{2})(\d{2})(\d{2})_\d+\.html)"[^>]*>(.*?)</a>', re.I | re.S
)

CATEGORY_RULES = [
    ("AI换脸与拟声冒充", ["换脸", "拟声", "AI换脸", "数字人", "合成", "视频会议"]),
    ("屏幕共享与远程控制", ["屏幕共享", "共享屏幕", "远程控制", "会议软件"]),
    # 只收骗术表述，不收「公安」这种执法机关称呼：新闻正文里的「公安分局/民警」是破案叙述，
    # 按全文计数会把「刷单返利/冒充客服」的案子判成冒充公检法。
    ("冒充公检法", ["公检法", "冒充公安", "自称公安", "警察", "检察院", "法院", "洗钱", "通缉令", "安全账户"]),
    ("冒充老板与财务转账", ["老板", "财务", "CEO", "高管", "货款", "合同"]),
    ("熟人借钱与换号诈骗", ["熟人", "亲友", "子女", "借钱", "换号"]),
    ("杀猪盘与虚假投资", ["投资", "杀猪盘", "理财", "裸聊", "相亲"]),
    ("刷单返利与兼职", ["刷单", "返利", "兼职"]),
    # 票务 / 车厂召回类短信都是「冒官方客服」的变体，补进词表否则会被「短信」一词抢到验证码类
    ("冒充客服退款与理赔", ["客服", "退款", "理赔", "快递", "4S店", "召回", "票务", "抢票", "退票", "航班"]),
    ("验证码与账户盗刷", ["验证码", "盗刷", "短信"]),
    ("贷款征信与校园贷", ["贷款", "征信", "校园贷"]),
]

DEFAULT_CATEGORY = "AI换脸与拟声冒充"  # 仅用于 _category_of 的历史默认返回值

COUNTER_TEMPLATES = {
    "AI换脸与拟声冒充": "视频里的人脸与声音都能伪造：挂断后用通讯录原有号码回拨核实，涉及转账一律走书面审批与双人复核。",
    "屏幕共享与远程控制": "任何要求开启屏幕共享的都是诈骗：立即挂断，验证码与密码不向任何人透露，业务只走官方 App。",
    "冒充公检法": "公检法不会视频办案、不会要求转账到安全账户：挂断后拨 110 或 96110 核实，保留通话记录。",
    "冒充老板与财务转账": "高管视频不能替代授权：付款必须走 OA 审批与双人复核，回拨常用号码二次确认。",
    "熟人借钱与换号诈骗": "亲友求助先挂断再回拨本人号码，或联系其他家属核实；不向陌生个人账户转账。",
    "杀猪盘与虚假投资": "网恋与视频相亲不谈钱；内部渠道、稳赚不赔均为诈骗，停止转账并保存聊天与录屏证据。",
    "刷单返利与兼职": "刷单本身违法且必然被套：不垫付、不下载陌生 App，已投入立即报警。",
    "冒充客服退款与理赔": "退款只走官方 App 售后，不点陌生链接、不共享屏幕、不提供验证码。",
    "验证码与账户盗刷": "验证码等于临时密码：任何人索要都拒绝，收到异常短信立即冻结账户。",
    "贷款征信与校园贷": "注销校园贷、修复征信均为骗局；只通过官方渠道查询与办理。",
}

RISK_HIGH_WORDS = ["转账", "验证码", "安全账户", "保证金", "共享屏幕", "汇款", "垫付"]
# 只有这些才是「引导受害人操作」的骗术特征词；「转账/汇款」在新闻正文里是案情叙述，不能单独判 high
RISK_STRONG_WORDS = ("安全账户", "保证金", "共享屏幕")

# ---------------------------------------------------------------------------
# 抓取层：真实公开源（按顺序尝试，抓不到就 0 条，不做任何模板补齐）
# ---------------------------------------------------------------------------

BING_NEWS = "https://www.bing.com/news/search"
CHINANEWS_FZ = "https://www.chinanews.com.cn/rss/fz.xml"
WARN_12321 = "https://www.12321.cn/warn"

# 源标识顺序
SOURCE_CHAIN = ["bing", "chinanews", "jcrb", "12321"]

# 泛词 query 会混进「刑辩律师软文」，按关键词剔除（「委托」不列，避免误杀「受害人委托他人转账」类合法新闻）
BLACKLIST = ["律师", "辩护", "不起诉", "律所"]

# 「案件报道」vs「工作宣传」判据：宣传稿（各地反诈工作动态）不是诈骗场景，
# 入库会把「刷单垫付」这类 query 顶到「反诈宣传」上，入库前先按此筛掉。
CASE_HINTS = (
    "案例", "抓获", "获刑", "判刑", "被骗", "损失", "挽损", "追回",
    "预警", "劝阻", "作案", "嫌疑人", "团伙", "立案", "侦破", "破获", "涉案", "判决",
    "警方", "拦下", "非法集资", "诱导投资", "虚假",
    # 预警通报常用「警惕/提醒/防范 + 假冒/冒充不法分子」的写法，正文常不含「案例/被骗」，
    # 旧词表会把「警惕不法分子假冒国家数据集团名义实施诈骗」这类真通报判成 case=0 误杀。
    "警惕", "假冒", "冒充", "防范", "不法分子", "提醒",
    # 深度法治稿（正义网）常用「骗局/受骗/打掉/敲诈」而不是「被骗/破获」：
    # 「当骗局混进大学生活」「注定违约骗局坑害121名货运司机」「打掉一个涉恶势力组织」都要放过。
    "骗局", "受骗", "打掉", "敲诈",
)
PROMO_HINTS = (
    "宣传", "筑牢", "防线", "守护", "公约", "手册", "讲座", "进社区", "进校园",
    "活动", "启动", "部署", "培训", "签约", "共建", "前哨", "温度", "常态化", "自律",
)
# 「宣传」是宣传稿最强的信号词（真实的案件报道几乎不会写它），单独按 2 分计：
# 否则补进「骗局」后，「反诈宣传月启动 提醒市民警惕各类骗局」(case=3) 会被放过。
# 不采用「命中案件词 >= 2 才收」的写法：会把只含单个案件词的真稿重新误杀
# （「当骗局混进大学生活」「注定违约骗局坑害121名货运司机」都只有 1 个案件词）。
PROMO_WEIGHTS = {"宣传": 2}


def _case_decision(doc: Dict[str, str]) -> tuple:
    """返回 (keep: bool, reason: str)。

    12321 是反诈举报受理中心的官方警示栏，条目形态本就是「提醒 + 骗术拆解」，
    跟新闻站的宣传稿不是一类东西，**整源豁免案例判定**（用案例词表卡它属于用错尺子）。
    """
    if doc.get("source") == "web:12321":
        return True, "12321 反诈专项源豁免"
    text = _clean(doc.get("title")) + " " + _clean(doc.get("body"))
    hits_case = sum(1 for word in CASE_HINTS if word in text)
    hits_promo = sum(PROMO_WEIGHTS.get(word, 1) for word in PROMO_HINTS if word in text)
    if hits_case == 0:
        return False, "无案件词(case=0,promo={})".format(hits_promo)
    if hits_promo >= hits_case:
        return False, "宣传词>=案件词(promo={},case={})".format(hits_promo, hits_case)
    return True, "案件报道(case={},promo={})".format(hits_case, hits_promo)


def _is_case(doc: Dict[str, str]) -> bool:
    """是否是「案件报道」（12321 源豁免，视为通过）。"""
    return _case_decision(doc)[0]


# 用于从通用 RSS / 列表页里筛掉与反诈无关的新闻
FRAUD_HINTS = (
    "诈骗", "反诈", "骗局", "冒充", "换脸", "拟声", "验证码", "洗钱", "转账",
    "刷单", "返利", "投资", "网贷", "征信", "裸聊", "敲诈", "钓鱼网站", "涉诈",
    "被盗", "盗刷", "钓鱼", "骗术", "骗",
)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
# 实测：带 Accept-Language: zh-CN 时 Bing 会改发 HTML 新闻页（0 条）；去掉它才稳定拿到 RSS。
# Accept 仍然声明偏好 XML，中文站点不受影响。
_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "application/rss+xml, application/xml;q=0.9, text/html;q=0.8, */*;q=0.7",
}

# Bing 每次采集的诊断（供 harvest 组装 result["sources"]，也是「轮询是否有效」的唯一证据）
BING_DIAG: Dict[str, Any] = {"ok": False, "kind": "", "reason": "", "queries": {}}


def _proxy() -> Optional[str]:
    """只读环境变量里的代理，绝不硬编码本机端口。"""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.getenv(key)
        if value:
            return value
    return None


def _get(url: str, params: Optional[Dict[str, str]] = None, retries: int = 2):
    """带上代理 / 超时 / 浏览器 UA 发一次 GET；失败重试，最终抛异常由调用方吞掉。"""
    import httpx

    last_exc: Optional[Exception] = None
    proxy = _proxy()
    for _ in range(retries + 1):
        try:
            kwargs: Dict[str, Any] = {
                "timeout": httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0),
                "follow_redirects": True,
                "headers": _HEADERS,
            }
            if proxy:
                kwargs["proxy"] = proxy
            with httpx.Client(**kwargs) as client:
                return client.get(url, params=params)
        except Exception as exc:  # 网络抖动重试
            last_exc = exc
            time.sleep(0.5)
    raise last_exc if last_exc else RuntimeError("request failed")


def _get_direct(url: str, retries: int = 1, timeout: float = 8.0):
    """**直连** GET（``trust_env=False``），不走环境变量里的代理。

    国内政务/新闻站（正义网、光明网、法治日报）直连比走代理快一个数量级，
    走代理还会 read timeout（实测 12-24s）。所以备用源必须绕开 ``_get()`` 的代理分支。
    """
    import httpx

    last_exc: Optional[Exception] = None
    for _ in range(retries + 1):
        try:
            with httpx.Client(
                trust_env=False,
                timeout=httpx.Timeout(connect=5.0, read=timeout, write=5.0, pool=5.0),
                follow_redirects=True,
                headers=_HEADERS,
            ) as client:
                return client.get(url)
        except Exception as exc:
            last_exc = exc
            time.sleep(0.3)
    raise last_exc if last_exc else RuntimeError("request failed")


def _decode(resp) -> str:
    """按 header charset → meta charset → utf-8 → gb18030 的顺序解码，gb2312/gbk 走 gb18030 兜底。"""
    data = resp.content
    candidates: List[str] = []

    header_ct = resp.headers.get("content-type", "")
    match = re.search(r"charset=([\w\-]+)", header_ct, re.I)
    if match:
        candidates.append(match.group(1))

    head = data[:4096].decode("ascii", errors="ignore")
    meta = re.search(r"""charset\s*=\s*["']?\s*([\w\-]+)""", head, re.I)
    if meta:
        candidates.append(meta.group(1))

    candidates.extend(["utf-8", "gb18030"])

    seen = set()
    for enc in candidates:
        enc = (enc or "").strip().lower()
        if not enc or enc in seen:
            continue
        seen.add(enc)
        if enc in ("gb2312", "gbk", "gb-2312"):
            enc = "gb18030"
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="ignore")


def _strip_tags(text: str) -> str:
    return _clean(re.sub(r"<[^>]+>", " ", str(text or "")))


def _real_url(link: str) -> str:
    """把 Bing 的 ``apiclick.aspx?...&url=<encoded>`` 跳转链还原成目标站点地址。

    feedparser 已经解过 ``&amp;`` 实体，这里只处理 query 参数；
    非跳转链（中新网 / 12321 的直链）原样返回。
    """
    link = str(link or "").strip()
    if not link:
        return ""
    try:
        parsed = parse_qs(urlparse(link).query)
        real = (parsed.get("url") or [""])[0]
        return real or link
    except Exception:
        return link


def _parse_feed(raw_bytes: bytes, source: str = "") -> List[Dict[str, str]]:
    """用 feedparser 解析 RSS/Atom 原始字节，返回统一结构的条目。

    ``feedparser.parse`` 直接吃 bytes：它按 XML 声明的 encoding 解码，
    比我们自己猜 header / meta charset 更准（老站点 gb2312 也不会乱码）。
    ``source`` 由调用方填（web:bing / web:chinanews），12321 是 HTML 页不走这里。
    """
    if feedparser is None:  # 依赖缺失时宁可不解析，也不抛异常
        return []
    feed = feedparser.parse(raw_bytes)
    docs: List[Dict[str, str]] = []
    for entry in getattr(feed, "entries", []) or []:
        title = _clean(entry.get("title", ""))
        if not title:
            continue
        summary = entry.get("summary", "") or ""
        if not summary:
            # 部分源的描述放在 <content:encoded> 里，feedparser 解析成 content 列表
            blocks = entry.get("content") or []
            if isinstance(blocks, list) and blocks:
                summary = (blocks[0] or {}).get("value", "") if isinstance(blocks[0], dict) else ""
        body = _clean(_strip_tags(summary)) or title
        docs.append(
            {
                "title": title[:120],
                "body": body[:300],
                "url": _real_url(entry.get("link", "")),
                "published": _clean(entry.get("published", "") or entry.get("updated", "")),
                "source": source,
            }
        )
    return docs


def _looks_like_feed(raw: bytes) -> bool:
    """判断响应是不是 RSS/Atom，而不是被重定向成 HTML 新闻页。"""
    head = (raw or b"")[:600].lstrip().lower()
    return head.startswith(b"<?xml") or b"<rss" in head or b"<feed" in head


def _record_bing(query: str, ok: bool, kind: str, reason: str, items: int) -> None:
    """记录一次 Bing 查询的诊断结果（模块级，供 harvest 汇总成 result["sources"]）。"""
    BING_DIAG["queries"][query] = {"ok": ok, "kind": kind, "reason": reason, "items": items}
    BING_DIAG["ok"] = any(item["ok"] for item in BING_DIAG["queries"].values())
    if not ok:
        BING_DIAG["kind"] = kind or BING_DIAG["kind"]
        BING_DIAG["reason"] = reason or BING_DIAG["reason"]
        # 不抛异常、也不静默：Bing 间歇性返 HTML 时必须能在日志里看见
        logger.warning("Bing 源本次不可用（%s）：%s", kind or "unknown", reason or "无结果")


def search_bing_news(query: str, limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """Bing 新闻 RSS：主源。返回真实条目，失败 / 非 RSS / 无结果都返回 None。

    实测两个坑：
    1. 带 ``Accept-Language: zh-CN`` 时 Bing 会返回 HTML 新闻页（200 但不是 RSS）；
    2. 关键词太窄（如「AI换脸 诈骗」）时 RSS 合法但 0 条目。
    两种情况都写进 ``BING_DIAG``，由 harvest 汇总成 ``sources.bing`` 返回给前端。
    """
    if feedparser is None:
        # 依赖缺失必须显式报出来：软导入若直接落到解析分支，会被误记成「该关键词 0 条结果」
        _record_bing(query, False, "no_dependency", "未安装 feedparser，无法解析 RSS", 0)
        return None
    try:
        resp = _get(BING_NEWS, {"q": query, "format": "rss"})
    except Exception as exc:
        _record_bing(query, False, "exception", "{}: {}".format(type(exc).__name__, exc), 0)
        return None
    if resp.status_code != 200:
        _record_bing(query, False, "http", "HTTP {}".format(resp.status_code), 0)
        return None
    if not _looks_like_feed(resp.content):
        _record_bing(query, False, "html", "返回 HTML 而非 RSS（疑似反爬/区域路由）", 0)
        return None

    docs: List[Dict[str, str]] = []
    for doc in _parse_feed(resp.content, source="web:bing"):
        text = doc["title"] + " " + doc["body"]
        if any(word in text for word in BLACKLIST):
            continue
        docs.append(doc)
        if len(docs) >= limit:
            break
    if not docs:
        _record_bing(query, False, "empty", "RSS 有效但该关键词 0 条结果", 0)
        return None
    _record_bing(query, True, "rss", "", len(docs))
    return docs


def fetch_chinanews_fz(limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """中国新闻网·法治 RSS：长期源，固定 URL。只收与反诈相关的条目。"""
    if feedparser is None:  # 同 Bing：缺依赖时不要伪装成「0 条相关」
        return None
    try:
        resp = _get(CHINANEWS_FZ)
    except Exception:
        return None
    if resp.status_code != 200:
        return None

    docs: List[Dict[str, str]] = []
    for doc in _parse_feed(resp.content, source="web:chinanews"):
        text = doc["title"] + " " + doc["body"]
        if not any(hint in text for hint in FRAUD_HINTS):
            continue
        if any(word in text for word in BLACKLIST):
            continue
        docs.append(doc)
        if len(docs) >= limit:
            break
    return docs or None


def _jcrb_list_urls(pages: int) -> List[str]:
    """正义网法治频道的列表页地址：``/fz/`` 是第一页，``index_1.html``…是后续页。"""
    urls = [JCRB_FZ]
    urls.extend("{}index_{}.html".format(JCRB_FZ, i) for i in range(1, max(1, pages)))
    return urls[: max(1, pages)]


def fetch_jcrb_body(url: str, timeout: float = JCRB_TIMEOUT_S) -> str:
    """抓正义网详情页正文（直连 + trafilatura）；失败返回空串。"""
    if trafilatura is None or not str(url or "").startswith(("http://", "https://")):
        return ""
    try:
        resp = _get_direct(url, timeout=timeout)
    except Exception:
        return ""
    if resp.status_code != 200:
        return ""
    try:
        text = trafilatura.extract(
            _decode(resp),
            include_comments=False,
            include_tables=False,
            favor_recall=True,
        ) or ""
    except Exception:
        return ""
    return _strip_leading_nav(text)


def fetch_jcrb(limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """正义网·法治频道（``web:jcrb``）：固定 URL 的备用源，Bing 抽风时补采集量。

    列表页 10 条/页，置顶 3 条会在每页重复出现，**必须按 url 去重**；
    日期藏在 href 里（``t20261208_1070210.html``），正文用 trafilatura 抽。
    先按标题做反诈相关性筛选，命中才打详情页 —— 列表页只 ~37.5% 与诈骗直接相关，
    对无关的法律新闻发详情页请求纯属浪费。
    """
    started = time.time()
    deadline = started + JCRB_BUDGET_S
    titles: List[Tuple[str, str, str]] = []  # (title, url, published)
    seen = set()
    for page_url in _jcrb_list_urls(JCRB_MAX_PAGES):
        if time.time() >= deadline:
            break
        try:
            resp = _get_direct(page_url)
        except Exception:
            continue
        if resp.status_code != 200:
            continue
        for match in _JCRB_ITEM_RE.finditer(_decode(resp)):
            href, year, month, day, inner = match.groups()[:5]
            title = _strip_tags(inner)
            url = urljoin(page_url, _html.unescape(href.strip()))
            if not title or url in seen or "/aboutus/" in url:
                continue
            seen.add(url)
            titles.append((title[:120], url, "{}-{}-{}".format(year, month, day)))

    if not titles:
        return None
    picks = [item for item in titles if any(hint in item[0] for hint in FRAUD_HINTS)]
    docs: List[Dict[str, str]] = []
    for title, url, published in picks[: min(limit, JCRB_DETAIL_MAX)]:
        if time.time() >= deadline:  # 总时限到了就停，已拿到的照常返回
            break
        body = fetch_jcrb_body(url)
        if len(body) < MIN_BODY_LEN:  # 抽不到正文宁可丢弃，不拿标题凑条目
            continue
        docs.append(
            {
                "title": title,
                "body": body[:1200],
                "source": "web:jcrb",
                "url": url,
                "published": published,
            }
        )
    return docs or None


def _extract_text_con(page: str) -> str:
    """从 12321 详情页取正文容器 ``div.textCon``；【图解】类文章该容器为空，返回空串。

    trafilatura 对这类页面只能抽到页头/分享按钮，所以这里按站点结构精确取。
    """
    try:
        from lxml import html as lxml_html
    except Exception:
        return ""
    try:
        tree = lxml_html.fromstring(page)
    except Exception:
        return ""
    text = ""
    for node in tree.xpath("//div[contains(@class,'textCon')]"):
        candidate = _clean(node.text_content())
        if len(candidate) > len(text):
            text = candidate
    return text


# 12321 详情页在正文容器前会混入弹窗/面包屑/分享脚本，这些片段不能当成正文
_NAV_MARKERS = (
    "提交成功", "感谢您的反馈", "窗口将于", "防骗预警", "文章来源",
    "更新时间", "当前位置", "首页", "分享到", "您的意见或建议",
)


def _strip_leading_nav(text: str) -> str:
    """砍掉正文前的导航/模板片段，从第一段真正的正文开始。

    12321 详情页（以及部分被 trafilatura 抽到的页面）会把「提交成功，感谢您的反馈…
    防骗预警 - 正文 文章来源：… 更新时间：… 分享到：」放在正文前面，直接入库会把导航当话术。
    做法：只看开头 200 字，反复砍到「最后一个导航词之后」，最多砍 6 层。
    """
    cleaned = _clean(text)
    if not cleaned:
        return ""
    for _ in range(6):
        head = cleaned[:200]
        cut = 0
        for marker in _NAV_MARKERS:
            pos = head.find(marker)
            if pos != -1:
                cut = max(cut, pos + len(marker))
        if not cut:
            break
        cleaned = cleaned[cut:].lstrip(" 　\t，,。.;；:：!！?？-—|、/\\>»·")
        if not cleaned:
            return ""
    # 12321 详情页的时间戳会残留在正文前面（2026-11-09 10:15:25 近日，…）
    return re.sub(r"^\d{4}-\d{1,2}-\d{1,2}(\s+\d{1,2}:\d{2}(:\d{2})?)?\s*", "", cleaned).lstrip()


def fetch_12321_body(url: str, timeout: int = ARTICLE_TIMEOUT_S) -> str:
    """抓 12321 详情页正文；失败、容器为空或剥掉导航后太短都返回空串。"""
    try:
        resp = _get(url, retries=0)  # 单次尝试：详情页多，重试会把总时限吃满
    except Exception:
        return ""
    if resp.status_code != 200:
        return ""
    return _strip_leading_nav(_extract_text_con(_decode(resp)))


def _is_visual_title(title: str) -> bool:
    """纯图片/视频稿（【图解】/视频/图集）：详情页没有文字正文，不必发请求。"""
    text = str(title or "")
    return any(hint in text for hint in WARN_12321_VISUAL_HINTS)


def fetch_12321_warn(limit: int = 8) -> Tuple[List[Dict[str, str]], int, int]:
    """12321 举报中心·预警：列表页取标题+链接，再逐条打详情页取正文。

    列表页文章标题在 ``<a>`` 的 title 属性里（内文是缩略图），正文只在详情页的
    ``div.textCon`` 里。抽不到正文、或正文短于 ``MIN_BODY_LEN`` 的条目**直接丢弃**
    （【图解】类文章正文是图片），绝不用标题硬凑条目。
    标题命中 ``WARN_12321_VISUAL_HINTS`` 的图解/视频稿在发请求前就跳过，省一次往返。

    返回 ``(合格条目, 实际抓取的详情页数, 因图解/视频跳过数)``，后两者用于汇报
    「有标题但抽不到正文 / 不值得抓」而跳过的条数。
    """
    try:
        resp = _get(WARN_12321)
    except Exception:
        return [], 0, 0
    if resp.status_code != 200:
        return [], 0, 0
    page = _decode(resp)

    titles: List[Tuple[str, str]] = []
    seen_urls = set()
    pattern = re.compile(
        r'<a\b[^>]*?href="([^"]*?aid=[^"]*?)"[^>]*?title="([^"]+)"',
        re.I,
    )
    # 标题池要够深：图解稿被跳过但不占详情页配额，却仍占标题名额，所以标题池按
    # 「详情页深度 + 预筛词表宽度」收，才能真的翻到 WARN_12321_MAX_PAGES 篇详情页。
    title_cap = max(limit, WARN_12321_MAX_PAGES + len(WARN_12321_VISUAL_HINTS))
    for href, raw_title in pattern.findall(page):
        title = _clean(_html.unescape(raw_title))
        if not title:
            continue
        url = urljoin(WARN_12321, _html.unescape(href.strip()))
        if url in seen_urls:  # 列表页同一篇文章会出现两条 <a>
            continue
        seen_urls.add(url)
        titles.append((title[:120], url))
        if len(titles) >= title_cap:
            break

    deadline = time.time() + WARN_12321_BUDGET_S
    docs: List[Dict[str, str]] = []
    attempted = 0
    skipped_visual = 0
    for title, url in titles:
        if attempted >= WARN_12321_MAX_PAGES:  # 只翻最前面这几篇详情页
            break
        if time.time() >= deadline:  # 总时限到了就停，已拿到的照常返回
            break
        if _is_visual_title(title):
            skipped_visual += 1
            continue
        attempted += 1
        body = fetch_12321_body(url)
        if len(body) < MIN_BODY_LEN:
            continue
        docs.append(
            {
                "title": title,
                "body": body[:1200],
                "source": "web:12321",
                "url": url,
                "published": "",
            }
        )
    return docs, attempted, skipped_visual


def _clean(text: Any) -> str:
    text = re.sub(r"[\u0000-\u001f\u007f]", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _article_config(timeout: int) -> Any:
    """给 trafilatura 一份把下载超时压到 ``timeout`` 秒的配置副本。

    trafilatura 2.x 的 ``fetch_url`` 没有 timeout 参数（默认 DOWNLOAD_TIMEOUT=30），
    直接调用会让单篇慢站点拖垮整次 harvest，故显式调低。
    """
    try:
        import configparser

        from trafilatura.settings import DEFAULT_CONFIG

        cfg = configparser.ConfigParser()
        cfg.read_dict({"DEFAULT": dict(DEFAULT_CONFIG["DEFAULT"])})
        cfg["DEFAULT"]["download_timeout"] = str(int(timeout))
        cfg["DEFAULT"]["max_file_size"] = "4000000"
        return cfg
    except Exception:
        return None


def fetch_article(url: str, timeout: int = ARTICLE_TIMEOUT_S) -> str:
    """抓原文并抽取正文；任何失败都返回空串（调用方回落摘要，不算错误）。

    代理只走环境变量：trafilatura 用 urllib3，未必读我们的 httpx 代理配置，
    因此失败后改用 ``_get``（读 HTTP(S)_PROXY）兜底抓一次 HTML。
    """
    if trafilatura is None or not str(url or "").startswith(("http://", "https://")):
        return ""

    # 先用自己的 httpx 抓（会读 HTTP(S)_PROXY）：trafilatura.fetch_url 走 urllib3，
    # 不认 HTTP 代理，在有代理的环境里会白等满 10 秒超时才轮到兜底。
    html = ""
    try:
        resp = _get(url, retries=0)
        if resp.status_code == 200:
            html = _decode(resp)
    except Exception:
        html = ""
    if not html:
        try:
            cfg = _article_config(timeout)
            html = trafilatura.fetch_url(url, config=cfg) if cfg else trafilatura.fetch_url(url)
        except Exception:
            html = ""
    if not html:
        return ""
    try:
        # 同样剥掉页头的导航/分享片段（trafilatura 对部分站点会把它们当正文）
        return _strip_leading_nav(
            trafilatura.extract(
                html,
                include_comments=False,
                include_tables=False,
                favor_recall=True,
            )
            or ""
        )
    except Exception:
        return ""


def _enrich_bodies(docs: List[Dict[str, str]]) -> Tuple[int, int, int]:
    """对通过案例过滤的前 N 条候选抓正文，返回 (tried, ok, elapsed_ms)。

    RSS 的 summary 通常只有 200 字摘要，抓全文能让 scam_script 更像真实话术；
    但整次抓取受 ``ARTICLE_BUDGET_S`` 累计时限约束，超时后的条目直接用摘要。
    """
    started = time.time()
    deadline = started + ARTICLE_BUDGET_S
    tried = ok = 0
    for doc in docs[:ARTICLE_MAX_DOCS]:
        if time.time() >= deadline:
            break
        url = str(doc.get("url") or "")
        if not url.startswith(("http://", "https://")):
            continue
        if len(doc.get("body") or "") >= ENOUGH_BODY_LEN:
            continue  # 已经是详情页全文（正义网/12321），再抓一遍既浪费又可能走代理空等
        tried += 1
        # 单篇超时也不许越过总预算：剩余时间不足时按剩余时间抓
        remaining = max(3.0, deadline - time.time())
        full = fetch_article(url, timeout=int(min(ARTICLE_TIMEOUT_S, remaining)))
        if len(full) > max(len(doc.get("body") or ""), 60):
            doc["body"] = full[:1200]
            ok += 1
    return tried, ok, int((time.time() - started) * 1000)


# ---------------------------------------------------------------------------
# 关键词轮询：轮次索引落盘，跨进程 / 跨 CI 运行换词
# ---------------------------------------------------------------------------


def _load_state() -> Dict[str, Any]:
    try:
        data = json.loads(HARVEST_STATE_JSON.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(index: int) -> None:
    try:
        HARVEST_STATE_JSON.parent.mkdir(parents=True, exist_ok=True)
        HARVEST_STATE_JSON.write_text(
            json.dumps(
                {"last_index": int(index), "last_run": time.strftime("%Y-%m-%dT%H:%M:%S")},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    except Exception:
        pass  # 状态文件写不了不能阻断采集本身


def rotate_queries(count: int = QUERIES_PER_RUN) -> Tuple[List[str], int]:
    """按轮次索引取相邻 ``count`` 个关键词，返回 (关键词列表, 下一次的索引)。"""
    total = len(QUERY_POOL)
    if total == 0:  # 池被清空时退回默认词，避免 harvest 抓空
        return [DEFAULT_QUERY], 0
    count = max(1, min(int(count or 1), total))
    try:
        start = int(_load_state().get("last_index") or 0)
    except (TypeError, ValueError):
        start = 0
    start %= total
    return [QUERY_POOL[(start + offset) % total] for offset in range(count)], (start + count) % total


# 纯「媒介/渠道」词：短信、电话、链接本身不是骗术类型。
# 只命中这类词就定分类等于按渠道归类（「警惕…诈骗陷阱」正文里有「短信」→ 判成验证码类），必然判错。
MEDIA_WORDS = {"短信", "电话", "微信", "qq", "邮件", "链接", "二维码"}


def _category_scored(text: str, skip_media: bool = False) -> Tuple[str, int]:
    """按命中关键词数量打分取最高，返回 (分类, 命中数)；未命中返回 ("", 0)。

    ``skip_media=True`` 时媒介词不计入命中数：某分类的命中全部来自媒介词，就等于没命中。
    """
    text_low = (text or "").lower()
    best_category = ""
    best_score = 0
    for category, words in CATEGORY_RULES:
        score = 0
        for word in words:
            if skip_media and word.lower() in MEDIA_WORDS:
                continue
            if word.lower() in text_low:
                score += 1
        if score > best_score:
            best_score = score
            best_category = category
    return best_category, best_score


def _category_of(text: str) -> str:
    """按命中关键词数量打分取最高；通用词不再抢占具体分类。"""
    return _category_scored(text)[0] or DEFAULT_CATEGORY


def _category_prefer_title(title: str, body: str = "") -> str:
    """标题优先判分类，标题全 0 命中才看「标题 + 正文开头」，仍未命中返回空串。

    新闻正文必然出现「公安分局 / 民警 / 派出所 / 反诈中心」，那只是破案叙述；
    标题通常点明骗术类型（「刷单返利圈套」「冒充客服退款」），用它判更准。
    标题没线索时只取正文前 200 字：开头一般交代骗术类型，后面全是案情经过，
    用全文会让「投资/理财」这类后文词压过「刷单返利」。
    全程排除 ``MEDIA_WORDS``：只命中「短信/链接」这种媒介词不算命中。
    """
    by_title, score = _category_scored(title, skip_media=True)
    if score > 0:
        return by_title
    if not body:
        return ""
    return _category_scored("{} {}".format(title or "", str(body)[:200]), skip_media=True)[0]


def _risk_of(text: str) -> str:
    return "high" if any(word in text for word in RISK_HIGH_WORDS) else "medium"


def _risk_of_entry(title: str, body: str = "") -> str:
    """标题优先判风险等级。

    标题出现资金引导表述（转账 / 验证码 / 安全账户…）→ high；
    标题没命中时，只有正文里出现「安全账户 / 保证金 / 共享屏幕」这类骗术引导语才升 high。
    正文里的「转账」多为案情叙述，不能据此把整库新闻都判成 high。
    """
    if _risk_of(title) == "high":
        return "high"
    if any(word in (body or "") for word in RISK_STRONG_WORDS):
        return "high"
    return "medium"


def _keywords_of(text: str, limit: int = 6) -> List[str]:
    tokens = re.findall(r"[\u4e00-\u9fa5]{2,6}|[A-Za-z]{3,12}", text)
    stop = {"视频", "诈骗", "案例", "最新", "公安", "反诈", "受害", "人员", "骗子", "要求"}
    picked: List[str] = []
    for token in tokens:
        if token in stop or token in picked:
            continue
        picked.append(token)
        if len(picked) >= limit:
            break
    return picked or ["视频诈骗", "AI换脸"]


def content_hash(scene: str, script: str) -> str:
    """场景 + 话术的 SHA-256；归一化口径与 ETL 完全一致（见 api/kb_hash.py）。"""
    if _kb_content_hash is not None:
        return _kb_content_hash(scene, script)
    return hashlib.sha256((str(scene).strip() + "|" + str(script).strip()).encode("utf-8")).hexdigest()


# 归一时要剔除的追踪参数（12321 的 ?aid=12158.html 是文章唯一标识，必须保留）
_TRACKING_PARAMS = {"ref", "from", "source", "spm", "share", "wfr", "form", "sourcedomain"}


def _normalize_url(url: str) -> str:
    """URL 归一化：小写 scheme/host、去 fragment、去追踪参数、去尾部斜杠。

    只剔 utm_* / ref / from 这类追踪参数，**不整体丢 query**：
    12321 的文章地址就是 ``/arc?aid=12158.html``，丢掉 query 会让全站条目的键撞成一个。
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        if not parsed.scheme or not parsed.netloc:
            return raw.split("#")[0].rstrip("/")
        query = [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not (key.lower().startswith("utm_") or key.lower() in _TRACKING_PARAMS)
        ]
        return urlunparse(
            (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path.rstrip("/") or "/",
                "",
                urlencode(query),
                "",
            )
        )
    except Exception:
        return raw.split("#")[0].rstrip("/")


def _strip_title_prefix(title: str, script: str) -> str:
    """去掉 scam_script 开头拼进去的标题。

    同一条新闻在不同管线里会写成「纯正文」和「标题 + 正文」，只差个标题前缀，
    不剥掉就会算出两个 digest，同一篇文章重复入库（AF-3008 vs AF-3035 就是这么来的）。
    """
    text = str(script or "").strip()
    head = _clean(title or "")
    if head and text.startswith(head):
        return text[len(head):].lstrip(" 　\t，,。.;；:：!！?？-—|、")
    return text


def _dedupe_keys(item: Dict[str, Any]) -> set:
    """一条候选的全部去重键：URL（有的话）+ 归一化正文的 content_hash。

    同时给出两个键才能和「没有 url 字段的老条目」比对：
    新条目只要 URL 或「去掉标题前缀后的正文 hash」命中库里的任意一条，就算重复。
    """
    keys = set()
    normalized = _normalize_url(item.get("url") or "")
    if normalized:
        keys.add("url:" + normalized)
    scene = str(item.get("scene") or item.get("title") or "")
    script = str(item.get("scam_script") or "")
    # 原始 content_hash 保留：老条目是「纯正文」、新候选是「标题+正文」，但两者 raw hash
    # 在 scene 相同时仍可能一致，去掉这个键会让历史上的重复判定退化。
    keys.add(content_hash(scene, script))
    keys.add(content_hash(scene, _strip_title_prefix(item.get("title") or scene, script)))
    # 场景（标题）也当键：老条目没有 url，且当初入库用的是 RSS 摘要、现在用正文全文，
    # 同一篇文章的 script 完全不同。validate_kb.py 要求 scene 唯一，所以 scene 天然是主键。
    if _clean(scene):
        keys.add("scene:" + _clean(scene))
    return keys


def llm_structure(docs: List[Dict[str, str]], limit: int) -> Optional[List[Dict[str, Any]]]:
    """有 Key 时用大模型把真实新闻改写成结构化条目；任一环节失败返回 None 交给规则引擎。"""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        from openai import OpenAI

        client = OpenAI(
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1") or None,
        )
        prompt = (
            "你是反诈情报分析员。把下列新闻摘要改写成结构化反诈条目，只输出 JSON 数组，"
            "每项包含 scene（场景名，中文≤30字）、script（诈骗话术，中文 40-120 字）、"
            "category（从这十类里选：{}）、risk（high/medium/low）、counter（反制策略，中文≥20字）、"
            "keywords（3-6 个中文关键词数组）。新闻：\n".format("、".join(c[0] for c in CATEGORY_RULES))
            + "\n".join("- {}：{}".format(d["title"], d["body"]) for d in docs[:limit])
        )
        resp = client.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
        )
        text = resp.choices[0].message.content or ""
        match = re.search(r"\[[\s\S]*\]", text)
        if not match:
            return None
        data = json.loads(match.group(0))
        return data if isinstance(data, list) else None
    except Exception:
        return None


def build_entries(docs: List[Dict[str, str]], limit: int, use_llm: bool) -> List[Dict[str, Any]]:
    docs = docs[:limit]
    if use_llm:
        llm_items = llm_structure(docs, limit)
        if llm_items:
            built = []
            for item, doc in zip(llm_items, docs):
                scene = _clean(item.get("scene")) or _clean(doc["title"])
                script = _clean(item.get("script")) or _clean(doc["body"])
                if len(scene) < 4 or len(script) < 20:
                    continue
                category = _clean(item.get("category")) or (
                    _category_prefer_title(scene, script) or _category_of(scene + script)
                )
                risk = _clean(item.get("risk")).lower()
                built.append(
                    {
                        "title": _clean(doc["title"]),
                        "content": _clean(doc["body"]),
                        "scene": scene[:60],
                        "scam_script": script[:400],
                        "category": category if category in {c[0] for c in CATEGORY_RULES} else _category_of(scene),
                        "risk_level": risk if risk in {"high", "medium", "low"} else _risk_of_entry(scene, script),
                        "counter_strategy": _clean(item.get("counter"))[:300] or COUNTER_TEMPLATES[_category_of(scene)],
                        "keywords": [str(k)[:12] for k in (item.get("keywords") or [])][:6]
                        or _keywords_of(scene + script),
                        "source": doc["source"] + "+llm",
                        "url": doc.get("url", ""),
                    }
                )
            if built:
                return built

    built = []
    for doc in docs:
        text = doc["title"] + " " + doc["body"]
        category = _category_prefer_title(doc["title"], doc["body"])
        if not category:
            # 标题与正文都没命中任何分类 → 归不了类，硬塞进默认分类只会污染检索，跳过
            continue
        body = doc["body"]
        script = body[:400] if len(body) >= 20 else ("{}，诱导受害人转账或提供验证码。".format(doc["title"]))[:400]
        built.append(
            {
                "title": doc["title"][:80],
                "content": body[:300],
                "scene": doc["title"][:60],
                "scam_script": script,
                "category": category,
                "risk_level": _risk_of_entry(doc["title"], body),
                "counter_strategy": COUNTER_TEMPLATES[category],
                "keywords": _keywords_of(text),
                "source": doc["source"],
                "url": doc.get("url", ""),
            }
        )
    return built


def _next_id(entries: List[Dict[str, Any]]) -> int:
    max_no = 3000
    for entry in entries:
        match = re.match(r"AF-(\d+)$", str(entry.get("id", "")))
        if match:
            max_no = max(max_no, int(match.group(1)))
    return max_no + 1


def _split_source_result(result: Any) -> Tuple[Optional[List[Dict[str, str]]], int, int]:
    """把各源返回值统一成 ``(合格条目, 原始条目数, 视觉稿跳过数)``。

    多数源返回条目列表；12321 要额外打详情页取正文，因此返回
    ``(docs, 详情页请求数, 图解/视频跳过数)``，以便汇报「抓到但没正文」与
    「不值得抓（纯图片/视频）」而跳过的条数。``None`` / 空列表视为 0 条。
    """
    if isinstance(result, tuple) and len(result) == 3:
        docs, raw, visual = result
        return (docs or None), int(raw or 0), int(visual or 0)
    if isinstance(result, tuple) and len(result) == 2:
        docs, raw = result
        return (docs or None), int(raw or 0), 0
    items = list(result or [])
    return (items or None), len(items), 0


def harvest(
    query: Optional[str] = None,
    limit: int = 8,
    use_llm: bool = False,
    write_json: bool = True,
    write_db: bool = True,
    refresh_rag: bool = True,
) -> Dict[str, Any]:
    """执行一次真实采集；返回 {fetched, chain, inserted, duplicates, items, ...}。

    ``query`` 不传（None）时从 ``QUERY_POOL`` 按轮次取相邻两个关键词轮询，
    显式传入则只用它、不写轮次状态。``chain`` 记录每个源的产出条数
    （如 ``["web:bing:12", "web:chinanews:6"]``）；一个源都没抓到就返回
    ``inserted=0``，不做任何模板补齐。``items`` 含**全部候选**，用 ``status``
    区分 inserted / duplicate。
    """
    started = time.time()

    if query:
        queries = [query]
        next_index: Optional[int] = None
    else:  # 关键词轮询：反复跑不会一直搜同一个词
        queries, next_index = rotate_queries()

    # 每次采集重置 Bing 诊断，避免上一轮的失败原因污染本轮 sources
    BING_DIAG.update({"ok": False, "kind": "", "reason": "", "queries": {}})

    collected: List[Dict[str, str]] = []
    seen_titles = set()
    warn_raw = 0  # 12321 实际抓取的详情页数（用于汇报「抓到但没正文」而跳过的条数）
    skipped_no_body = 0
    skipped_visual = 0  # 12321 列表页里标题就是【图解】/视频的条目：不发请求直接跳过
    attempted_sources = set()
    for name in SOURCE_CHAIN:
        if name == "bing":
            # Bing 是检索源：池里的每个关键词各抓 limit 条，合并去重
            result: Any = None
            docs: Optional[List[Dict[str, str]]] = None
            for one_query in queries:
                part = search_bing_news(one_query, limit)
                if part:
                    docs = (docs or []) + part
            result = docs
        elif name == "chinanews":
            result = fetch_chinanews_fz(limit)
        elif name == "jcrb":
            result = fetch_jcrb(limit)
        elif name == "12321":
            result = fetch_12321_warn(limit)
        else:
            result = None

        attempted_sources.add(name)
        docs, raw, visual = _split_source_result(result)
        if name == "12321":
            warn_raw = raw
            skipped_visual = visual
            skipped_no_body = max(0, raw - len(docs or []))
        if not docs:
            continue
        for doc in docs:
            key = _clean(doc.get("title"))
            if key and key not in seen_titles:
                seen_titles.add(key)
                collected.append(doc)

    # 案例相关性过滤：宣传稿（各地反诈工作动态 / 公约守则）不是诈骗场景，入库会扰乱检索
    fetched_raw = len(collected)
    dropped_titles = [_clean(doc.get("title"))[:50] for doc in collected if not _is_case(doc)]
    collected = [doc for doc in collected if _is_case(doc)]
    dropped = len(dropped_titles)
    fetched = len(collected)

    # 通过的候选里前 N 条抓原文正文（RSS 摘要通常只有 200 字），总时限 20 秒
    article_tried, article_ok, article_ms = _enrich_bodies(collected)

    # 三源各抓 limit 条，必须全部参与结构化：原 build_entries(collected, limit, ...) 内部的
    # docs[:limit] 只取前 limit 条，会把 chinanews / 12321 的条目静默丢弃，而 chain 仍显示各源条数。
    # 这里把 build 上限设为已收条数，让每个源都真正产出。
    build_limit = len(collected) or limit
    candidates = build_entries(collected, build_limit, use_llm) if collected else []
    # 标题与正文都没命中任何分类的条目在 build_entries 里被跳过（归不了类，入库只会污染检索）
    skipped_nocategory = 0 if use_llm else sum(
        1 for doc in collected if not _category_prefer_title(doc.get("title", ""), doc.get("body", ""))
    )
    # chain 记「每源真正产出的条目数」（按 candidate 的来源分组），不再是抓取原始条数，
    # 保证前端看到的「来源:条数」与实际入库来源一致。
    chain: List[str] = []
    for name in SOURCE_CHAIN:
        count = sum(
            1 for item in candidates if str(item.get("source", "")).split("+")[0] == "web:{}".format(name)
        )
        if count:
            chain.append("web:{}:{}".format(name, count))
    # 抓了却 0 条产出的源也要显式记 0，别让前端以为这个源没被访问
    for name in SOURCE_CHAIN:
        if name in attempted_sources and not any(entry.startswith("web:{}:".format(name)) for entry in chain):
            chain.append("web:{}:0".format(name))
    source = "+".join(chain) if chain else "web:none"

    # 各源健康状况：Bing 挂了就意味着本轮「关键词轮询」没有任何实际作用（另两个源与 query 无关）
    bing_ok = bool(BING_DIAG["ok"])
    sources: Dict[str, Any] = {
        "bing": {
            "ok": bing_ok,
            "reason": "" if bing_ok else (BING_DIAG["reason"] or "无结果"),
            "kind": BING_DIAG["kind"],
            "items": sum(entry["items"] for entry in BING_DIAG["queries"].values()),
            "queries": {q: dict(v) for q, v in BING_DIAG["queries"].items()},
        },
        "chinanews": {
            "ok": any(entry.startswith("web:chinanews:") and not entry.endswith(":0") for entry in chain),
            "items": sum(1 for item in candidates if str(item.get("source", "")) == "web:chinanews"),
        },
        "jcrb": {
            "ok": any(entry.startswith("web:jcrb:") and not entry.endswith(":0") for entry in chain),
            "items": sum(1 for item in candidates if str(item.get("source", "")) == "web:jcrb"),
        },
        "12321": {
            "ok": bool(warn_raw) and skipped_no_body < warn_raw,
            "reason": "" if warn_raw and skipped_no_body < warn_raw else "详情页无正文，全部跳过",
            "pages": warn_raw,
            "skipped_visual": skipped_visual,
            "items": sum(1 for item in candidates if str(item.get("source", "")) == "web:12321"),
        },
    }
    # 只有 Bing 带 query 语义；它挂了就等于本轮没在轮询，日志里必须说清楚
    keywords_effective = bing_ok
    if not keywords_effective:
        logger.warning(
            "Bing 采集不可用（%s），本轮 keywords=%s 未生效：chinanews/12321 与关键词无关",
            BING_DIAG["reason"] or "无结果",
            queries,
        )

    payload = json.loads(KB_JSON.read_text(encoding="utf-8"))
    entries = payload["entries"]
    # 去重键 = URL（老条目没有该字段，留空）+「剥掉标题前缀后」的 content_hash。
    # 只比 content_hash 会漏掉「纯正文 vs 标题+正文」这种同一篇文章的两种写法。
    existing_keys = set()
    existing_scripts = set()
    for entry in entries:
        existing_keys |= _dedupe_keys(entry)
        existing_scripts.add(str(entry.get("scam_script", "")))

    # 运行期不写 JSON 时，数据库里已有的条目也应计为重复，避免虚报「新增」
    if write_db:
        try:
            from api.database import SessionLocal, init_db
            from api.models import AntifraudKB

            init_db()
            with SessionLocal() as db:
                rows = db.query(AntifraudKB.content_hash, AntifraudKB.scam_script, AntifraudKB.scene).all()
                for digest, script, scene in rows:
                    existing_keys.add(digest)
                    existing_keys |= _dedupe_keys(
                        {"title": scene, "scene": scene, "scam_script": script, "url": ""}
                    )
                    existing_scripts.add(str(script or ""))
        except Exception:
            pass

    next_no = _next_id(entries)

    inserted_items: List[Dict[str, Any]] = []
    # items 含**全部候选**（含重复），用 status 区分，前端才能看到「抓到了但没新增」的明细
    items: List[Dict[str, Any]] = []
    duplicates = 0
    for item in candidates:
        keys = _dedupe_keys(item)
        script = str(item["scam_script"])
        if keys & existing_keys or script in existing_scripts:
            duplicates += 1
            items.append(
                {
                    "title": item["title"],
                    "source": item["source"],
                    "url": item.get("url", ""),
                    "status": "duplicate",
                    "category": item["category"],
                    "risk_level": item["risk_level"],
                }
            )
            continue
        entry = {
            "id": "AF-{:04d}".format(next_no),
            "title": item["title"],
            "content": item["content"],
            "category": item["category"],
            "scene": item["scene"],
            "scam_script": item["scam_script"],
            "risk_level": item["risk_level"],
            "counter_strategy": item["counter_strategy"],
            "keywords": item["keywords"],
            "source": item["source"],
            "url": item.get("url", ""),
        }
        existing_keys |= keys
        existing_scripts.add(script)
        next_no += 1
        inserted_items.append(entry)
        items.append(
            {
                "title": item["title"],
                "source": item["source"],
                "url": item.get("url", ""),
                "status": "inserted",
                "category": item["category"],
                "risk_level": item["risk_level"],
            }
        )

    if inserted_items and write_json:
        entries.extend(inserted_items)
        payload["entries"] = entries
        payload["count"] = len(entries)
        payload["categories"] = sorted({e["category"] for e in entries})
        KB_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    db_inserted = 0
    if inserted_items and write_db:
        try:
            from api.database import SessionLocal, init_db
            from api.models import AntifraudKB

            init_db()
            with SessionLocal() as db:
                known = {row[0] for row in db.query(AntifraudKB.content_hash).all()}
                for entry in inserted_items:
                    digest = content_hash(entry["scene"], entry["scam_script"])
                    if digest in known:
                        continue
                    db.add(
                        AntifraudKB(
                            entry_id=entry["id"],
                            scene=entry["scene"],
                            category=entry["category"],
                            risk_level=entry["risk_level"],
                            scam_script=entry["scam_script"],
                            counter_strategy=entry["counter_strategy"],
                            keywords=entry["keywords"],
                            content_hash=digest,
                            source=entry.get("source", "web"),
                        )
                    )
                    known.add(digest)
                    db_inserted += 1
                db.commit()
        except Exception:
            db_inserted = 0

    rag_added = 0
    if inserted_items and refresh_rag:
        try:
            from modules.agent import rag_store

            store = rag_store.get_store()
            for entry in inserted_items:
                store.add_entry(
                    scene=entry["scene"],
                    scam_script=entry["scam_script"],
                    counter_strategy=entry["counter_strategy"],
                    category=entry["category"],
                    risk_level=entry["risk_level"],
                    keywords=entry["keywords"],
                )
                rag_added += 1
        except Exception:
            rag_added = 0

    # 轮次状态落盘：只在真正会落库的调用里写（单测 / 只读探测不污染状态文件）
    if next_index is not None and (write_json or write_db):
        _save_state(next_index)

    return {
        "fetched": fetched,
        "fetched_raw": fetched_raw,
        "dropped": dropped,
        "dropped_titles": dropped_titles,
        "chain": chain,
        "inserted": len(inserted_items),
        "duplicates": duplicates,
        "items": items,
        "source": source,
        "queries": queries,
        # Bing 挂了 = 本轮没在轮询（另两个源与 query 无关），前端/日志据此别宣称「已换关键词」
        "keywords_effective": keywords_effective,
        "sources": sources,
        "article_tried": article_tried,
        "article_ok": article_ok,
        "article_ms": article_ms,
        # 跳过明细（不进 items）：前端用它解释「抓了 N 条为什么只入库 M 条」
        "skipped": {
            "nocategory": skipped_nocategory,
            "nobody": skipped_no_body,
            "visual": skipped_visual,
        },
        "skipped_no_body": skipped_no_body,
        "skipped_nocategory": skipped_nocategory,
        "skipped_visual": skipped_visual,
        "db_inserted": db_inserted,
        "rag_added": rag_added,
        "total": len(entries),
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="联网采集最新反诈案例并去重入库")
    parser.add_argument("--query", default=None, help="显式指定检索词；不传则按 QUERY_POOL 轮询")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--write-json", action="store_true", help="把新增条目写回 data/antifraud_kb.json（CI 用）")
    parser.add_argument("--no-db", action="store_true")
    args = parser.parse_args()

    result = harvest(
        query=args.query,
        limit=args.limit,
        use_llm=args.use_llm,
        write_json=args.write_json,
        write_db=not args.no_db,
    )
    print(json.dumps({k: v for k, v in result.items() if k != "items"}, ensure_ascii=False, indent=2))
    for item in result["items"][:10]:
        print("  [{}] {}".format(item.get("status"), item.get("title", "")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
