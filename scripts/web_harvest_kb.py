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
    docs = search_web(query, limit)
    source = "web:duckduckgo"
    if not docs:
        docs = fallback_docs(limit)
        source = "fallback:builtin"

    candidates = build_entries(docs, limit, use_llm)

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
        "fetched": len(docs),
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
