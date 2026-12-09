"""破相 PoXiang · 词法召回性能用例（``RagStore._augment_lexical``）。

锁的是「语料扩容后检索不退化」这条底线：

- 改造前 ``_augment_lexical`` 每次查询都遍历全库、对每条算 ``_doc_text`` + ``_coverage``：
  158 条时 ~20ms，1500 条退化成 130ms+；
- 改造后用 bigram 倒排索引沿查询 bigram 累加 IDF 权重，全库遍历那部分降到亚毫秒级。

**口径（重要）**：``_augment_lexical`` 的主要耗时不是倒排链（1500 条实测 0.3ms），
而是候选池前 ``top_k*8=24`` 条正文的 ``_hash_vector``（字符 2/3-gram md5），
所以本用例的断言必须：①用**接近真实长度的正文**（真实 KB 的 ``_doc_text`` 中位 149 / 均值 192 字，
深度稿更长），②按**中位数**而不是单次耗时判（偶发 GC/调度抖动会让 p90 冲到 55-59ms）。
用短合成稿测出来的 7ms 不代表线上口径，别拿它当余量证据。

为免建 1000 条 Chroma 集合（太慢），这里用 ``RagStore.__new__`` 造空壳、只填词法召回
需要的字段（``entries`` / ``_inverted`` / ``_idf``），不碰向量库。
"""

from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.agent import rag_store  # noqa: E402  —— 必须在 sys.path 调整之后导入

# 性能用例：仓库没有 pytest.ini 注册自定义 marker（新增配置文件超出本任务授权），
# 用 skipif(False, reason=...) 显式标注「这是性能基准」，避免 PytestUnknownMarkWarning。
perf_test = pytest.mark.skipif(False, reason="性能基准用例（语料扩容后检索不得退化）")

QUERY = "冒充公检法要求转账到安全账户"

# 10 类互不重叠的合成话术：真实语料的 bigram 命中面远小于全库，用同质语料压测会把
# 倒排索引的收益抹平（每条都命中 query），失去基准意义。
_TOPICS = [
    ("冒充公检法", "自称市公安局经侦支队，称身份证被冒用开立涉案账户，要求把钱转到安全账户核查。", ["公检法", "安全账户", "涉案"]),
    ("冒充客服退款", "自称电商客服，称订单异常要退款，要求下载会议软件共享屏幕并索要验证码。", ["客服", "退款", "共享屏幕"]),
    ("刷单返利", "招聘兼职刷单，前几单小额返利，随后要求垫付大额货款完成连单任务。", ["刷单", "垫付", "返利"]),
    ("杀猪盘投资", "网恋对象推荐内部投资渠道，稳赚不赔，先小赚后加大投入无法提现。", ["投资", "杀猪盘", "理财"]),
    ("冒充老板转账", "冒充公司老板添加财务，称合同货款紧急，要求先垫付货款再补审批。", ["老板", "财务", "货款"]),
    ("熟人换号借钱", "冒充子女换号后发短信，称手机丢失急需借钱交学费。", ["熟人", "换号", "借钱"]),
    ("贷款征信", "称可注销校园贷、修复征信，要求缴纳保证金并下载陌生 App。", ["贷款", "征信", "保证金"]),
    ("验证码盗刷", "称账户异常需要核验，索要手机短信验证码完成盗刷。", ["验证码", "盗刷", "短信"]),
    ("AI换脸拟声", "用 AI 换脸与拟声合成视频，冒充亲友视频通话里要求汇款。", ["换脸", "拟声", "数字人"]),
    ("票务理赔", "称航班取消可理赔，要求点击陌生链接填写银行卡与验证码。", ["航班", "票务", "理赔"]),
]


# 真实案件稿的正文比模板长得多：按 0/2/4/6 段填充抽成不同长度，让候选池里的
# ``_hash_vector`` 开销接近线上（真实 KB 的 _doc_text 中位 149 / 均值 192 字）。
_FILLER = (
    "据办案检察官介绍，受害人起初并未察觉异常，直到多次提现失败才报警，"
    "警方查询资金流水后发现涉案账户层层转移，目前案件正在进一步办理中。"
)


