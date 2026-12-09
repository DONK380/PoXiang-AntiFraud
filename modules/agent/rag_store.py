"""反诈话术 RAG 知识库（ChromaDB 内存实例 + JSON 语料）。

设计要点：
- 语料来自 ``data/antifraud_kb.json``（真实反诈条目，条数见文件 count 字段），启动时灌入 ChromaDB
  **内存实例**，不读也不生成 ``chroma_db/`` 目录，避免把向量库缓存提交进仓库；
- 使用自实现的字符 n-gram 哈希向量（无需下载 embedding 模型），完全离线可用；
- 支持**自进化**：``add_entry()`` 可把新套路实时写入当前集合，随后立即可被检索；
- ChromaDB 不可用时自动降级为纯 Python 词法检索，保证蜜罐工作流不中断。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:  # ChromaDB 为可选重依赖，缺失时降级
    import chromadb
    from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
    from chromadb.config import Settings

    CHROMA_AVAILABLE = True
    _CHROMA_ERROR = ""
except Exception as exc:  # pragma: no cover - 仅依赖缺失时触发
    chromadb = None  # type: ignore[assignment]
    Documents = Embeddings = object  # type: ignore[misc,assignment]
    EmbeddingFunction = object  # type: ignore[misc,assignment]
    Settings = None  # type: ignore[assignment]
    CHROMA_AVAILABLE = False
    _CHROMA_ERROR = "{}: {}".format(type(exc).__name__, exc)

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "antifraud_kb.json"
COLLECTION_NAME = "poxiang_counter_scripts"
EMBED_DIM = 512

# 混合检索权重：向量余弦 + 查询词覆盖 + 关键词加分。
# 阈值用真实语料标定（9 条相关至少放过 8 条、3 条无关全拦住），不是拍脑袋。
WEIGHT_VECTOR = 0.55
WEIGHT_COVERAGE = 0.45
KW_BONUS_STEP = 0.05
KW_BONUS_CAP = 0.15
DEFAULT_THRESHOLD = 0.18

# 模块 schema 版本：v3 起 search() 返回结构由 List 改为 dict（results/miss/reason/threshold）。
# app.py 用它检测「进程内残留旧版模块」并自动重载（Streamlit 热重载不会重载 import 的模块）。
KB_SCHEMA_VERSION = 3
REQUIRED_FIELDS = (
    "id",
    "category",
    "scene",
    "scam_script",
    "risk_level",
    "counter_strategy",
    "keywords",
)

FALLBACK_ENTRIES: List[Dict] = [
    {
        "id": "FB-0001",
        "category": "冒充公检法",
        "scene": "冒充公安称账户涉案",
        "scam_script": "自称市公安局经侦支队，称身份证被冒用开立涉案账户，要求把钱转到安全账户核查。",
        "risk_level": "high",
        "counter_strategy": "坚持去柜台办理，追问安全账户户名、开户行与办案单位全称。",
        "keywords": ["公检法", "安全账户", "涉案"],
    },
    {
        "id": "FB-0002",
        "category": "刷单返利与兼职",
        "scene": "连单任务垫付",
        "scam_script": "称完成连单任务可一并返还，要求先垫付大额货款。",
        "risk_level": "high",
        "counter_strategy": "拒绝垫付，要求先返还上一单，并记录收款账户。",
        "keywords": ["刷单", "垫付", "返利"],
    },
    {
        "id": "FB-0003",
        "category": "验证码与账户盗刷",
        "scene": "退款索要短信验证码",
        "scam_script": "称退款需要核销，要求把手机收到的验证码报给他。",
        "risk_level": "high",
        "counter_strategy": "绝不提供验证码，改为官方 APP 内退款，记录对方号码。",
        "keywords": ["验证码", "退款", "盗刷"],
    },
]


_URL_RE = re.compile(r"https?://[^\s，。、）)】]+")
_CARD_RE = re.compile(r"\d[\d ]{14,25}\d")
_PHONE_RE = re.compile(r"1[3-9]\d{9}")
_HOTLINE_RE = re.compile(r"400[- ]?\d{3}[- ]?\d{3,4}|\b95\d{3,5}\b")


def _entities(text: str) -> str:
    """从诈骗话术里抽银行卡号 / 链接 / 客服或手机号，拼成逗号串（抽不到就空）。"""
    found: List[str] = []
    found.extend(_URL_RE.findall(text or ""))
    for raw in _CARD_RE.findall(text or ""):
        digits = raw.replace(" ", "")
        if 16 <= len(digits) <= 19:
            found.append(digits)
    found.extend(_HOTLINE_RE.findall(text or ""))
    found.extend(_PHONE_RE.findall(text or ""))
    seen: List[str] = []
    for item in found:
        item = item.strip()
        if item and item not in seen:
            seen.append(item)
    return "，".join(seen)


def _doc_text(entry: Dict) -> str:
    """检索正文 = 场景 + 话术 + 关键实体 + 反制 + 关键词。

    category / risk_level 只做元数据，不拼进正文——高频分类词注入正文会让同类聚团。
    """
    return "场景：{scene}\n话术：{scam_script}\n实体：{entities}\n反制：{counter_strategy}\n关键词：{kw}".format(
        scene=entry.get("scene", ""),
        scam_script=entry.get("scam_script", ""),
        entities=_entities(entry.get("scam_script", "")),
        counter_strategy=entry.get("counter_strategy", ""),
        kw="、".join(entry.get("keywords") or []),
    )


def _normalize(raw: Dict) -> Optional[Dict]:
    """把一条原始记录规范化为内部结构；字段不全则返回 None。"""
    if not isinstance(raw, dict):
        return None
    if any(field not in raw for field in REQUIRED_FIELDS):
        return None
    keywords = raw.get("keywords")
    if isinstance(keywords, str):
        keywords = [k.strip() for k in keywords.replace("，", ",").split(",") if k.strip()]
    if not isinstance(keywords, list):
        keywords = []
    risk = str(raw.get("risk_level", "medium")).lower()
    if risk not in ("high", "medium", "low"):
        risk = "medium"
    entry = {
        "id": str(raw["id"]),
        "category": str(raw["category"]),
        "scene": str(raw["scene"]),
        "scam_script": str(raw["scam_script"]),
        "risk_level": risk,
        "counter_strategy": str(raw["counter_strategy"]),
        "keywords": [str(k) for k in keywords],
    }
    if not entry["scene"] or not entry["scam_script"] or not entry["counter_strategy"]:
        return None
    return entry


def load_kb(path: Path = DATA_PATH) -> Tuple[List[Dict], str]:
    """读取 JSON 语料，失败时退回内置样例。返回 (entries, source)。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw_entries = payload.get("entries", payload if isinstance(payload, list) else [])
        entries, seen = [], set()
        for raw in raw_entries:
            item = _normalize(raw)
            if item and item["id"] not in seen:
                seen.add(item["id"])
                entries.append(item)
        if entries:
            return entries, "json:{}".format(path.name)
    except Exception:
        pass
    return list(FALLBACK_ENTRIES), "fallback"


