"""破相 PoXiang · 联网采集最新反诈案例（供 API 与 GitHub Actions 共用）。

流程：
1. 抓取：按 ``SOURCE_CHAIN`` 顺序从公开源取**真实**新闻条目
   （Bing 新闻 RSS / 中国新闻网法治 RSS / 12321 举报中心预警）。
   每条都带真实链接与来源；一个都没抓到就返回 0 条，绝不用模板补齐。
2. 结构化：有 OPENAI_API_KEY 且开启 --use-llm 时用大模型提炼；
   否则走规则引擎（分类关键词匹配 + 风险判定 + 反制模板）。
3. 去重入库：复用 content_hash 唯一逻辑写入 JSON 与数据库，并热更新 RAG 内存索引。

CLI：
    python scripts/web_harvest_kb.py --query "AI换脸 视频诈骗" --limit 8 --write-json
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urljoin, urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

KB_JSON = PROJECT_ROOT / "data" / "antifraud_kb.json"
DEFAULT_QUERY = "电信网络诈骗 案例 警方"

CATEGORY_RULES = [
    ("AI换脸与拟声冒充", ["换脸", "拟声", "AI换脸", "数字人", "合成", "视频会议"]),
    ("屏幕共享与远程控制", ["屏幕共享", "共享屏幕", "远程控制", "会议软件"]),
    ("冒充公检法", ["公检法", "公安", "警察", "检察院", "法院", "洗钱"]),
    ("冒充老板与财务转账", ["老板", "财务", "CEO", "高管", "货款", "合同"]),
    ("熟人借钱与换号诈骗", ["熟人", "亲友", "子女", "借钱", "换号"]),
    ("杀猪盘与虚假投资", ["投资", "杀猪盘", "理财", "裸聊", "相亲"]),
    ("刷单返利与兼职", ["刷单", "返利", "兼职"]),
    ("冒充客服退款与理赔", ["客服", "退款", "理赔", "快递"]),
    ("验证码与账户盗刷", ["验证码", "盗刷", "短信"]),
    ("贷款征信与校园贷", ["贷款", "征信", "校园贷"]),
]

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

# ---------------------------------------------------------------------------
# 抓取层：真实公开源（按顺序尝试，抓不到就 0 条，不做任何模板补齐）
# ---------------------------------------------------------------------------

BING_NEWS = "https://www.bing.com/news/search"
CHINANEWS_FZ = "https://www.chinanews.com.cn/rss/fz.xml"
WARN_12321 = "https://www.12321.cn/warn"

# 源标识顺序
SOURCE_CHAIN = ["bing", "chinanews", "12321"]

# 泛词 query 会混进「刑辩律师软文」，按关键词剔除（「委托」不列，避免误杀「受害人委托他人转账」类合法新闻）
BLACKLIST = ["律师", "辩护", "不起诉", "律所"]

# 「案件报道」vs「工作宣传」判据：宣传稿（各地反诈工作动态）不是诈骗场景，
# 入库会把「刷单垫付」这类 query 顶到「反诈宣传」上，入库前先按此筛掉。
CASE_HINTS = (
    "案例", "抓获", "获刑", "判刑", "被骗", "损失", "挽损", "追回",
    "预警", "劝阻", "作案", "嫌疑人", "团伙", "立案", "侦破", "破获", "涉案", "判决",
    "警方", "拦下", "非法集资", "诱导投资", "虚假",
)
PROMO_HINTS = (
    "宣传", "筑牢", "防线", "守护", "公约", "手册", "讲座", "进社区", "进校园",
    "活动", "启动", "部署", "培训", "签约", "共建", "前哨", "温度", "常态化", "自律",
)


def _case_decision(doc: Dict[str, str]) -> tuple:
    """返回 (keep: bool, reason: str)。

    12321 是反诈举报受理中心的官方警示栏，条目形态本就是「提醒 + 骗术拆解」，
    跟新闻站的宣传稿不是一类东西，**整源豁免案例判定**（用案例词表卡它属于用错尺子）。
    """
    if doc.get("source") == "web:12321":
        return True, "12321 反诈专项源豁免"
    text = _clean(doc.get("title")) + " " + _clean(doc.get("body"))
    hits_case = sum(1 for word in CASE_HINTS if word in text)
    hits_promo = sum(1 for word in PROMO_HINTS if word in text)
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
_HEADERS = {"User-Agent": _USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9"}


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


def _rss_items(xml: str) -> List[str]:
    return re.findall(r"<item[^>]*>([\s\S]*?)</item>", xml, re.I)


def _rss_tag(raw: str, tag: str) -> str:
    match = re.search(r"<{}[^>]*>(.*?)</{}>".format(tag, tag), raw, re.S | re.I)
    if not match:
        return ""
    return _strip_tags(_html.unescape(match.group(1)))


def _rss_raw_tag(raw: str, tag: str) -> str:
    """取标签原始文本（不剥标签），用于需要保留 URL 的场景。"""
    match = re.search(r"<{}[^>]*>(.*?)</{}>".format(tag, tag), raw, re.S | re.I)
    return _html.unescape(match.group(1).strip()) if match else ""


def search_bing_news(query: str, limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """Bing 新闻 RSS：主源。返回真实条目，失败或无结果返回 None。"""
    try:
        resp = _get(BING_NEWS, {"q": query, "format": "rss"})
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    xml = _decode(resp)

    docs: List[Dict[str, str]] = []
    for raw in _rss_items(xml):
        title = _rss_tag(raw, "title")
        body = _rss_tag(raw, "description") or _rss_tag(raw, "News:Description")
        if not title:
            continue
        text = title + " " + body
        if any(word in text for word in BLACKLIST):
            continue
        # 解出 apiclick 里的真实地址：先去 &amp; 实体，再取 url 参数
        link_raw = _rss_raw_tag(raw, "link")
        url = link_raw
        try:
            parsed = parse_qs(urlparse(link_raw).query)
            real = (parsed.get("url") or [""])[0]
            if real:
                url = real
        except Exception:
            pass
        published = _rss_tag(raw, "pubDate")
        source_name = _rss_tag(raw, "News:Source") or "Bing新闻"
        docs.append(
            {
                "title": title[:120],
                "body": (body or title)[:400],
                "source": "web:bing",
                "url": url,
                "published": published,
                "publisher": source_name,
            }
        )
        if len(docs) >= limit:
            break
    return docs or None


def fetch_chinanews_fz(limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """中国新闻网·法治 RSS：长期源，固定 URL。只收与反诈相关的条目。"""
    try:
        resp = _get(CHINANEWS_FZ)
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    xml = _decode(resp)

    docs: List[Dict[str, str]] = []
    for raw in _rss_items(xml):
        title = _rss_tag(raw, "title")
        body = _rss_tag(raw, "description") or _rss_tag(raw, "content:encoded")
        if not title:
            continue
        text = title + " " + body
        if not any(hint in text for hint in FRAUD_HINTS):
            continue
        if any(word in text for word in BLACKLIST):
            continue
        url = _rss_raw_tag(raw, "link")
        docs.append(
            {
                "title": title[:120],
                "body": (body or title)[:400],
                "source": "web:chinanews",
                "url": url,
                "published": _rss_tag(raw, "pubDate"),
            }
        )
        if len(docs) >= limit:
            break
    return docs or None


def fetch_12321_warn(limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """12321 网络不良与垃圾信息举报中心·预警：官方源，列表页解析 <a> 标题 + 链接。

    该页为 jQuery 渲染，文章标题在 ``<a>`` 的 title 属性里（内文是缩略图），
    因此直接抓 ``href="…aid=…"`` + ``title="…"`` 的组合。
    """
    try:
        resp = _get(WARN_12321)
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    page = _decode(resp)

    docs: List[Dict[str, str]] = []
    pattern = re.compile(
        r'<a\b[^>]*?href="([^"]*?aid=[^"]*?)"[^>]*?title="([^"]+)"',
        re.I,
    )
    for href, raw_title in pattern.findall(page):
        title = _clean(_html.unescape(raw_title))
        if not title:
            continue
        url = urljoin(WARN_12321, _html.unescape(href.strip()))
        docs.append(
            {
                "title": title[:120],
                "body": title[:400],
                "source": "web:12321",
                "url": url,
                "published": "",
            }
        )
        if len(docs) >= limit:
            break
    return docs or None


def _clean(text: Any) -> str:
    text = re.sub(r"[\u0000-\u001f\u007f]", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _category_of(text: str) -> str:
    """按命中关键词数量打分取最高；通用词不再抢占具体分类。"""
    text_low = (text or "").lower()
    best_category = ""
    best_score = 0
    for category, words in CATEGORY_RULES:
        score = sum(1 for word in words if word.lower() in text_low)
        if score > best_score:
            best_score = score
            best_category = category
    return best_category or "AI换脸与拟声冒充"


def _risk_of(text: str) -> str:
    return "high" if any(word in text for word in RISK_HIGH_WORDS) else "medium"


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
    return hashlib.sha256((scene.strip() + "|" + script.strip()).encode("utf-8")).hexdigest()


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
                category = _clean(item.get("category")) or _category_of(scene + script)
                risk = _clean(item.get("risk")).lower()
                built.append(
                    {
                        "title": _clean(doc["title"]),
                        "content": _clean(doc["body"]),
                        "scene": scene[:60],
                        "scam_script": script[:400],
                        "category": category if category in {c[0] for c in CATEGORY_RULES} else _category_of(scene),
                        "risk_level": risk if risk in {"high", "medium", "low"} else _risk_of(script),
                        "counter_strategy": _clean(item.get("counter"))[:300] or COUNTER_TEMPLATES[_category_of(scene)],
                        "keywords": [str(k)[:12] for k in (item.get("keywords") or [])][:6]
                        or _keywords_of(scene + script),
                        "source": doc["source"] + "+llm",
                    }
                )
            if built:
                return built

    built = []
    for doc in docs:
        text = doc["title"] + " " + doc["body"]
        category = _category_of(text)
        body = doc["body"]
        script = body[:400] if len(body) >= 20 else ("{}，诱导受害人转账或提供验证码。".format(doc["title"]))[:400]
        built.append(
            {
                "title": doc["title"][:80],
                "content": body[:300],
                "scene": doc["title"][:60],
                "scam_script": script,
                "category": category,
                "risk_level": _risk_of(text),
                "counter_strategy": COUNTER_TEMPLATES[category],
                "keywords": _keywords_of(text),
                "source": doc["source"],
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


def harvest(
    query: str = DEFAULT_QUERY,
    limit: int = 8,
    use_llm: bool = False,
    write_json: bool = True,
    write_db: bool = True,
    refresh_rag: bool = True,
) -> Dict[str, Any]:
    """执行一次真实采集；返回 {fetched, chain, inserted, duplicates, ...}。

    ``chain`` 记录每个源的成败与条数（如 ``["web:bing:12", "web:chinanews:6"]``）；
    一个源都没抓到就返回 ``inserted=0``，不做任何模板补齐。
    """
    started = time.time()

    collected: List[Dict[str, str]] = []
    seen_titles = set()
    for name in SOURCE_CHAIN:
        if name == "bing":
            docs = search_bing_news(query, limit)
        elif name == "chinanews":
            docs = fetch_chinanews_fz(limit)
        elif name == "12321":
            docs = fetch_12321_warn(limit)
        else:
            docs = None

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
    # 三源各抓 limit 条，必须全部参与结构化：原 build_entries(collected, limit, ...) 内部的
    # docs[:limit] 只取前 limit 条，会把 chinanews / 12321 的条目静默丢弃，而 chain 仍显示各源条数。
    # 这里把 build 上限设为已收条数，让每个源都真正产出。
    build_limit = len(collected) or limit
    candidates = build_entries(collected, build_limit, use_llm) if collected else []
    # chain 记「每源真正产出的条目数」（按 candidate 的来源分组），不再是抓取原始条数，
    # 保证前端看到的「来源:条数」与实际入库来源一致。
    chain: List[str] = []
    for name in SOURCE_CHAIN:
        count = sum(
            1 for item in candidates if str(item.get("source", "")).split("+")[0] == "web:{}".format(name)
        )
        if count:
            chain.append("web:{}:{}".format(name, count))
    source = "+".join(chain) if chain else "web:none"

    payload = json.loads(KB_JSON.read_text(encoding="utf-8"))
    entries = payload["entries"]
    existing = {content_hash(e["scene"], e["scam_script"]) for e in entries}

    # 运行期不写 JSON 时，数据库里已有的条目也应计为重复，避免虚报「新增」
    if write_db:
        try:
            from api.database import SessionLocal, init_db
            from api.models import AntifraudKB

            init_db()
            with SessionLocal() as db:
                existing |= {row[0] for row in db.query(AntifraudKB.content_hash).all()}
        except Exception:
            pass

    next_no = _next_id(entries)

    inserted_items: List[Dict[str, Any]] = []
    duplicates = 0
    for item in candidates:
        digest = content_hash(item["scene"], item["scam_script"])
        if digest in existing:
            duplicates += 1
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
        }
        existing.add(digest)
        next_no += 1
        inserted_items.append(entry)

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

    return {
        "fetched": fetched,
        "fetched_raw": fetched_raw,
        "dropped": dropped,
        "dropped_titles": dropped_titles,
        "chain": chain,
        "inserted": len(inserted_items),
        "duplicates": duplicates,
        "items": inserted_items,
        "source": source,
        "db_inserted": db_inserted,
        "rag_added": rag_added,
        "total": len(entries),
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="联网采集最新反诈案例并去重入库")
    parser.add_argument("--query", default=DEFAULT_QUERY)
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
    for item in result["items"][:5]:
        print("  + {} {}".format(item["id"], item["scene"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