def _entry(idx: int) -> dict:
    """造一条合成条目：10 类模板轮转、带唯一编号、正文长度按真实分布分档。"""
    category, script, keywords = _TOPICS[idx % len(_TOPICS)]
    filler = _FILLER * (0, 2, 4, 6)[idx % 4]
    return {
        "id": "PF-{:05d}".format(idx),
        "category": category,
        "scene": "{}场景第 {:04d} 例".format(category, idx),
        "scam_script": "{}（编号 {:04d}）{}".format(script, idx, filler),
        "risk_level": "high" if idx % 3 else "medium",
        "counter_strategy": "挂断后回拨官方号码核实，不转账、不共享屏幕、不提供验证码。" + filler[: len(filler) // 3],
        "keywords": list(keywords),
    }


def _make_store(count: int) -> rag_store.RagStore:
    """只装配词法召回所需字段的空壳 store（不建 Chroma 集合）。"""
    store = rag_store.RagStore.__new__(rag_store.RagStore)
    store.entries = [_entry(idx) for idx in range(count)]
    store._df = Counter()
    store._inverted = {}
    store._idf = {}
    store._idf_default = 1.0
    store._build_lexical_index()
    store._collection = None
    store._added = []
    store.backend = "fallback"
    store.source = "synthetic"
    store.threshold = rag_store.DEFAULT_THRESHOLD
    store._error = ""
    return store


def _median_ms(store: rag_store.RagStore, query: str = QUERY, rounds: int = 20) -> float:
    """``_augment_lexical`` 的中位耗时（ms）：20 次取中位，避开首次预热与偶发 GC 抖动。"""
    store._augment_lexical(query, [], top_k=3)  # 预热一次，别把首次 JIT/分配算进去
    samples = []
    for _ in range(rounds):
        started = time.perf_counter()
        store._augment_lexical(query, [], top_k=3)
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    return samples[len(samples) // 2]


@perf_test
def test_千五百条真实长度语料中位召回低于50毫秒():
    """1500 条真实长度语料下 ``_augment_lexical`` **中位**耗时必须 < 50ms。

    单次断言会误报：同一语料 p90 可到 55-59ms（GC/调度抖动），中位数才是可复现口径。
    改造前同规模约 130-140ms。
    """
    store = _make_store(1500)

    elapsed = _median_ms(store)

    assert elapsed < 50.0, "1500 条语料词法召回中位耗时 {:.2f}ms，超过 50ms 上限".format(elapsed)


def test_倒排索引候选集与全库遍历完全一致():
    """倒排索引只是剪枝，不能改变候选集：覆盖率 > 0 ⇔ 查询与文档至少共用一个 bigram。

    ``top_k`` 取到全库规模，确保不触发 ``top_k * 8`` 的截断，两侧集合应完全相等。
    """
    store = _make_store(400)
    q_grams = set(rag_store._bigrams(QUERY))

    expected = {
        entry["id"]
        for entry in store.entries
        if rag_store._coverage(q_grams, rag_store._doc_text(entry), store._idf, store._idf_default) > 0
    }
    got = {
        entry["id"]
        for _, _, entry in store._augment_lexical(QUERY, [], top_k=len(store.entries))
    }

    assert expected, "合成语料里应有命中条目，否则本用例无意义"
    assert got == expected, "倒排索引剪枝改变了候选集：多出 {} / 少了 {}".format(
        sorted(got - expected)[:5], sorted(expected - got)[:5]
    )


def test_增量写入的条目能被词法召回():
    """``add_entry`` 必须同步维护倒排索引，否则新沉淀的套路永远补不进候选。"""
    store = _make_store(50)
    added = store.add_entry(
        scene="假冒航空客服改签诈骗",
        scam_script="自称航空公司客服，称航班取消需改签并缴纳手续费，索要验证码。",
        counter_strategy="挂断后拨航空公司官方客服核实，不向个人账户转账。",
        category="冒充客服退款与理赔",
        risk_level="high",
        keywords=["航班", "改签", "客服"],
    )

    got = {entry["id"] for _, _, entry in store._augment_lexical("机票改签要求转账", [], top_k=10)}

    assert added["id"] in got, "add_entry 写入的条目未被词法召回（倒排索引未增量维护）"