def _bigrams(text: str) -> List[str]:
    clean = "".join(ch for ch in text if not ch.isspace())
    return [clean[i : i + 2] for i in range(max(0, len(clean) - 1))]


def _hash_vector(text: str, dim: int = EMBED_DIM) -> List[float]:
    """字符 2/3-gram 哈希向量（与 Chroma 的 HashingEmbeddingFunction 同一算法，单位长度）。"""
    vec = [0.0] * dim
    clean = "".join(ch for ch in str(text).lower() if not ch.isspace())
    for n in (2, 3):
        for i in range(max(0, len(clean) - n + 1)):
            gram = clean[i : i + n]
            digest = hashlib.md5(gram.encode("utf-8")).hexdigest()
            vec[int(digest[:8], 16) % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: List[float], b: List[float]) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


def _coverage(query_bigrams: set, doc_text: str, idf: Optional[Dict[str, float]] = None, idf_default: float = 1.0) -> float:
    """查询 bigram 被文档覆盖的比例；给了 IDF 表就按权重加权（高频功能词权重低）。"""
    if not query_bigrams:
        return 0.0
    doc_grams = set(_bigrams(doc_text))
    if idf is None:
        return len(query_bigrams & doc_grams) / len(query_bigrams)
    total = sum(idf.get(g, idf_default) for g in query_bigrams)
    if not total:
        return 0.0
    hit = sum(idf.get(g, idf_default) for g in (query_bigrams & doc_grams))
    return hit / total


