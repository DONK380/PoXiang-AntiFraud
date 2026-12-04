"""反诈话术 RAG 知识库（ChromaDB 内存实例 + JSON 语料）。

设计要点：
- 语料来自 ``data/antifraud_kb.json``（320 条结构化条目），启动时灌入 ChromaDB
  **内存实例**，不读也不生成 ``chroma_db/`` 目录，避免把向量库缓存提交进仓库；
- 使用自实现的字符 n-gram 哈希向量（无需下载 embedding 模型），完全离线可用；
- 支持**自进化**：``add_entry()`` 可把新套路实时写入当前集合，随后立即可被检索；
- ChromaDB 不可用时自动降级为纯 Python 词法检索，保证蜜罐工作流不中断。
"""

from __future__ import annotations

import hashlib
import json
import math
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

# 模块 schema 版本：v4 起语料改为 data/antifraud_kb.json（320 条）并新增 categories()。
# app.py 用它检测「进程内残留旧版模块」并自动重载（Streamlit 热重载不会重载 import 的模块）。
KB_SCHEMA_VERSION = 2
KB_MIN_DOCUMENTS = 300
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


def _doc_text(entry: Dict) -> str:
    return "分类：{category}\n场景：{scene}\n诈骗话术：{scam_script}\n反制策略：{counter_strategy}\n关键词：{kw}".format(
        category=entry.get("category", ""),
        scene=entry.get("scene", ""),
        scam_script=entry.get("scam_script", ""),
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
                if self._collection.count() < len(self.entries):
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

    # -- 查询 ---------------------------------------------------------------

    def search(self, query: str, top_k: int = 3) -> List[Dict]:
        query = (query or "").strip()
        if not query:
            return []
        if self._collection is not None:
            try:
                res = self._collection.query(query_texts=[query], n_results=max(1, top_k * 4))
                out = []
                docs = res.get("documents", [[]])[0]
                metas = res.get("metadatas", [[]])[0]
                ids = res.get("ids", [[]])[0]
                distances = (res.get("distances") or [[]])[0]
                for idx, doc in enumerate(docs):
                    meta = metas[idx] if idx < len(metas) else {}
                    out.append(
                        {
                            "id": ids[idx] if idx < len(ids) else "",
                            "category": meta.get("category", ""),
                            "scene": meta.get("scene", ""),
                            "risk": meta.get("risk", "medium"),
                            "tags": [t for t in str(meta.get("tags", "")).split(",") if t],
                            "counter": _field(doc, "反制策略"),
                            "scammer": _field(doc, "诈骗话术"),
                            "score": round(1.0 - float(distances[idx]), 4) if idx < len(distances) else None,
                        }
                    )
                deduped = _dedupe(out, top_k)
                if deduped:
                    return deduped
            except Exception as exc:  # 查询失败退回词法
                self._error = "{}: {}".format(type(exc).__name__, exc)

        return self._lexical_search(query, top_k)

    def _lexical_search(self, query: str, top_k: int) -> List[Dict]:
        q_grams = set(_bigrams(query))
        scored = []
        for entry in self.entries:
            grams = set(_bigrams(_doc_text(entry)))
            overlap = len(q_grams & grams)
            if overlap:
                scored.append((overlap / (len(q_grams) or 1), entry))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        hits = [
            {
                "id": entry["id"],
                "category": entry["category"],
                "scene": entry["scene"],
                "risk": entry["risk_level"],
                "tags": entry["keywords"],
                "counter": entry["counter_strategy"],
                "scammer": entry["scam_script"],
                "score": round(float(score), 4),
            }
            for score, entry in scored
        ]
        return _dedupe(hits, top_k)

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


def _field(doc: str, field: str) -> str:
    for line in str(doc).splitlines():
        if line.startswith(field + "："):
            return line.split("：", 1)[1]
    return ""


def _dedupe(hits: List[Dict], limit: int) -> List[Dict]:
    """同一场景有多个渠道变体，返回前按场景去重，避免三条都是同一套路。"""
    seen, out = set(), []
    for hit in hits:
        key = hit.get("scene") or hit.get("id")
        if key in seen:
            continue
        seen.add(key)
        out.append(hit)
        if len(out) >= max(1, limit):
            break
    return out


@lru_cache(maxsize=1)
def get_store() -> RagStore:
    """进程内单例：首次调用时构建内存集合。"""
    return RagStore()


def retrieve(query: str, top_k: int = 3) -> List[Dict]:
    """对外便捷函数。"""
    return get_store().search(query, top_k=top_k)
