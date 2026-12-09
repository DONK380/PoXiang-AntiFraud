"""破相 PoXiang · RAG 混合检索测试。

锁的是本次修复的三件事：

1. ``search()`` 返回 dict（``results/miss/reason/threshold``），``retrieve()`` 仍返回 list；
2. **miss 判定有效**：无关查询必须被拦住，相关查询不能被误杀；
3. **IDF 加权覆盖率生效**：口语后缀（今天/怎么/么样）会把无关查询的分数拉到阈值以下，
   这是本次修的「高分噪声」病根，必须锁死。

注意：``get_store()`` 带 ``lru_cache``，本文件的用例全部只读，不改 store 状态，
所以共享单例是安全的（避免每条用例重建一次 Chroma 内存集合）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.agent import rag_store  # noqa: E402  —— 必须在 sys.path 调整之后导入


@pytest.fixture(scope="module")
def store() -> rag_store.RagStore:
    return rag_store.get_store()


# ---------------------------------------------------------------------------
# 1. 返回结构
# ---------------------------------------------------------------------------


def test_search返回四键结构且类型正确(store):
    """search() 必须是 dict，且带 results/miss/reason/threshold 四个键。"""
    payload = store.search("刷单垫付了怎么办")

    assert isinstance(payload, dict), "search() 应返回 dict，实际是 {}".format(type(payload).__name__)
    assert set(payload) >= {"results", "miss", "reason", "threshold"}, "缺键：{}".format(
        {"results", "miss", "reason", "threshold"} - set(payload)
    )
    assert isinstance(payload["results"], list)
    assert isinstance(payload["miss"], bool)
    assert isinstance(payload["reason"], str)
    assert isinstance(payload["threshold"], float)


# ---------------------------------------------------------------------------
# 2. 相关性
# ---------------------------------------------------------------------------


def test_客服退款共享屏幕_首选命中同类场景(store):
    """口语化提问也要命中「共享屏幕 / 退款 / 客服」类场景，不能召回到无关分类。"""
    payload = store.search("客服说退款要共享屏幕")

    assert payload["miss"] is False, "这条是相关查询，不应判 miss；reason={}".format(payload["reason"])
    assert payload["results"], "相关查询返回空结果"
    scene = payload["results"][0]["scene"]
    assert "共享屏幕" in scene or "退款" in scene or "客服" in scene, (
        "top1 场景未命中共享屏幕/退款/客服类，实际 scene={!r}".format(scene)
    )


# ---------------------------------------------------------------------------
# 3 & 4. miss 行为 + 硬条件
# ---------------------------------------------------------------------------


def test_无关闲聊_判定未命中且结果为空(store):
    """「今天天气怎么样」必须 miss、results 为空、reason 含「未命中」。"""
    payload = store.search("今天天气怎么样")

    assert payload["miss"] is True, "无关闲聊被误放行，results={}".format(payload["results"][:2])
    assert payload["results"] == [], "miss 为真时 results 必须为空，实际 {} 条".format(len(payload["results"]))
    assert "未命中" in payload["reason"], "reason 未说明未命中，实际 {!r}".format(payload["reason"])


def test_完全无关内容_覆盖率与关键词双零仍判未命中(store):
    """「红烧肉做法」走硬条件（coverage=0 且 kw_hits=0），阈值之外还有这条底线。"""
    payload = store.search("红烧肉做法")

    assert payload["miss"] is True, "完全无关查询被放行，results={}".format(payload["results"][:2])
    assert payload["results"] == []


# ---------------------------------------------------------------------------
# 5. 不能误杀
# ---------------------------------------------------------------------------


def test_验证码被要走_不误杀(store):
    """短查询 + 口语表达也必须召回，不能为压噪声把相关结果一起杀掉。"""
    payload = store.search("验证码被要走")

    assert payload["miss"] is False, "相关查询被误杀，reason={}".format(payload["reason"])
    assert len(payload["results"]) >= 1, "相关查询返回 0 条"


# ---------------------------------------------------------------------------
# 6. IDF 有效性（本次病根的回归锁）
# ---------------------------------------------------------------------------


def test_IDF加权_无关查询分数低于相关查询(store):
    """IDF 加权覆盖率必须把「今天天气怎么样」压到「刷单垫付了怎么办」之下。

    两条查询都用 ``min_score=0.0`` 探一次原始 top1 分数（默认阈值下无关查询的
    ``results`` 为空，拿不到 score），比较的是同一套 final 打分公式的真实输出。
    这一步防的是「口语后缀把无关查询顶到阈值以上」的旧病。
    """
    noise = store.search("今天天气怎么样", top_k=1, min_score=0.0)
    relevant = store.search("刷单垫付了怎么办", top_k=1, min_score=0.0)

    assert noise["results"], "探针调用应能拿到原始 top1 分数"
    assert relevant["results"], "相关查询应能拿到 top1"
    noise_score = noise["results"][0]["score"]
    relevant_score = relevant["results"][0]["score"]

    assert noise_score < relevant_score, (
        "IDF 加权未生效：无关查询 top1={:.4f} 不低于相关查询 top1={:.4f}".format(noise_score, relevant_score)
    )


def test_IDF确实压低高频功能bigram权重(store):
    """机制层锁死：同一个文档，IDF 加权覆盖率必须严格低于裸覆盖率。

    第 6 条锁的是「排序结果」，这条锁的是「机制本身」——高频功能 bigram（今天）
    的权重必须低于未登录 bigram 的默认权重，否则口语后缀会重新把噪声顶上去。
    """
    query = "今天天气怎么样"
    q_grams = set(rag_store._bigrams(query))
    entry = next((item for item in store.entries if "今天" in rag_store._doc_text(item)), None)
    assert entry is not None, "语料里没有含「今天」的条目，无法验证 IDF"

    doc = rag_store._doc_text(entry)
    weighted = rag_store._coverage(q_grams, doc, store._idf, store._idf_default)
    plain = rag_store._coverage(q_grams, doc, None)

    assert store._idf["今天"] < store._idf_default, "高频 bigram「今天」的 IDF 未低于未登录默认权重"
    assert weighted < plain, "IDF 加权未压低覆盖率：加权 {:.4f} 不低于裸值 {:.4f}".format(weighted, plain)


# ---------------------------------------------------------------------------
# 7. retrieve 兼容 list
# ---------------------------------------------------------------------------


def test_retrieve兼容层_仍返回非空list(store):
    """retrieve() 是对外兼容 API，必须继续返回 list（内部取 search()["results"]）。"""
    hits = rag_store.retrieve("刷单垫付了怎么办")

    assert isinstance(hits, list), "retrieve() 返回类型退化成 {}".format(type(hits).__name__)
    assert hits, "retrieve() 返回空列表"


# ---------------------------------------------------------------------------
# 8. top_k
# ---------------------------------------------------------------------------


def test_topk参数被尊重(store):
    """top_k=2 时结果条数不得超过 2。"""
    payload = store.search("刷单垫付了怎么办", top_k=2)

    assert len(payload["results"]) <= 2, "top_k=2 却返回 {} 条".format(len(payload["results"]))


# ---------------------------------------------------------------------------
# 9. category 不进正文
# ---------------------------------------------------------------------------


def test_doc_text不含分类字段(store):
    """category 只做 metadata：拼进正文会让同类条目聚团，必须留在外面。"""
    entry = next((item for item in store.entries if str(item.get("id", "")).startswith("AF-200")), None)
    assert entry is not None, "语料里找不到 AF-200x 人工条目"

    doc = rag_store._doc_text(entry)

    assert "分类：" not in doc, "category 被拼进了检索正文：{!r}".format(doc[:80])