def _kw_hits(query: str, keywords: List[str]) -> int:
    """查询里出现的、属于该条目的关键词个数（关键词作为子串出现在查询中即算命中）。"""
    q = query or ""
    hits = 0
    for kw in keywords or []:
        kw = str(kw).strip()
        if len(kw) >= 2 and kw in q:
            hits += 1
    return hits


if CHROMA_AVAILABLE:

    class HashingEmbeddingFunction(EmbeddingFunction):  # type: ignore[misc]
        """字符 2/3-gram 哈希向量：无需下载模型，离线可用，适配中文短文本检索。"""

        def __init__(self, dim: int = EMBED_DIM) -> None:
            self.dim = dim

        def __call__(self, input: Documents) -> Embeddings:  # noqa: A002 - Chroma 接口签名
            vectors = []
            for text in input:
                vec = [0.0] * self.dim
                clean = "".join(ch for ch in str(text).lower() if not ch.isspace())
                for n in (2, 3):
                    for i in range(max(0, len(clean) - n + 1)):
                        gram = clean[i : i + n]
                        digest = hashlib.md5(gram.encode("utf-8")).hexdigest()
                        vec[int(digest[:8], 16) % self.dim] += 1.0
                norm = math.sqrt(sum(v * v for v in vec)) or 1.0
                vectors.append([v / norm for v in vec])
            return vectors

        @staticmethod
        def name() -> str:
            return "poxiang-hash-ngram"

        def get_config(self) -> dict:
            return {"dim": self.dim}

        @staticmethod
        def build_from_config(config: dict) -> "HashingEmbeddingFunction":
            return HashingEmbeddingFunction(int((config or {}).get("dim", EMBED_DIM)))


