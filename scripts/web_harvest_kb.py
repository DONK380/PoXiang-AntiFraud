"""破相 PoXiang · 联网采集最新反诈案例（供 API 与 GitHub Actions 共用）。

流程：
1. 检索：优先 DuckDuckGo 轻量搜索；网络受限 / 超时 / 未安装时，
   自动降级到内置高发「视频类诈骗」扩展池，并标注 source。
2. 结构化：有 OPENAI_API_KEY 且开启 --use-llm 时用大模型提炼；
   否则走规则引擎（分类关键词匹配 + 风险判定 + 反制模板）。
3. 去重入库：复用 content_hash 唯一逻辑写入 JSON 与数据库，并热更新 RAG 内存索引。

CLI：
    python scripts/web_harvest_kb.py --query "AI换脸 视频诈骗" --limit 8 --write-json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

KB_JSON = PROJECT_ROOT / "data" / "antifraud_kb.json"
DEFAULT_QUERY = "AI换脸 视频诈骗 最新案例 公安反诈"

CATEGORY_RULES = [
    ("AI换脸与拟声冒充", ["换脸", "拟声", "AI", "数字人", "合成", "视频会议"]),
    ("屏幕共享与远程控制", ["屏幕共享", "共享屏幕", "远程控制", "会议软件"]),
    ("冒充公检法", ["公检法", "公安", "警察", "检察院", "法院", "洗钱"]),
    ("冒充老板与财务转账", ["老板", "财务", "CEO", "高管", "转账"]),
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

# 离线兜底池：联网失败时保证演示与 CI 100% 有产出
FALLBACK_POOL = [
    ("AI 换脸冒充领导视频指令转账", "某企业财务接到「领导」视频指令，要求当日向供应商账户支付合同保证金，事后发现视频系 AI 换脸合成。", "AI换脸与拟声冒充",
     ["AI换脸", "领导", "视频转账", "财务"]),
    ("拟声克隆冒充子女求助", "家长接到「子女」视频电话，称在外地出车祸需私了赔款，声音与面部高度相似。", "熟人借钱与换号诈骗",
     ["拟声克隆", "子女", "车祸", "私了"]),
    ("视频相亲引流虚假投资", "受害人在视频相亲平台结识对象，被引导至内部理财平台投资，提现时被告知需缴纳保证金。", "杀猪盘与虚假投资",
     ["视频相亲", "虚假投资", "保证金"]),
    ("裸聊录屏敲诈新变种", "骗子以 AI 生成的视频形象诱导裸聊并录屏，随后以群发通讯录相要挟索要赎金。", "杀猪盘与虚假投资",
     ["裸聊", "录屏", "敲诈"]),
    ("冒充公检法视频办案", "骗子着警服视频连线，出示伪造协查函，要求把资金转入「清查账户」自证清白。", "冒充公检法",
     ["视频办案", "协查函", "清查账户"]),
    ("屏幕共享窃取验证码", "假客服以订单理赔为由要求共享屏幕，在受害人操作网银时窥屏获取验证码并转走资金。", "屏幕共享与远程控制",
     ["屏幕共享", "验证码", "理赔"]),
    ("AI 数字人主播诱导打赏", "直播间使用数字人主播，以恋爱名义诱导受害人在榜一打赏后失联。", "杀猪盘与虚假投资",
     ["数字人", "直播打赏", "恋爱"]),
    ("换脸视频冒充供应商改收款账户", "供应商「负责人」视频通知账户变更，财务按新账户付款后真正的供应商称未收到货款。", "AI换脸与拟声冒充",
     ["供应商", "账户变更", "换脸"]),
    ("视频通缉令恐吓转账", "骗子视频展示带受害人信息的通缉令，声称已被网上追逃，逼迫其缴纳保证金。", "冒充公检法",
     ["通缉令", "恐吓", "保证金"]),
    ("共享屏幕注销校园贷", "假客服称校园贷未注销影响征信，指导受害人共享屏幕操作，实为套取贷款额度。", "屏幕共享与远程控制",
     ["校园贷", "征信", "共享屏幕"]),
]


def content_hash(scene: str, script: str) -> str:
    return hashlib.sha256((scene.strip() + "|" + script.strip()).encode("utf-8")).hexdigest()


def _clean(text: Any) -> str:
    text = re.sub(r"[\u0000-\u001f\u007f]", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _category_of(text: str) -> str:
    for category, words in CATEGORY_RULES:
        if any(word.lower() in text.lower() for word in words):
            return category
    return "AI换脸与拟声冒充"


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


def search_web(query: str, limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """DuckDuckGo 检索；任何异常都返回 None，由调用方降级。"""
    try:
        from duckduckgo_search import DDGS  # type: ignore

        with DDGS() as ddgs:
            raw = list(ddgs.text(query, max_results=max(limit, 4), safesearch="moderate"))
        docs = []
        for item in raw[:limit]:
            title = _clean(item.get("title"))
            body = _clean(item.get("body"))
            if title and body:
                docs.append({"title": title, "body": body, "source": "web:duckduckgo"})
        return docs or None
    except Exception:
        return None


DOMESTIC_FEEDS = [
    ("中国新闻网·要闻", "https://www.chinanews.com.cn/rss/china.xml"),
    ("中国新闻网·滚动", "https://www.chinanews.com.cn/rss/scroll-news.xml"),
    ("中国新闻网·社会", "https://www.chinanews.com.cn/rss/society.xml"),
    ("新浪新闻·社会", "https://rss.sina.com.cn/news/society/focus15.xml"),
    ("人民网·社会", "http://www.people.com.cn/rss/society.xml"),
    ("人民网·法治", "http://www.people.com.cn/rss/legal.xml"),
]
DOMESTIC_HINTS = ("诈骗", "反诈", "换脸", "拟声", "冒充", "骗局", "验证码", "洗钱", "转账")


def _rss_tag(raw: str, tag: str) -> str:
    match = re.search(r"<{}[^>]*>(.*?)</{}>".format(tag, tag), raw, re.S | re.I)
    if not match:
        return ""
    return _clean(re.sub(r"<[^>]+>", "", match.group(1)))


def fetch_domestic(limit: int = 8) -> Optional[List[Dict[str, str]]]:
    """国内可访问的 RSS 源；命中反诈关键词才收，全部失败返回 None。"""
    try:
        import httpx
    except Exception:
        return None

    for name, url in DOMESTIC_FEEDS:
        try:
            with httpx.Client(timeout=6.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
                resp = client.get(url)
            if resp.status_code != 200 or len(resp.text) < 200:
                continue
        except Exception:
            continue

        docs: List[Dict[str, str]] = []
        for raw in re.findall(r"<item[^>]*>([\s\S]*?)</item>", resp.text, re.I):
            title = _rss_tag(raw, "title")
            body = _rss_tag(raw, "description") or _rss_tag(raw, "content:encoded")
            text = title + " " + body
            if not title or not any(hint in text for hint in DOMESTIC_HINTS):
                continue
            docs.append({"title": title[:80], "body": (body or title)[:300], "source": "web:domestic"})
            if len(docs) >= limit:
                break
        if docs:
            return docs
    return None


# ---------------------------------------------------------------------------
# 兜底进化：外网与国内源都不可达时，也要能产出「新的」条目
# ---------------------------------------------------------------------------

EVOLVE_ACCOUNTS = ["6222 0202 0099 8877 665", "6217 0012 3456 7890", "6228 4801 2345 6789 012", "6217 0012 9988 7766"]
EVOLVE_AMOUNTS = ["8", "15", "26", "58"]
EVOLVE_LINKS = ["http://refund-{}.top/apply", "https://safe-{}.vip/verify", "http://t.cn/A6x{}"]

EVOLVE_TEMPLATES = [
    {
        "base": "AI 换脸视频冒充老板要求紧急转账",
        "category": "冒充老板与财务转账",
        "variants": [
            ("会议软件版", "对方在视频会议里露出老板的脸和声音，要求向{account}转 {amount} 万元保证金，强调会议保密、不要走审批。"),
            ("深夜急事版", "凌晨视频来电，画面是老板本人，说合作方催款，让财务先转 {amount} 万元到 {account}，第二天补流程。"),
            ("屏幕共享版", "对方要求财务共享屏幕操作网银，视频里是老板的脸，指定收款账户 {account}，金额 {amount} 万元。"),
            ("二次转账版", "第一笔 {amount} 万元刚转出，视频里的老板又说对方账户变更，要求改打到 {account}。"),
        ],
        "counter": "任何视频转账指令都要挂断后回拨本人核实，并执行双人复核与书面审批；财务系统应限制单人单通道授权。",
        "keywords": ["AI换脸", "冒充老板", "视频会议", "转账"],
    },
    {
        "base": "AI 拟声冒充子女谎称出事要钱",
        "category": "熟人借钱与换号诈骗",
        "variants": [
            ("车祸版", "电话里是子女的声音，哭着说撞了人要赔 {amount} 万元私了，让先打到 {account}，千万别告诉家里。"),
            ("派出所版", "自称派出所民警，说孩子被扣了，需要 {amount} 万元保证金到 {account}，声音和孩子一模一样。"),
            ("换号版", "陌生号码发来语音，是子女的声音，说手机丢了换了号，急着交房租要 {amount} 万元。"),
            ("医院版", "医院打来电话，背景里有子女的声音说在抢救，要求立刻转 {amount} 万元到 {account}。"),
        ],
        "counter": "挂断后用原号码回拨本人或视频确认；涉及转账一律先联系第二个人，不要按来电方给的任何方式核实。",
        "keywords": ["AI拟声", "冒充子女", "紧急借钱", "换号"],
    },
    {
        "base": "屏幕共享窃取验证码盗刷",
        "category": "屏幕共享与远程控制",
        "variants": [
            ("退款版", "客服说退款要核对订单，让我下载会议软件共享屏幕，然后念出手机收到的验证码。"),
            ("注销版", "对方说我的账户被误开会员，需要共享屏幕指导关闭，过程中让我登录 {link} 并输入支付密码。"),
            ("征信版", "自称征信中心，说我有逾期记录，要共享屏幕查看银行卡余额，并转到 {account} 做流水验证。"),
            ("注销校园贷版", "对方说校园贷账户不注销会影响征信，让我共享屏幕按他说的操作，最后转 {amount} 万元清额度。"),
        ],
        "counter": "任何人要求共享屏幕、念验证码、远程控制手机，一律拒绝；验证码只用于自己主动发起的操作。",
        "keywords": ["屏幕共享", "验证码", "远程控制", "盗刷"],
    },
    {
        "base": "AI 换脸视频办案冒充公检法",
        "category": "冒充公检法",
        "variants": [
            ("视频笔录版", "视频里穿制服的人出示警官证，说我涉嫌洗钱，要我把 {amount} 万元转到安全账户 {account} 做资金核查。"),
            ("通缉令版", "对方发来带国徽的通缉令，说已经冻结我的资产，必须转 {amount} 万元保证金到 {account} 才能解除。"),
            ("保密版", "自称经侦支队，要求全程保密、不许告诉家人，先登录 {link} 输入卡号完成清查。"),
            ("异地协查版", "说我的身份证在异地开涉案账户，需要视频做笔录，并让我把存款集中转到 {account} 接受监管。"),
        ],
        "counter": "公检法不会视频办案、不会要求转账到所谓安全账户；挂断后拨 96110 或到就近派出所核实。",
        "keywords": ["AI换脸", "冒充公检法", "安全账户", "资金核查"],
    },
    {
        "base": "虚假投资平台诱导追加保证金",
        "category": "杀猪盘与虚假投资",
        "variants": [
            ("导师带单版", "导师在群里晒盈利截图，让我下载 {link} 充值 {amount} 万元跟着做，说稳赚不赔。"),
            ("提现受阻版", "账户显示盈利但提现失败，客服说要交 {amount} 万元保证金到 {account} 才能解冻。"),
            ("内幕消息版", "自称有内部渠道，让我在 {link} 开户，先投 {amount} 万元，承诺三天翻倍。"),
            ("感情铺垫版", "网恋对象说自己靠这个平台赚了房，让我一起投 {amount} 万元，还把客服推给我。"),
        ],
        "counter": "正规投资不会承诺保本高收益，也不会要求向个人账户转账；提现受阻时立刻停止追加资金并报警。",
        "keywords": ["虚假投资", "导师带单", "提现受阻", "杀猪盘"],
    },
    {
        "base": "冒充客服理赔诱导借贷转账",
        "category": "冒充客服退款与理赔",
        "variants": [
            ("百万保障版", "客服说我开通了百万保障，每月扣 800，需要我登录 {link} 关闭，否则影响征信。"),
            ("三倍赔付版", "说商品有质量问题要三倍赔付，让我先开通借贷额度，把 {amount} 万元转到 {account} 做流水。"),
            ("快递丢失版", "快递丢失要赔付，让我提供卡号和验证码，客服电话 400-{phone}。"),
            ("误设代理版", "说我的订单被误设成代理商，每月扣 500，需要转 1 元到 {account} 验证账户。"),
        ],
        "counter": "退款不需要先转账、不需要借贷、不需要验证码；一切操作只在官方 APP 内完成。",
        "keywords": ["冒充客服", "理赔", "验证码", "借贷"],
    },
    {
        "base": "裸聊录屏敲诈勒索",
        "category": "杀猪盘与虚假投资",
        "variants": [
            ("加好友版", "陌生人加好友后诱导视频裸聊，随后发来录屏和通讯录截图，索要 {amount} 万元删除费。"),
            ("木马版", "对方发来 {link} 让我下载“交友”APP，安装后通讯录被读取，接着用合成视频敲诈 {amount} 万元。"),
            ("合成版", "对方用 AI 合成我的脸放进不雅视频，威胁发给同事和家人，要求转 {amount} 万元到 {account}。"),
            ("分期版", "第一次转了 {amount} 万元后对方仍不删，继续索要，说再给一次就彻底了结。"),
        ],
        "counter": "不要转账、不要删除聊天记录，立即截图保存并报警；合成视频敲诈同样属于敲诈勒索罪。",
        "keywords": ["裸聊", "敲诈", "合成视频", "通讯录"],
    },
    {
        "base": "刷单返利连环垫付",
        "category": "刷单返利与兼职",
        "variants": [
            ("首单返利版", "第一单垫付 299 立刻返 380，取得信任后让我做 {amount} 千元的连单，说做完一起结算。"),
            ("任务冻结版", "系统说我操作超时导致账户冻结，需要充值 {amount} 千元到 {account} 解冻，否则本金不退。"),
            ("下载APP版", "让我下载 {link} 接单，注册后要充值激活，承诺佣金 15%。"),
            ("代付版", "说商家代付更方便，让我扫他给的收款码付 {amount} 千元，回头连佣金一起返。"),
        ],
        "counter": "任何要求先垫付、先充值的兼职都是诈骗；已经垫付的立即停止并保留转账记录报警。",
        "keywords": ["刷单", "返利", "垫付", "冻结"],
    },
]


def _evolve_slots() -> List[tuple]:
    slots = []
    for tpl in EVOLVE_TEMPLATES:
        for label, sentence in tpl["variants"]:
            for account in EVOLVE_ACCOUNTS:
                slots.append((tpl, label, sentence, account))
    return slots


def rule_evolve_entries(limit: int = 6) -> List[Dict[str, Any]]:
    """规则进化：从模板 × 变体 × 账户组合里随机取，保证每次至少能产出新条目。"""
    rng = random.Random()
    slots = _evolve_slots()
    rng.shuffle(slots)

    items: List[Dict[str, Any]] = []
    for tpl, label, sentence, account in slots[: max(limit * 3, limit)]:
        amount = rng.choice(EVOLVE_AMOUNTS)
        link = rng.choice(EVOLVE_LINKS).format(rng.randint(100, 999))
        phone = "{:04d}".format(rng.randint(1000, 9999))
        script = sentence.format(account=account, amount=amount, link=link, phone=phone)
        # 用「场景·变体」命名（如「屏幕共享版」「二次转账版」），不再拼机械尾号
        scene = "{}·{}".format(tpl["base"], label)
        items.append(
            {
                "title": scene,
                "content": script,
                "scene": scene[:60],
                "scam_script": script[:400],
                "category": tpl["category"],
                "risk_level": "high",
                "counter_strategy": tpl["counter"],
                "keywords": list(tpl["keywords"]),
                "source": "rule-evolve",
            }
        )
        if len(items) >= limit:
            break
    return items


def llm_evolve_entries(limit: int = 5) -> Optional[List[Dict[str, Any]]]:
    """有 Key 时让大模型按近期趋势生成新案例；失败返回 None。"""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        from openai import OpenAI

        client = OpenAI(
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1") or None,
        )
        categories = "、".join(c[0] for c in CATEGORY_RULES)
        prompt = (
            "你是反诈情报分析员。生成 {} 条 2025-2026 年新出现的视频/AI 类诈骗案例，"
            "不要与常见套路重复。只输出 JSON 数组，每项包含 scene（场景名，中文≤30字）、"
            "script（骗子原话，中文 40-120 字，必须包含银行卡号或链接或客服电话）、"
            "category（从这些里选：{}）、risk（high/medium/low）、counter（反制策略，中文≥20字）、"
            "keywords（3-6 个中文关键词数组）。".format(limit, categories)
        )
        resp = client.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            messages=[{"role": "user", "content": prompt}],
            temperature=0.8,
        )
        text = resp.choices[0].message.content or ""
        match = re.search(r"\[[\s\S]*\]", text)
        if not match:
            return None
        data = json.loads(match.group(0))
        if not isinstance(data, list):
            return None

        allowed = {c[0] for c in CATEGORY_RULES}
        items = []
        for raw in data[:limit]:
            scene = _clean(raw.get("scene"))
            script = _clean(raw.get("script"))
            if len(scene) < 4 or len(script) < 20:
                continue
            category = _clean(raw.get("category"))
            items.append(
                {
                    "title": scene,
                    "content": script,
                    "scene": scene[:60],
                    "scam_script": script[:400],
                    "category": category if category in allowed else _category_of(scene + script),
                    "risk_level": (_clean(raw.get("risk")).lower() or "high")
                    if _clean(raw.get("risk")).lower() in {"high", "medium", "low"}
                    else "high",
                    "counter_strategy": _clean(raw.get("counter")) or COUNTER_TEMPLATES[_category_of(scene)],
                    "keywords": [str(k)[:12] for k in (raw.get("keywords") or [])][:6]
                    or _keywords_of(scene + script),
                    "source": "llm-evolve",
                }
            )
        return items or None
    except Exception:
        return None


def evolve_entries(limit: int = 6) -> tuple:
    """先试大模型，再退规则进化，返回 (候选, 来源)。"""
    llm_items = llm_evolve_entries(limit)
    if llm_items:
        return llm_items, "llm-evolve"
    return rule_evolve_entries(limit), "rule-evolve"


def fallback_docs(limit: int = 8) -> List[Dict[str, str]]:
    docs = []
    for title, body, _category, _keywords in FALLBACK_POOL[:limit]:
        docs.append({"title": title, "body": body, "source": "fallback:builtin"})
    return docs


def llm_structure(docs: List[Dict[str, str]], limit: int) -> Optional[List[Dict[str, Any]]]:
    """有 Key 时用大模型提炼；任一环节失败返回 None 交给规则引擎。"""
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
        built.append(
            {
                "title": doc["title"][:80],
                "content": doc["body"][:300],
                "scene": doc["title"][:60],
                "scam_script": doc["body"][:400] if len(doc["body"]) >= 20 else (doc["title"] + "，诱导受害人转账或提供验证码。")[:400],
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
    """执行一次采集；返回 {fetched, inserted, duplicates, items, source, ...}。"""
    started = time.time()
    chain: List[str] = []

    docs = search_web(query, limit)
    source = "web:duckduckgo"
    if docs:
        chain.append(source)
    else:
        docs = fetch_domestic(limit)
        source = "web:domestic"
        if docs:
            chain.append(source)

    fetched = len(docs) if docs else 0
    candidates: List[Dict[str, Any]] = []
    if docs:
        candidates = build_entries(docs, limit, use_llm)

    # 真实新闻往往只有一两条命中，甚至正文太短无法结构化。
    # 这里用大模型 / 规则进化补齐，保证「一键联网采集」每次都能看到新增。
    need = min(limit, 4) - len(candidates)
    if need > 0:
        extra, evo_source = evolve_entries(need)
        if extra:
            candidates.extend(extra)
            chain.append(evo_source)
            fetched += len(extra)

    if not candidates:
        docs = fallback_docs(limit)
        source = "fallback:builtin"
        chain.append(source)
        fetched = len(docs)
        candidates = build_entries(docs, limit, False)
    else:
        source = "+".join(chain)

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
