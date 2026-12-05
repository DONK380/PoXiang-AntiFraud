"""LangGraph 蜜罐反制工作流。

状态机：
    识别诈骗意图 → 检索 ChromaDB 反诈话术 → AI 替身扮演（糊涂老人 / 财务）
    → 正则提取银行卡号 / 收款链接 → 调用 MCP 工具链（威胁情报 + 紧急告警）

设计原则：
- 无 API Key 时自动降级为「RAG 模板答复」，全流程离线可跑；
- 任何节点异常都写入 trace 并继续，不允许整条会话崩溃；
- MCP 调用通过 ``modules.mcp.bridge`` 进行，失败时自动直连本地工具。
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, List, Optional, TypedDict

from modules.agent import rag_store

try:
    from langgraph.graph import END, StateGraph

    LANGGRAPH_AVAILABLE = True
    _LANGGRAPH_ERROR = ""
except Exception as exc:  # pragma: no cover - 仅依赖缺失时触发
    StateGraph = None  # type: ignore[assignment]
    END = "__end__"
    LANGGRAPH_AVAILABLE = False
    _LANGGRAPH_ERROR = "{}: {}".format(type(exc).__name__, exc)

try:
    from modules.mcp import bridge as mcp_bridge

    MCP_BRIDGE_AVAILABLE = True
except Exception:  # bridge 尚未就绪时降级
    mcp_bridge = None  # type: ignore[assignment]
    MCP_BRIDGE_AVAILABLE = False

TZ8_OFFSET_NAME = "UTC+8"

PERSONAS = ["糊涂老人（68 岁，只会用老年机）", "退休教师（说话慢，反复确认）", "公司财务（谨慎，要走审批）"]

INTENT_RULES = [
    ("冒充公检法", ["公安", "警察", "经侦", "检察", "法院", "通缉", "洗钱", "安全账户", "涉案", "拘捕"]),
    ("冒充熟人 / AI 换脸", ["熟人", "老板", "领导", "儿子", "女儿", "同学", "换脸", "视频", "猜猜我是谁", "换号"]),
    ("刷单返利", ["刷单", "返利", "垫付", "任务", "佣金", "连单"]),
    ("虚假投资理财", ["投资", "理财", "导师", "原始股", "收益", "平台", "博彩", "炒币", "内幕"]),
    ("客服退款 / 验证码", ["客服", "退款", "理赔", "验证码", "百万保障", "快递", "三倍赔付"]),
    ("贷款 / 征信", ["贷款", "征信", "解冻", "额度", "校园贷", "清零"]),
    ("招聘 / 兼职", ["招聘", "兼职", "押金", "培训费", "入职"]),
    ("冒充军警 / 政府采购", ["部队", "军警", "采购", "后勤", "供应商"]),
]

CARD_RE = re.compile(r"(?<!\d)((?:\d[ -]?){16,19})(?!\d)")
URL_RE = re.compile(r"(?:https?://|www\.)[^\s，。；、）)】\"']+", re.IGNORECASE)
DOMAIN_RE = re.compile(
    r"(?<![\w.])((?:[A-Za-z0-9-]+\.)+(?:com|cn|net|top|xyz|vip|cc|io|me|shop|site|club|live|buzz|work|link))"
    r"(/[^\s，。；、）)】\"']*)?",
    re.IGNORECASE,
)
PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
SERVICE_PHONE_RE = re.compile(r"(?<!\d)((?:400|800)[- ]?\d{3,4}[- ]?\d{3,4}|95\d{3,5})(?!\d)")
# 必须带冒号或空格分隔：避免「户名是单位还是个人」这种反问句被误提取成户名
ACCOUNT_RE = re.compile(
    r"(?:户名|户主|收款人|开户名|姓名|账号名)\s*[：:]\s*([\u4e00-\u9fa5]{2,4})"
)
KEYWORD_RE = re.compile(
    r"安全账户|验证码|屏幕共享|资金核查|保证金|刷单|返利|垫付|理赔|退款|征信|通缉|洗钱|冻结"
)

# 命中这些意图时，即使暂时没有实体，也要跑一遍话术库比对与风险画像
HIGH_RISK_INTENT_HINTS = ("公检法", "军警", "客服", "刷单", "投资")


class HoneypotState(TypedDict, total=False):
    utterance: str
    history: List[Dict]
    turn_index: int
    config: Dict
    intent: str
    confidence: float
    retrieved: List[Dict]
    persona: str
    reply: str
    llm_used: bool
    entities: Dict
    mcp_calls: List[Dict]
    trace: List[Dict]


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _trace(state: Dict, level: str, title: str, detail: str = "") -> None:
    state.setdefault("trace", []).append(
        {"ts": _now(), "level": level, "title": title, "detail": detail}
    )


def detect_intent(text: str) -> tuple:
    """关键词加权打分，返回 ``(意图, 置信度)``。"""
    lowered = (text or "").lower()
    best_label, best_hits = "未识别（按通用诈骗处理）", 0
    for label, keywords in INTENT_RULES:
        hits = sum(1 for kw in keywords if kw in lowered)
        if hits > best_hits:
            best_label, best_hits = label, hits
    confidence = min(0.95, 0.45 + 0.15 * best_hits) if best_hits else 0.3
    return best_label, round(confidence, 2)


def extract_entities(text: str) -> Dict:
    """正则提取银行卡号 / 收款链接 / 手机号。"""
    cards: List[str] = []
    for match in CARD_RE.finditer(text or ""):
        digits = re.sub(r"\D", "", match.group(1))
        if 16 <= len(digits) <= 19 and len(set(digits)) > 3 and digits not in cards:
            cards.append(digits)

    links: List[str] = []
    for match in URL_RE.finditer(text or ""):
        link = match.group(0).rstrip(".,;)]}")
        if link not in links:
            links.append(link)
    if not links:
        for match in DOMAIN_RE.finditer(text or ""):
            link = match.group(0).rstrip(".,;)]}")
            if link not in links:
                links.append(link)

    phones = []
    for match in PHONE_RE.finditer(text or ""):
        number = match.group(1)
        if number not in phones:
            phones.append(number)

    service_phones = []
    for match in SERVICE_PHONE_RE.finditer(text or ""):
        number = re.sub(r"[- ]", "", match.group(1))
        if number not in service_phones:
            service_phones.append(number)

    accounts = []
    for match in ACCOUNT_RE.finditer(text or ""):
        name = match.group(1)
        if name in ("单位", "个人", "公司", "银行", "本人", "对方"):
            continue
        if name not in accounts:
            accounts.append(name)

    keywords = list(dict.fromkeys(KEYWORD_RE.findall(text or "")))

    return {
        "cards": cards,
        "links": links,
        "phones": phones,
        "service_phones": service_phones,
        "accounts": accounts,
        "keywords": keywords,
    }


def has_scam_signal(entities: Dict, intent: str = "") -> bool:
    """任一涉诈实体，或意图属于高危类别，都算「有信号」，需要走 MCP 链。"""
    if any(entities.get(key) for key in ("cards", "links", "phones", "service_phones", "accounts")):
        return True
    return any(hint in (intent or "") for hint in HIGH_RISK_INTENT_HINTS)


REPLY_TEMPLATES = {
    "冒充公检法": "哎哟警察同志，我这心里慌得很……您说的安全账户是哪家银行的呀？户名是单位还是个人？我记性差，您慢点说我拿笔记下来。",
    "冒充熟人 / AI 换脸": "哎呀是你啊，我这眼神不好使……你先说说要转多少、转到哪张卡上？户名是谁？我让我儿子帮我操作。",
    "刷单返利": "这个真能赚钱啊？那我先做一单试试……垫付的钱是打公司账户还是个人卡上？您把账号发我。",
    "虚假投资理财": "我这老太婆不懂这些，你说能赚我就信你……入金是转给平台还是转给财务？收款人叫什么名字？",
    "客服退款 / 验证码": "我手机看不清字……你说的验证码是几位呀？退款退到哪张卡上？你工号多少，我让我闺女核实一下。",
    "贷款 / 征信": "那我这征信要是坏了可咋办……解冻费交给谁？是公司账户吗？户名是什么？",
    "招聘 / 兼职": "这工作听着挺好……押金交给谁呀？公司全称是什么？我去现场交行不行？",
    "冒充军警 / 政府采购": "这么大的单子我可不敢接……保证金打到哪个账户？户名是部队还是公司？",
    "未识别（按通用诈骗处理）": "哎，我这信号不好，没太听清……您把要转的卡号和户名发我短信，我让我儿子帮我看看。",
}

STALL_TAILS = ["您别急，我拿笔记一下。", "我耳朵背，您再说一遍成吗？", "我儿子在旁边，我让他也听听。"]

FOLLOWUP_TEMPLATES = [
    "对对，我记下了。那户名是您刚说的那个名字吗？开户行全称再给我念一遍，我怕填错。",
    "好好，我这就去操作。不过我这卡有限额，您这账户是公司户还是个人户呀？",
    "我儿子说转账要填开户行全称，您再报一遍，我照着念，别转错了。",
    "行行行，那您把卡号和户名发我短信，我拿笔记下来，转完把回单给您。",
]


def _fallback_reply(
    utterance: str, retrieved: List[Dict], persona: str, turn_index: int = 0, repeat: bool = False
) -> str:
    """无 LLM 时的模板答复：第一人称、示弱、索要账号、拖延。"""
    if repeat:
        body = FOLLOWUP_TEMPLATES[turn_index % len(FOLLOWUP_TEMPLATES)]
    else:
        intent, _ = detect_intent(utterance)
        body = REPLY_TEMPLATES.get(intent, REPLY_TEMPLATES["未识别（按通用诈骗处理）"])
    tail = STALL_TAILS[turn_index % len(STALL_TAILS)]
    return "（{}）{}{}".format(persona.split("（")[0], body, tail)


def _llm_reply(config: Dict, utterance: str, retrieved: List[Dict], persona: str) -> Optional[str]:
    """有 Key 时走 OpenAI 兼容接口；任何异常返回 None 由模板兜底。"""
    api_key = (config or {}).get("api_key", "").strip()
    if not api_key:
        return None
    try:
        from openai import OpenAI
    except Exception:
        return None

    base_url = (config or {}).get("base_url", "").strip() or None
    model = (config or {}).get("model", "").strip() or "gpt-4o-mini"
    context = "\n".join(
        "- 场景：{}；反制策略：{}".format(item["scene"], item["counter"]) for item in retrieved[:3]
    )
    system_prompt = (
        "你是警方反诈蜜罐系统中的 AI 替身，正在与诈骗分子通话。"
        "当前人设：{}。目标：拖延时间、示弱配合、逐步套取对方的收款银行卡号、户名、开户行或涉诈链接。"
        "红线：绝不真实转账、绝不提供验证码、绝不共享屏幕、不透露自己是 AI。"
        "风格：口语化、老人腔、每次不超过 80 字，结尾必须追问一个与收款账户有关的细节。"
        "可参考以下反制话术：\n{}".format(persona, context)
    )
    try:
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=20.0)
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "骗子说：{}".format(utterance)},
            ],
            temperature=0.7,
            max_tokens=220,
        )
        reply = (resp.choices[0].message.content or "").strip()
        return reply or None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# LangGraph 节点
# ---------------------------------------------------------------------------


def _node_detect(state: HoneypotState) -> Dict:
    intent, confidence = detect_intent(state.get("utterance", ""))
    history = state.get("history") or []
    if intent.startswith("未识别") and history:
        prev = history[-1].get("intent")
        if prev and not str(prev).startswith("未识别"):
            intent, confidence = prev, 0.6
            _trace(state, "GRAPH", "detect_intent", "本轮无新关键词，沿用上一轮意图「{}」".format(prev))
            return {"intent": intent, "confidence": confidence}
    _trace(
        state,
        "GRAPH",
        "detect_intent",
        "识别为「{}」，置信度 {:.0%}".format(intent, confidence),
    )
    return {"intent": intent, "confidence": confidence}


def _node_retrieve(state: HoneypotState) -> Dict:
    query = "{} {}".format(state.get("intent", ""), state.get("utterance", ""))
    started = time.time()
    try:
        docs = rag_store.retrieve(query, top_k=3)
    except Exception as exc:
        docs = []
        _trace(state, "WARN", "rag_retrieve", "知识库检索异常，降级通用话术：{}".format(exc))
    elapsed = int((time.time() - started) * 1000)
    _trace(
        state,
        "GRAPH",
        "chromadb.retrieve",
        "命中 {} 条话术（{} ms）｜首条：{}".format(
            len(docs), elapsed, docs[0]["scene"] if docs else "无"
        ),
    )
    return {"retrieved": docs}


def _node_compose(state: HoneypotState) -> Dict:
    config = state.get("config") or {}
    turn_index = int(state.get("turn_index", 0))
    persona = PERSONAS[turn_index % len(PERSONAS)]
    retrieved = state.get("retrieved") or []
    history = state.get("history") or []
    prev_intent = history[-1].get("intent") if history else None
    repeat = bool(prev_intent) and prev_intent == state.get("intent")

    reply = _llm_reply(config, state.get("utterance", ""), retrieved, persona)
    used_llm = reply is not None
    if not used_llm:
        reply = _fallback_reply(state.get("utterance", ""), retrieved, persona, turn_index, repeat=repeat)

    _trace(
        state,
        "GRAPH",
        "compose_reply",
        "人设「{}」· {} · {}{}".format(
            persona.split("（")[0],
            "LLM 生成" if used_llm else "RAG 模板兜底",
            len(reply),
            " 字（追问轮次）" if repeat and not used_llm else " 字",
        ),
    )
    return {"reply": reply, "persona": persona, "llm_used": used_llm}


def _node_extract(state: HoneypotState) -> Dict:
    text = "{} {}".format(state.get("utterance", ""), state.get("reply", ""))
    entities = extract_entities(text)
    found = sum(len(v) for v in entities.values())
    _trace(
        state,
        "GRAPH",
        "extract_entities",
        "提取到 {} 个线索（卡号 {} / 链接 {} / 手机号 {} / 客服号 {} / 户名 {} / 关键词 {}）".format(
            found,
            len(entities["cards"]),
            len(entities["links"]),
            len(entities["phones"]),
            len(entities["service_phones"]),
            len(entities["accounts"]),
            len(entities["keywords"]),
        ),
    )
    return {"entities": entities}


def _node_act(state: HoneypotState) -> Dict:
    """命中任意涉诈线索或高危意图，就跑完整的 MCP 工具链。"""
    config = state.get("config") or {}
    entities = state.get("entities") or {}
    intent = state.get("intent", "")
    calls: List[Dict] = []

    targets: List[str] = []
    for key in ("cards", "links", "phones", "service_phones"):
        for value in entities.get(key, [])[:2]:
            if value not in targets:
                targets.append(value)

    high_risk_hit = False
    for target in targets[:2]:
        call = _call_mcp(
            state,
            "check_threat_intel",
            {"target": target},
            "MCP 威胁情报校验 {}".format(_mask(target)),
        )
        calls.append(call)
        risk = (call.get("result") or {}).get("risk", "unknown") if call.get("ok") else "unknown"
        if risk == "high":
            high_risk_hit = True
            calls.append(
                _call_mcp(
                    state,
                    "send_emergency_alert",
                    {
                        "risk_level": "high",
                        "account": target,
                        "webhook_url": (config or {}).get("webhook", ""),
                        "context": "蜜罐会话命中高危涉诈账号：{}".format(intent),
                    },
                    "MCP 紧急告警 {}".format(_mask(target)),
                )
            )

    # 话术库比对：骗子原话与内置套路库对齐，给出类别与相似度
    match_call = _call_mcp(
        state,
        "match_scam_script",
        {"utterance": state.get("utterance", ""), "intent": intent, "top_k": 3},
        "MCP 涉诈话术库比对",
    )
    calls.append(match_call)
    best = (match_call.get("result") or {}).get("best") if match_call.get("ok") else None
    if best:
        _trace(
            state,
            "GRAPH",
            "match_scam_script",
            "最接近「{}」，相似度 {:.0%}".format(best.get("category", ""), float(best.get("similarity", 0))),
        )

    # 风险画像：把意图与实体数量汇总成一个等级
    profile_call = _call_mcp(
        state,
        "rate_risk_profile",
        {
            "intent": intent,
            "cards": len(entities.get("cards", [])),
            "links": len(entities.get("links", [])),
            "phones": len(entities.get("phones", [])) + len(entities.get("service_phones", [])),
        },
        "MCP 风险画像评级",
    )
    calls.append(profile_call)

    level = (profile_call.get("result") or {}).get("risk_level") if profile_call.get("ok") else ""
    if level == "high" and not high_risk_hit:
        anchor = targets[0] if targets else "会话-{}".format(state.get("turn_index", 0))
        calls.append(
            _call_mcp(
                state,
                "send_emergency_alert",
                {
                    "risk_level": "high",
                    "account": anchor,
                    "webhook_url": (config or {}).get("webhook", ""),
                    "context": "风险画像判定高危：{}".format(intent),
                },
                "MCP 紧急告警（画像触发）",
            )
        )

    return {"mcp_calls": calls}


def _call_mcp(state: Dict, tool: str, arguments: Dict, title: str) -> Dict:
    started = time.time()
    if MCP_BRIDGE_AVAILABLE:
        try:
            result = mcp_bridge.call_tool(tool, arguments)
        except Exception as exc:
            result = {"ok": False, "status": 500, "error": str(exc), "transport": "bridge"}
    else:
        result = {"ok": False, "status": 503, "error": "MCP bridge 不可用", "transport": "none"}

    elapsed = int((time.time() - started) * 1000)
    _trace(
        state,
        "CALL" if result.get("ok") else "WARN",
        "mcp.call::{}".format(tool),
        "{} · {} ms · {}".format(
            "OK" if result.get("ok") else "FAILED",
            elapsed,
            _short_json(arguments),
        ),
    )
    if result.get("ok"):
        _trace(
            state,
            "RESPONSE",
            "mcp.response::{}".format(tool),
            "status={} · {}".format(result.get("status"), _short_json(result.get("result"))),
        )
    return result


def _short_json(value: Any, limit: int = 150) -> str:
    import json

    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _mask(target: str) -> str:
    digits = re.sub(r"\D", "", target)
    if len(digits) >= 12:
        return "{}****{}".format(digits[:4], digits[-4:])
    return target if len(target) <= 40 else target[:37] + "…"


def _route_after_extract(state: HoneypotState) -> str:
    entities = state.get("entities") or {}
    return "act" if has_scam_signal(entities, state.get("intent", "")) else "end"


# ---------------------------------------------------------------------------
# 图构建与执行
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def build_graph():
    """编译 LangGraph 状态机（进程内单例）。"""
    if not LANGGRAPH_AVAILABLE:
        return None
    graph = StateGraph(HoneypotState)
    graph.add_node("detect", _node_detect)
    graph.add_node("retrieve", _node_retrieve)
    graph.add_node("compose", _node_compose)
    graph.add_node("extract", _node_extract)
    graph.add_node("act", _node_act)

    graph.set_entry_point("detect")
    graph.add_edge("detect", "retrieve")
    graph.add_edge("retrieve", "compose")
    graph.add_edge("compose", "extract")
    graph.add_conditional_edges("extract", _route_after_extract, {"act": "act", "end": END})
    graph.add_edge("act", END)
    return graph.compile()


def _run_linear(state: Dict) -> Dict:
    """LangGraph 不可用时的顺序执行兜底。"""
    for node in (_node_detect, _node_retrieve, _node_compose, _node_extract):
        state.update(node(state))
    if has_scam_signal(state.get("entities") or {}, state.get("intent", "")):
        state.update(_node_act(state))
    return state


def run_turn(
    utterance: str,
    history: Optional[List[Dict]] = None,
    config: Optional[Dict] = None,
    turn_index: int = 0,
) -> Dict:
    """执行一轮蜜罐对话，返回结构化结果（含 trace 与 MCP 调用记录）。"""
    initial: Dict[str, Any] = {
        "utterance": utterance,
        "history": history or [],
        "config": config or {},
        "turn_index": turn_index,
        "trace": [],
        "mcp_calls": [],
        "entities": {
            "cards": [],
            "links": [],
            "phones": [],
            "service_phones": [],
            "accounts": [],
            "keywords": [],
        },
    }

    graph = build_graph()
    if graph is not None:
        try:
            final = dict(initial)
            final.update(graph.invoke(initial))
            return final
        except Exception as exc:  # 图执行异常退回线性流程
            initial["trace"].append(
                {"ts": _now(), "level": "WARN", "title": "langgraph.invoke", "detail": str(exc)}
            )
    return _run_linear(initial)


def run_dialogue(utterances: List[str], config: Optional[Dict] = None) -> Dict:
    """对多句骗子话术连续跑图，汇总实体与 trace（供标签页 2 一键演示）。"""
    turns: List[Dict] = []
    trace: List[Dict] = []
    mcp_calls: List[Dict] = []
    cards: List[str] = []
    links: List[str] = []
    phones: List[str] = []
    service_phones: List[str] = []
    accounts: List[str] = []
    keywords: List[str] = []
    history: List[Dict] = []

    for index, text in enumerate(utterances):
        result = run_turn(text, history=history, config=config, turn_index=index)
        turns.append(
            {
                "utterance": text,
                "reply": result.get("reply", ""),
                "intent": result.get("intent", ""),
                "confidence": result.get("confidence", 0.0),
                "retrieved": result.get("retrieved", []),
                "llm_used": result.get("llm_used", False),
                "persona": result.get("persona", ""),
            }
        )
        trace.extend(result.get("trace", []))
        mcp_calls.extend(result.get("mcp_calls", []))
        history.append({"intent": result.get("intent", ""), "utterance": text})
        entities = result.get("entities") or {}
        cards.extend([c for c in entities.get("cards", []) if c not in cards])
        links.extend([l for l in entities.get("links", []) if l not in links])
        phones.extend([p for p in entities.get("phones", []) if p not in phones])
        service_phones.extend([p for p in entities.get("service_phones", []) if p not in service_phones])
        accounts.extend([a for a in entities.get("accounts", []) if a not in accounts])
        keywords.extend([k for k in entities.get("keywords", []) if k not in keywords])

    return {
        "turns": turns,
        "trace": trace,
        "mcp_calls": mcp_calls,
        "entities": {
            "cards": cards,
            "links": links,
            "phones": phones,
            "service_phones": service_phones,
            "accounts": accounts,
            "keywords": keywords,
        },
        "engine": "LangGraph" if LANGGRAPH_AVAILABLE else "linear-fallback",
        "rag_backend": rag_store.get_store().backend if hasattr(rag_store, "get_store") else "unknown",
    }


def graph_status() -> Dict:
    return {
        "langgraph": LANGGRAPH_AVAILABLE,
        "error": _LANGGRAPH_ERROR,
        "mcp_bridge": MCP_BRIDGE_AVAILABLE,
        "rag": rag_store.get_store().stats(),
    }