class RagStore:
    """反诈话术检索门面：优先 ChromaDB，失败自动降级为词法检索。"""

    def __init__(self) -> None:
        self.entries, self.source = load_kb()
        self.backend = "fallback"
        self._collection = None
        self._error = _CHROMA_ERROR
        self._added: List[Dict] = []
        self.threshold = DEFAULT_THRESHOLD

        # 词法索引：IDF 权重表 + bigram 倒排索引（构造与增量写入共用 _build_lexical_index）
        self._df: Counter = Counter()
        self._inverted: Dict[str, set] = {}
        self._idf: Dict[str, float] = {}
        self._idf_default = 1.0
        self._build_lexical_index()

        if CHROMA_AVAILABLE:
            try:
                self._client = chromadb.EphemeralClient(
                    settings=Settings(anonymized_telemetry=False, allow_reset=True)
                )
                self._collection = self._client.get_or_create_collection(
                    name=COLLECTION_NAME,
                    embedding_function=HashingEmbeddingFunction(),
                    metadata={"hnsw:space": "cosine"},
                )
                # 条数或正文格式变化时要整库重建：旧进程残留集合的 count 可能 >= 新条数（例如 378→129），
                # 用「<」判据会漏重建，继续用旧正文（含「分类：」），正是这次要修的病。故用「!=」并删库重建。
                if self._collection.count() != len(self.entries):
                    try:
                        self._client.delete_collection(COLLECTION_NAME)
                    except Exception:
                        pass
                    self._collection = self._client.get_or_create_collection(
                        name=COLLECTION_NAME,
                        embedding_function=HashingEmbeddingFunction(),
                        metadata={"hnsw:space": "cosine"},
                    )
                    self._collection.add(
                        ids=[entry["id"] for entry in self.entries],
                        documents=[_doc_text(entry) for entry in self.entries],
                        metadatas=[
                            {
                                "category": entry["category"],
                                "scene": entry["scene"],
                                "risk": entry["risk_level"],
                                "tags": ",".join(entry["keywords"]),
                            }
                            for entry in self.entries
                        ],
                    )
                self.backend = "chromadb"
            except Exception as exc:  # Chroma 运行时异常也不能拖垮应用
                self._error = "{}: {}".format(type(exc).__name__, exc)
                self._collection = None

    # -- 词法索引 -----------------------------------------------------------

    def _build_lexical_index(self) -> None:
        """(重)建 IDF 权重表与 bigram 倒排索引。

        倒排索引让 ``_augment_lexical`` 沿查询 bigram 的倒排链累加权重得到覆盖率，
        不再每次查询都遍历全库算 ``_doc_text`` + ``_coverage``（语料涨到上千条会退化成百毫秒级）。
        """
        # 去重式 IDF 权重表：压低「怎么 / 么样 / 今天」这类几乎每篇话术都含有的功能 bigram，
        # 让覆盖率只反映真正有区分度的特征（与调查结论「口语后缀稀释核心特征」同一病根）。
        self._df = Counter()
        self._inverted = {}
        for idx, entry in enumerate(self.entries):
            grams = set(_bigrams(_doc_text(entry)))
            self._df.update(grams)
            self._index_entry(idx, entry, grams)
        _n = max(1, len(self.entries))
        self._idf = {g: math.log((_n + 1) / (c + 1)) + 1.0 for g, c in self._df.items()}
        self._idf_default = math.log(_n + 1) + 1.0  # 未登录 bigram 按最高权重

    def _index_entry(self, idx: int, entry: Dict, grams: Optional[set] = None) -> None:
        """把单条目的 bigram 挂进倒排索引（构造与 ``add_entry`` 增量维护共用）。

        只维护倒排索引、不动 ``_df``：``_idf`` 在增量写入后不重算，DF 表保持与 IDF 同一时点。
        """
        grams = set(_bigrams(_doc_text(entry))) if grams is None else grams
        for gram in grams:
            self._inverted.setdefault(gram, set()).add(idx)

    # -- 查询 ---------------------------------------------------------------

    def search(self, query: str, top_k: int = 3, min_score: Optional[float] = None) -> Dict:
        """混合检索：向量余弦 + 查询词覆盖率 + 关键词加分。

        返回 ``{"results", "miss", "reason", "threshold"}``；``miss`` 为真时 ``results`` 为空。
        """
        query = (query or "").strip()
        threshold = float(min_score) if min_score is not None else float(self.threshold)
        explicit = min_score is not None  # 调用方显式传 min_score：只按 final 判，硬条件不生效
        if not query:
            return {"results": [], "miss": False, "reason": "", "threshold": round(threshold, 4)}

        candidates = None
        if self._collection is not None:
            try:
                candidates = self._vector_candidates(query, top_k)
            except Exception as exc:  # 查询失败退回词法
                self._error = "{}: {}".format(type(exc).__name__, exc)
                candidates = None

        if candidates is None:
            return self._lexical_search(query, top_k=top_k, threshold=threshold, explicit=explicit)
        # 召回补全：向量池在中文短查询上召回差（命中词但余弦低会被排除），
        # 把词法覆盖率高但没进向量池的条目并进来。只补候选，权重/阈值/IDF 与打分公式完全不变。
        candidates = self._augment_lexical(query, candidates, top_k)
        return self._rank(query, candidates, top_k, threshold, explicit)

    def _augment_lexical(
        self, query: str, candidates: List[Tuple[float, str, Dict]], top_k: int
    ) -> List[Tuple[float, str, Dict]]:
        """把「词法覆盖率高但余弦低、未进向量池」的条目补进候选，修复向量召回漏召。

        用 bigram 倒排索引做**权重累加**：对每个查询 bigram，沿倒排链把它的 IDF 加到
        该条目下标上，``累加值 / 查询总权重`` 就是 IDF 加权覆盖率——与
        ``_coverage(q_grams, doc, idf, default)`` 同一公式，但不必对全库逐条
        ``_doc_text`` + 建 bigram 集合（语料涨到上千条时那是百毫秒级的开销）。
        覆盖率 > 0 当且仅当查询与文档至少共用一个 bigram，故候选集与全库遍历一致。

        注意：中文查询几乎必带「要求/转账/冒充」这类高频 bigram，倒排链会命中大半语料，
        所以「先取命中集合再逐条算覆盖率」等于没优化；真正的开销是逐条拼正文，
        故这里只对进入候选池的前 ``top_k*8`` 条算 ``_doc_text`` 与余弦。

        **瓶颈提示（别误判成索引没生效）**：1500 条语料实测倒排链累加只占 0.3ms，
        剩下 20-40ms 全是候选池 24 条正文的 ``_hash_vector``（字符 2/3-gram md5）。
        想再快只能缓存每条目的哈希向量（1500 条约 6MB 常驻内存），评估后按「最小改动」不做。
        """
        have = {entry.get("id") for _, _, entry in candidates}
        q_grams = set(_bigrams(query))
        if not q_grams:
            return candidates
        idf, idf_default = self._idf, self._idf_default
        total = sum(idf.get(gram, idf_default) for gram in q_grams)
        if total <= 0:
            return candidates

        weight_by_idx: Dict[int, float] = {}
        for gram in q_grams:
            gram_weight = idf.get(gram, idf_default)
            for idx in self._inverted.get(gram, ()):
                weight_by_idx[idx] = weight_by_idx.get(idx, 0.0) + gram_weight
        if not weight_by_idx:
            return candidates

        ordered = sorted(weight_by_idx.items(), key=lambda item: item[1], reverse=True)
        limit = max(1, top_k * 8)
        q_vec: Optional[List[float]] = None
        extra: List[Tuple[float, str, Dict]] = []
        for idx, _cov_weight in ordered:
            if len(extra) >= limit:  # 已凑够候选池，不再往下算正文
                break
            if idx >= len(self.entries):  # 语料被外部替换后索引可能过期，越界直接跳过
                continue
            entry = self.entries[idx]
            if entry.get("id") in have:
                continue
            doc = _doc_text(entry)
            if q_vec is None:
                q_vec = _hash_vector(query)
            cosine = max(0.0, min(1.0, _cosine(q_vec, _hash_vector(doc))))
            extra.append((cosine, doc, entry))
        return candidates + extra

    def _vector_candidates(self, query: str, top_k: int) -> List[Tuple[float, str, Dict]]:
        """从 Chroma 取候选池（比 top_k 大得多，避免被同场景重复条目挤占）。"""
        by_id = {entry["id"]: entry for entry in self.entries}
        n_results = max(1, min(len(self.entries), top_k * 8))
        res = self._collection.query(query_texts=[query], n_results=n_results)
        docs = res.get("documents", [[]])[0]
        ids = res.get("ids", [[]])[0]
        distances = (res.get("distances") or [[]])[0]

        candidates: List[Tuple[float, str, Dict]] = []
        for idx, doc in enumerate(docs):
            eid = ids[idx] if idx < len(ids) else ""
            entry = by_id.get(eid)
            if entry is None:
                continue
            cosine = 1.0 - float(distances[idx]) if idx < len(distances) else 0.0
            cosine = max(0.0, min(1.0, cosine))
            candidates.append((cosine, doc, entry))
        return candidates

    def _lexical_search(self, query: str, top_k: int = 3, threshold: Optional[float] = None, explicit: bool = False) -> Dict:
        """Chroma 不可用时的降级路径：本地哈希向量 + 同一套 final 打分。"""
        if threshold is None:
            threshold = float(self.threshold)
        q_vec = _hash_vector(query)
        candidates: List[Tuple[float, str, Dict]] = []
        for entry in self.entries:
            doc = _doc_text(entry)
            candidates.append((_cosine(q_vec, _hash_vector(doc)), doc, entry))
        return self._rank(query, candidates, top_k, threshold, explicit)

    def _rank(self, query: str, candidates: List[Tuple[float, str, Dict]], top_k: int, threshold: float, explicit: bool = False) -> Dict:
        q_grams = set(_bigrams(query))

        scored = []
        for cosine, doc, entry in candidates:
            coverage = _coverage(q_grams, doc, self._idf, self._idf_default)
            kw_hits = _kw_hits(query, entry.get("keywords") or [])
            kw_bonus = min(KW_BONUS_CAP, KW_BONUS_STEP * kw_hits)
            final = WEIGHT_VECTOR * cosine + WEIGHT_COVERAGE * coverage + kw_bonus
            scored.append(
                {"final": final, "coverage": coverage, "kw_hits": kw_hits, "entry": entry}
            )
        scored.sort(key=lambda item: item["final"], reverse=True)

        if not scored:
            return {"results": [], "miss": True, "reason": "未命中高相关案例", "threshold": round(threshold, 4)}

        top = scored[0]
        # 硬条件：一个关键词都没碰上，向量分再高也是噪声 → 直接判未命中。
        # 但调用方显式传了 min_score（放行/探针）时不启用，仅按 final < threshold 判定。
        hard_miss = (not explicit) and top["coverage"] <= 0.0 and top["kw_hits"] <= 0
        if top["final"] < threshold or hard_miss:
            return {"results": [], "miss": True, "reason": "未命中高相关案例", "threshold": round(threshold, 4)}

        results: List[Dict] = []
        seen = set()
        for item in scored:
            entry = item["entry"]
            key = entry.get("scene") or entry.get("id")
            if key in seen:
                continue
            seen.add(key)
            results.append(
                {
                    "id": entry.get("id", ""),
                    "category": entry.get("category", ""),
                    "scene": entry.get("scene", ""),
                    "risk": entry.get("risk_level", "medium"),
                    "tags": entry.get("keywords") or [],
                    "counter": entry.get("counter_strategy", ""),
                    "scammer": entry.get("scam_script", ""),
                    "score": round(min(1.0, item["final"]), 4),
                }
            )
            if len(results) >= max(1, top_k):
                break
        return {"results": results, "miss": False, "reason": "", "threshold": round(threshold, 4)}

    # -- 自进化写入 ---------------------------------------------------------

    def add_entry(
        self,
        scene: str,
        scam_script: str,
        counter_strategy: str,
        category: str = "未分类",
        risk_level: str = "medium",
        keywords: Optional[List[str]] = None,
    ) -> Dict:
        """把一条新套路写入当前集合（内存热更新），返回标准化条目。"""
        existing = {entry["scene"] for entry in self.entries}
        base_scene = (scene or "").strip() or "未命名新套路"
        unique_scene = base_scene
        suffix = 2
        while unique_scene in existing:
            unique_scene = "{}（{}）".format(base_scene, suffix)
            suffix += 1

        eid = "EV-{}-{:03d}".format(datetime.now().strftime("%Y%m%d%H%M%S"), len(self._added) + 1)
        entry = {
            "id": eid,
            "category": (category or "未分类").strip(),
            "scene": unique_scene,
            "scam_script": (scam_script or "").strip(),
            "risk_level": risk_level if risk_level in ("high", "medium", "low") else "medium",
            "counter_strategy": (counter_strategy or "").strip(),
            "keywords": [k.strip() for k in (keywords or []) if str(k).strip()],
        }
        if not entry["scam_script"] or not entry["counter_strategy"]:
            raise ValueError("诈骗话术与反制策略不能为空")

        if self._collection is not None:
            try:
                self._collection.add(
                    ids=[eid],
                    documents=[_doc_text(entry)],
                    metadatas=[
                        {
                            "category": entry["category"],
                            "scene": entry["scene"],
                            "risk": entry["risk_level"],
                            "tags": ",".join(entry["keywords"]),
                        }
                    ],
                )
            except Exception as exc:  # 写入失败只影响向量库，仍保留在内存列表
                self._error = "add_entry: {}: {}".format(type(exc).__name__, exc)

        # 增量条目少，_idf 不重算：新条目的 bigram 未登录，按 _idf_default 计权即可。
        # 倒排索引必须同步维护，否则新沉淀的套路在 _augment_lexical 里永远补不进候选。
        self._index_entry(len(self.entries), entry)
        self.entries.append(entry)
        self._added.append(entry)
        return entry

    def export_entries(self, entries: Optional[List[Dict]] = None) -> str:
        """导出为标准 JSON 片段，便于合并回 data/antifraud_kb.json。"""
        payload = {
            "version": "delta-{}".format(datetime.now().strftime("%Y%m%d")),
            "count": len(entries if entries is not None else self._added),
            "entries": entries if entries is not None else list(self._added),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    # -- 元信息 -------------------------------------------------------------

    def categories(self) -> List[str]:
        """返回当前知识库的全部分类（按首次出现顺序，跳过空值与缺字段条目）。"""
        seen: List[str] = []
        for entry in self.entries:
            name = str(entry.get("category") or "").strip() if isinstance(entry, dict) else ""
            if name and name not in seen:
                seen.append(name)
        return seen

    def stats(self) -> Dict:
        return {
            "backend": self.backend,
            "documents": len(self.entries),
            "categories": len(self.categories()),
            "collection": COLLECTION_NAME,
            "source": self.source,
            "error": self._error,
            "added": len(self._added),
        }


@lru_cache(maxsize=1)
def get_store() -> RagStore:
    """进程内单例：首次调用时构建内存集合。"""
    return RagStore()


def retrieve(query: str, top_k: int = 3) -> List[Dict]:
    """对外便捷函数：保持返回 list 的兼容语义，内部取 search() 的 results。"""
    return get_store().search(query, top_k=top_k)["results"]
