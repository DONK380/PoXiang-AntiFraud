"""破相 PoXiang · 联网采集脚本测试（scripts/web_harvest_kb.py）。

锁的是本次清理的四条底线：

1. ``_decode()`` 对 GBK/GB2312 老站点不乱码（不出现 U+FFFD）；
2. **模板补齐逻辑已彻底删除**（EVOLVE_TEMPLATES / rule_evolve_entries / llm_evolve_entries 等）；
3. 代理只读环境变量，源码里不许再出现硬编码的本机端口；
4. ``harvest()`` 抓不到就 ``inserted=0``，**绝不用模板造条目**——这是最重要的一条。

全部用 monkeypatch 伪造网络响应，不发任何真实请求。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import web_harvest_kb as harvest_kb  # noqa: E402  —— 必须在 sys.path 调整之后导入

HARVEST_SRC = PROJECT_ROOT / "scripts" / "web_harvest_kb.py"


class _FakeResponse:
    """最小 httpx.Response 替身：``_decode()`` 只用到 content / headers / status_code。"""

    def __init__(self, content: bytes, content_type: str = "text/html", status_code: int = 200) -> None:
        self.content = content
        self.headers = {"content-type": content_type}
        self.status_code = status_code
        self.encoding = None


def _rss(*items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<rss><channel>\n{}\n</channel></rss>'.format("\n".join(items))
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# 1. 编码兜底
# ---------------------------------------------------------------------------


def test_decode_UTF8中文正常解出():
    """标准 UTF-8 站点：直接解出中文。"""
    text = "反诈预警：客服要求共享屏幕实施退款诈骗"

    decoded = harvest_kb._decode(_FakeResponse(text.encode("utf-8")))

    assert decoded == text


def test_decode_GBK无charset声明_不乱码():
    """老站点 GBK 编码且 header 不带 charset：必须走 gb18030 兜底，不能解出 U+FFFD。"""
    text = "反诈预警：冒充公检法要求转账到安全账户，请立即挂断并报警"
    raw = text.encode("gbk")
    with pytest.raises(UnicodeDecodeError):  # 先确认这串字节不是合法 UTF-8，否则本用例无意义
        raw.decode("utf-8")

    decoded = harvest_kb._decode(_FakeResponse(raw, content_type="text/html"))

    assert "\ufffd" not in decoded, "GBK 页面解出了替换字符 U+FFFD：{!r}".format(decoded)
    assert decoded == text


def test_decode_GB2312别名走gb18030():
    """header 只写 gb2312 时要按 gb18030 解码（gb2312 是子集，生僻字会炸）。"""
    text = "反诈提醒：验证码等于临时密码，任何人索要都拒绝"
    raw = text.encode("gbk")

    decoded = harvest_kb._decode(_FakeResponse(raw, content_type="text/html; charset=gb2312"))

    assert decoded == text


# ---------------------------------------------------------------------------
# 2. 模板逻辑已删除
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["EVOLVE_TEMPLATES", "_evolve_slots", "rule_evolve_entries", "evolve_entries", "llm_evolve_entries"],
)
def test_模板补齐函数已删除(name):
    """自进化模板链路整体下线，模块里不许再残留任何模板补齐入口。"""
    assert not hasattr(harvest_kb, name), "模板补齐逻辑 {} 仍然存在，应已删除".format(name)


# ---------------------------------------------------------------------------
# 3. 不硬编码代理
# ---------------------------------------------------------------------------


def test_源码不硬编码本地代理端口():
    """代理只能读 HTTP_PROXY/HTTPS_PROXY/ALL_PROXY，源码里不许出现 127.0.0.1:7890。"""
    src = HARVEST_SRC.read_text(encoding="utf-8")

    assert "127.0.0.1:7890" not in src, "源码仍硬编码本机代理 127.0.0.1:7890"


def test_proxy只从环境变量读取(monkeypatch):
    """环境变量没设代理时 _proxy() 必须返回 None，不许自己兜一个默认端口。"""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(key, raising=False)

    assert harvest_kb._proxy() is None


# ---------------------------------------------------------------------------
# 4. Bing apiclick 真实地址还原
# ---------------------------------------------------------------------------


def test_Bing_apiclick链接解出真实地址(monkeypatch):
    """apiclick.aspx?...&url=<encoded> 要还原成目标站点地址，否则入库全是 Bing 跳转链。"""
    rss = _rss(
        "<item>"
        "<title>客服要求共享屏幕实施退款诈骗</title>"
        "<link>http://www.bing.com/news/apiclick.aspx?ref=x&amp;url=https%3a%2f%2fexample.com%2fa</link>"
        "<description>骗子冒充客服引导受害人开启屏幕共享</description>"
        "</item>"
    )
    monkeypatch.setattr(harvest_kb, "_get", lambda url, params=None, retries=2: _FakeResponse(rss))

    docs = harvest_kb.search_bing_news("反诈", limit=5)

    assert docs, "假 RSS 应解析出 1 条"
    assert docs[0]["url"] == "https://example.com/a", "真实地址未还原，实际 {!r}".format(docs[0]["url"])


# ---------------------------------------------------------------------------
# 5. 黑名单过滤
# ---------------------------------------------------------------------------


def test_黑名单过滤刑辩律师软文(monkeypatch):
    """含「律师/辩护/不起诉/委托」的软文必须被剔除，只留真正的反诈新闻。"""
    rss = _rss(
        "<item>"
        "<title>客服要求共享屏幕实施退款诈骗</title>"
        "<link>https://news.example.com/a</link>"
        "<description>骗子冒充客服引导共享屏幕转账</description>"
        "</item>",
        "<item>"
        "<title>专业刑事辩护律师为您争取不起诉</title>"
        "<link>https://lawyer.example.com/b</link>"
        "<description>律所委托，辩护方案咨询</description>"
        "</item>",
    )
    monkeypatch.setattr(harvest_kb, "_get", lambda url, params=None, retries=2: _FakeResponse(rss))

    docs = harvest_kb.search_bing_news("反诈", limit=5)

    assert docs is not None, "应剩 1 条真实新闻"
    titles = [doc["title"] for doc in docs]
    assert not any("辩护" in title or "不起诉" in title for title in titles), "律师软文未被过滤：{}".format(titles)


def test_未安装feedparser时诊断指向依赖缺失(monkeypatch):
    """软导入不能把「缺依赖」伪装成「该关键词 0 条结果」。

    CI 上踩过这个坑：feedparser 没装，BING_DIAG 记成 kind=empty / 「RSS 有效但该关键词
    0 条结果」，看日志的人会去查 RSS 格式，实际是依赖没装。
    """
    rss = _rss(
        "<item>"
        "<title>客服要求共享屏幕实施退款诈骗</title>"
        "<link>https://news.example.com/a</link>"
        "<description>骗子冒充客服引导共享屏幕转账</description>"
        "</item>"
    )
    monkeypatch.setattr(harvest_kb, "feedparser", None)
    monkeypatch.setattr(harvest_kb, "_get", lambda url, params=None, retries=2: _FakeResponse(rss))
    monkeypatch.setattr(
        harvest_kb, "BING_DIAG", {"ok": False, "kind": "", "reason": "", "queries": {}}
    )

    assert harvest_kb.search_bing_news("反诈", limit=5) is None
    diag = harvest_kb.BING_DIAG["queries"]["反诈"]
    assert diag["kind"] == "no_dependency", "缺依赖应记 no_dependency，实际 {}".format(diag["kind"])
    assert "feedparser" in diag["reason"]
    assert harvest_kb.fetch_chinanews_fz(limit=5) is None


# ---------------------------------------------------------------------------
# 6. 抓不到不造假（最重要）
# ---------------------------------------------------------------------------


def test_harvest抓不到就返回0条_不用模板补齐(monkeypatch):
    """三个源全挂时必须 ``inserted == 0`` 且 ``items == []``——不许用模板造条目凑数。"""
    monkeypatch.setattr(harvest_kb, "search_bing_news", lambda query, limit=8: None)
    monkeypatch.setattr(harvest_kb, "fetch_chinanews_fz", lambda limit=8: None)
    monkeypatch.setattr(harvest_kb, "fetch_12321_warn", lambda limit=8: None)

    result = harvest_kb.harvest(limit=3, write_json=False, write_db=False, refresh_rag=False)

    assert result["inserted"] == 0, "抓不到数据却报告新增 {} 条，疑似模板补齐回来了".format(result["inserted"])
    assert result["items"] == [], "抓不到数据却产出 {} 条 item".format(len(result["items"]))
    assert result["fetched"] == 0


# ---------------------------------------------------------------------------
# 附：分类按命中数取最高（泛词不再抢分类）
# ---------------------------------------------------------------------------


def test_分类按命中关键词数取最高_不再首匹配即返回():
    """「AI换脸」只命中 2 词，「验证码/盗刷/短信」命中 3 词 → 应归到验证码类。

    旧实现首匹配即返回（AI换脸排在 CATEGORY_RULES 第一位），会把这条判错。
    """
    assert harvest_kb._category_of("AI换脸 验证码 盗刷 短信") == "验证码与账户盗刷"


def test_泛词转账不再单独决定分类():
    """「转账」已从冒充老板词表里去掉，单靠泛词不该把内容判成财务转账类。"""
    assert harvest_kb._category_of("老板要求立刻转账") == "冒充老板与财务转账"
    assert harvest_kb._category_of("转账") != "冒充老板与财务转账"
