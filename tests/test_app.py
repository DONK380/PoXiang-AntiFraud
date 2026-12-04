"""破相 PoXiang · Streamlit 应用 pytest 测试（测试工程师 Tess）。

覆盖层：
  1. 正常路径 —— 冷启动渲染、三标签页关键内容、报告生成、蜜罐接管
  2. 边界条件 —— 连续两次 run（幂等）、上传器空值 / 有值、报告生成前无下载按钮
  3. 异常分支 —— 页面渲染不得出现 st.exception / st.error；PDF 结构不得为空文件

约定：
  - 每个 test 内自建 AppTest 实例，用例之间不共享 Streamlit 会话状态；
  - 断言信息用中文，失败时能直接定位是哪条需求没满足；
  - 不使用宽松断言（不放宽 pdf 长度 / 文件头 / 页数校验）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / "app.py"
DEFAULT_TIMEOUT = 60

# 供纯函数级用例直接调用（app.py 模块级无 st 调用，导入安全）
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import app as poxiang  # noqa: E402  —— 必须在 sys.path 调整之后导入


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _new_app() -> AppTest:
    """新建并首跑一个 AppTest 实例（不跨用例复用）。"""
    assert APP_PATH.is_file(), "被测文件不存在：{}".format(APP_PATH)
    return AppTest.from_file(str(APP_PATH), default_timeout=DEFAULT_TIMEOUT).run()


def _page_text(at: AppTest) -> str:
    """收集页面全部文本类元件内容，用于关键词检索（不依赖元素层级）。"""
    parts = []
    for attr in ("markdown", "header", "subheader", "title", "caption", "text", "warning", "error"):
        for element in getattr(at, attr):
            parts.append(str(getattr(element, "value", "")))
    return "\n".join(parts)


def _find_button(at: AppTest, keyword: str):
    """按 label 子串查找按钮（label 含 emoji，不做全等匹配）。"""
    matched = [button for button in at.button if keyword in button.label]
    assert matched, "未找到包含「{}」的按钮，当前页面按钮：{}".format(
        keyword, [button.label for button in at.button]
    )
    return matched[0]


def _assert_no_exception(at: AppTest, scene: str) -> None:
    """统一断言：无未捕获异常、无 st.error 分支被触发。"""
    assert len(at.exception) == 0, "{}：出现未捕获异常 {}".format(
        scene, [str(exc.value)[:200] for exc in at.exception]
    )
    assert len(at.error) == 0, "{}：页面走到 st.error 分支 {}".format(
        scene, [str(err.value)[:200] for err in at.error]
    )


# ---------------------------------------------------------------------------
# 用例 1：冷启动无异常 + 三标签页（对应要求 1）
# ---------------------------------------------------------------------------


def test_冷启动渲染_无异常且恰好四个标签页():
    at = _new_app()

    _assert_no_exception(at, "冷启动首屏")
    assert len(at.tabs) == 4, "预期 4 个标签页，实际 {} 个：{}".format(
        len(at.tabs), [tab.label for tab in at.tabs]
    )


def test_冷启动渲染_四个标签页名称符合产品定义():
    at = _new_app()

    labels = [tab.label for tab in at.tabs]
    assert labels == ["活体与物理破防鉴伪", "AI 蜜罐反制周旋", "司法级举证报告", "☁️ 云原生观测台"], (
        "标签页名称与任务书不一致，实际：{}".format(labels)
    )


# ---------------------------------------------------------------------------
# 用例 2：三页关键内容就位（对应要求 2）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "keyword",
    ["rPPG", "破防指令", "蜜罐", "举证"],
    ids=["rppg", "challenge_response", "honeypot", "evidence"],
)
def test_关键文案就位_页面可检索到核心关键词(keyword):
    at = _new_app()

    text = _page_text(at)
    assert keyword in text, "页面文本中检索不到关键词「{}」，说明对应模块内容缺失".format(keyword)


def test_关键组件就位_rPPG图表与聊天输入存在():
    at = _new_app()

    assert any(item.key == "hp_chat_manual" for item in at.text_input), "蜜罐反制页缺少接话输入框（hp_chat_manual）"

    # v2.0：波形图在分析完成后才渲染，这里走「一键加载演示数据」的真实交互路径
    _find_button(at, "一键加载演示数据").click().run()
    _assert_no_exception(at, "加载演示数据后")
    assert len(at.get("plotly_chart")) >= 1, "加载演示数据后仍缺少 rPPG 波形对比图"


def test_加载演示数据_展示心率信噪比与物理破防面板():
    at = _new_app()

    _find_button(at, "一键加载演示数据").click().run()
    _assert_no_exception(at, "加载演示数据后")

    text = _page_text(at)
    for keyword in ("心率 BPM", "信噪比 SNR", "综合风险", "物理破防判定", "异常时间戳"):
        assert keyword in text, "演示数据结果缺少「{}」区块".format(keyword)

    assert "内置演示数据" in text, "演示数据必须显式标注来源，避免被误认为真实检测"


# ---------------------------------------------------------------------------
# 用例 3：上传器（对应要求 3）—— 空值 + 有值两条边界
# ---------------------------------------------------------------------------


def test_视频上传器_存在且初始为空():
    at = _new_app()

    assert len(at.file_uploader) >= 1, "缺少 st.file_uploader，视频取证台不可用"
    assert at.file_uploader[0].value is None, "首屏上传器应无文件，实际：{}".format(
        at.file_uploader[0].value
    )


def test_无上传文件_展示演示占位面板而非报错():
    at = _new_app()

    _assert_no_exception(at, "无上传文件首屏")
    assert "当前为演示模式" in _page_text(at), "无上传文件时应展示演示模式占位说明"


def test_上传视频后_页面展示当前检材信息且不崩溃():
    at = _new_app()

    fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2048
    at.file_uploader[0].upload("sample_face_attack.mp4", fake_mp4, "video/mp4").run()

    _assert_no_exception(at, "上传视频后")
    text = _page_text(at)
    assert "当前检材" in text and "sample_face_attack.mp4" in text, (
        "上传视频后未展示检材信息卡（文件名缺失）"
    )


# ---------------------------------------------------------------------------
# 用例 4 / 7：报告生成分支 + PDF 结构（对应要求 4、7）
# ---------------------------------------------------------------------------


def test_生成报告前_不出现下载按钮():
    at = _new_app()

    assert len(at.download_button) == 0, "未生成报告时不应出现下载按钮，实际 {} 个".format(
        len(at.download_button)
    )


def test_点击生成报告_产出合法PDF字节并出现下载按钮():
    at = _new_app()

    _find_button(at, "生成司法级举证报告").click().run()

    _assert_no_exception(at, "点击生成司法级举证报告")
    pdf_bytes = at.session_state["pdf_bytes"]
    assert isinstance(pdf_bytes, bytes), "session_state['pdf_bytes'] 应为 bytes，实际 {}".format(
        type(pdf_bytes)
    )
    assert len(pdf_bytes) > 5000, "PDF 体积仅 {} 字节，疑似空文件假通过".format(len(pdf_bytes))
    assert pdf_bytes[:5] == b"%PDF-", "PDF 文件头异常：{!r}".format(pdf_bytes[:8])
    assert len(at.download_button) >= 1, "报告生成后未出现 download_button"
    assert "generate_and_archive_pdf" in _page_text(at), "报告页未展示 MCP 工具归档记录"


def test_生成的PDF_结构完整含页数标记与结束符():
    at = _new_app()
    _find_button(at, "生成司法级举证报告").click().run()

    pdf_bytes = at.session_state["pdf_bytes"]
    assert pdf_bytes, "未取到 pdf_bytes，报告生成分支可能未执行"
    assert b"%%EOF" in pdf_bytes, "PDF 缺少 %%EOF 结束符，文件可能被截断"
    page_counts = [int(n) for n in re.findall(rb"/Count\s+(\d+)", pdf_bytes)]
    assert page_counts, "PDF 中未找到 /Count 页数标记，无法确认存在有效页面"
    assert max(page_counts) >= 1, "PDF 页数标记为 {}，报告为空".format(page_counts)


def test_报告payload_证据链哈希自洽():
    payload = poxiang.build_evidence_payload()

    assert len(payload["evidence"]) == 4, "证据链应含 4 条证据，实际 {} 条".format(
        len(payload["evidence"])
    )
    for item in payload["evidence"]:
        assert re.fullmatch(r"[0-9a-f]{64}", item["sha256"]), "证据 {} 的 SHA-256 格式非法".format(
            item["id"]
        )

    recomputed = poxiang.sha256_of({k: v for k, v in payload.items() if k != "sha256"})
    assert recomputed == payload["sha256"], "报告整体哈希与要素对不上，证据链完整性被破坏"


# ---------------------------------------------------------------------------
# 用例 5：蜜罐起始状态与接管（对应要求 5）
# ---------------------------------------------------------------------------


def test_蜜罐页_存在一键开启AI替身按钮():
    at = _new_app()

    button = _find_button(at, "一键开启 AI 替身")
    assert button.key == "hp_takeover", "蜜罐接管按钮 key 异常：{}".format(button.key)


def test_点击一键开启AI替身_不崩溃且进入接管状态():
    at = _new_app()

    _find_button(at, "一键开启 AI 替身").click().run()

    _assert_no_exception(at, "点击一键开启 AI 替身")
    assert at.session_state["hp_active"] is True, "接管后 hp_active 应为 True"
    assert at.session_state["hp_step"] == len(poxiang.HONEYPOT_SCRIPT), (
        "接管后应铺满全部 {} 条话术，实际 hp_step={}".format(
            len(poxiang.HONEYPOT_SCRIPT), at.session_state["hp_step"]
        )
    )

    text = _page_text(at)
    assert "MCP LIVE TRACE" in text, "接管后应出现 MCP 协议实时追踪面板"
    assert "tools/list" in text, "MCP 面板缺少 tools/list 发现记录"


def test_长视频_默认只分析前15秒():
    import inspect

    rppg_sig = inspect.signature(poxiang.rppg_module.analyze_video)
    assert rppg_sig.parameters["max_seconds"].default == 15.0, "rPPG 默认应只分析前 15 秒"
    assert rppg_sig.parameters["sample_fps"].default == 30.0, "rPPG 应尽量保持原帧率"

    mp_sig = inspect.signature(poxiang.physical_module.analyze_video)
    assert mp_sig.parameters["max_seconds"].default == 15.0, "物理破防默认应只分析前 15 秒"
    sample_fps = mp_sig.parameters["sample_fps"].default
    assert 10.0 <= sample_fps <= 15.0, "物理破防抽帧应在 10–15 FPS，实际 {}".format(sample_fps)


def test_蜜罐推进一步_对话轮次加一():
    at = _new_app()

    _find_button(at, "推进一回合").click().run()

    _assert_no_exception(at, "点击推进一回合")
    assert at.session_state["hp_step"] == 1, "推进一回合后 hp_step 应为 1，实际 {}".format(
        at.session_state["hp_step"]
    )


def test_蜜罐重置对话_回到初始待接管状态():
    at = _new_app()

    _find_button(at, "一键开启 AI 替身").click().run()
    _find_button(at, "重置对话").click().run()

    _assert_no_exception(at, "点击重置对话")
    assert at.session_state["hp_step"] == 0, "重置后 hp_step 应归零，实际 {}".format(
        at.session_state["hp_step"]
    )
    assert at.session_state["hp_active"] is False, "重置后 hp_active 应为 False"
    assert "待接管" in _page_text(at), "重置后应回到「待接管」初始态"


# ---------------------------------------------------------------------------
# 用例 6：幂等性（对应要求 6）
# ---------------------------------------------------------------------------


def test_连续两次运行_无异常且页面稳定():
    at = AppTest.from_file(str(APP_PATH), default_timeout=DEFAULT_TIMEOUT).run()
    first_tabs = [tab.label for tab in at.tabs]

    at.run()
    at.run()

    _assert_no_exception(at, "连续三次 run")
    assert [tab.label for tab in at.tabs] == first_tabs, "重复运行后标签页结构发生变化"
    assert len(at.file_uploader) == 1, "重复运行产生重复上传器，说明状态未隔离"


# ---------------------------------------------------------------------------
# 纯函数级：rPPG 数值与话术路由（佐证 UI 数字非硬编码）
# ---------------------------------------------------------------------------


def test_rppg_纯信号处理_能还原已知心率():
    """给 72 BPM 的合成脉搏叠加噪声，滤波 + FFT 后应还原到 ±3 BPM。"""
    fs = 30.0
    t = np.arange(0.0, 20.0, 1.0 / fs)
    f0 = 72.0 / 60.0
    rng = np.random.default_rng(1)
    sig = np.sin(2 * np.pi * f0 * t)
    sig += 0.4 * np.sin(2 * np.pi * 2 * f0 * t + 0.3)
    sig += 0.35 * rng.standard_normal(t.size)

    filtered = poxiang.rppg_module.bandpass_filter(sig, fs)
    bpm, snr_db, peak_hz = poxiang.rppg_module.compute_bpm(filtered, fs)

    assert abs(bpm - 72.0) <= 3.0, "72 BPM 输入被还原为 {:.2f} BPM，超出 ±3 容差".format(bpm)
    assert abs(peak_hz - 1.2) <= 0.05, "FFT 主峰应在 1.2 Hz 附近，实际 {:.3f} Hz".format(peak_hz)
    assert snr_db > 3.0, "合成信号信噪比应显著为正，实际 {:.2f} dB".format(snr_db)


def test_rppg_演示数据_可复现且形态正确():
    demo = poxiang.rppg_module.demo_result(bpm=72)
    again = poxiang.rppg_module.demo_result(bpm=72)

    assert 60.0 <= demo.bpm <= 85.0, "演示心率应落在 60–85 BPM，实际 {:.1f}".format(demo.bpm)
    assert demo.waveform.shape == demo.times.shape == demo.reference.shape == (360,), (
        "演示数据采样点应为 30Hz × 12s = 360"
    )
    assert demo.source == "demo" and demo.snr_db > 0, "演示数据应标记来源且 SNR 为正"
    assert np.allclose(demo.waveform, again.waveform), "固定随机种子下演示波形应可复现"


def test_损坏视频_抛出友好中文错误而非堆栈():
    import os
    import tempfile

    from modules.vision import rppg as rppg_module

    handle = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4")
    handle.write(b"this is not a real mp4 file" * 200)
    handle.close()
    try:
        with pytest.raises(rppg_module.RppgError) as excinfo:
            rppg_module.analyze_video(handle.name)
        message = str(excinfo.value)
        assert "视频" in message, "错误提示应说明是视频问题，实际：{}".format(message)
        assert "Traceback" not in message
    finally:
        os.unlink(handle.name)


def test_物理破防_演示数据_输出有序异常时间戳():
    demo = poxiang.physical_module.demo_result()

    assert demo.risk_score >= 55.0, "演示样本应给出高风险判定"
    assert len(demo.events) >= 3, "演示样本应包含侧脸 / 遮挡 / 跳变三类异常"
    stamps = [event.t for event in demo.events]
    assert stamps == sorted(stamps), "异常时间戳应按时间升序"
    assert all(event.kind and event.detail for event in demo.events), "每条异常需有类型与详情"
    assert demo.source == "demo"


@pytest.mark.parametrize(
    "utterance,expected",
    [
        ("我是市公安局经侦支队的，你的账户涉嫌洗钱，要转到安全账户核查", "冒充公检法"),
        ("我这里有个刷单任务，垫付一单返利 20%", "刷单返利"),
        ("导师带你炒股，下载内部 APP 入金", "虚假投资理财"),
        ("我是你领导，在开会不方便接电话，先转一笔保证金", "冒充熟人 / AI 换脸"),
    ],
    ids=["police", "brushing", "investment", "boss"],
)
def test_意图识别_命中典型诈骗场景(utterance, expected):
    intent, confidence = poxiang.honeypot_graph.detect_intent(utterance)

    assert intent == expected, "「{}」被识别为「{}」，期望「{}」".format(utterance[:16], intent, expected)
    assert confidence >= 0.45, "置信度应高于基线，实际 {:.2f}".format(confidence)


def test_实体提取_识别卡号链接与手机号():
    text = "把 6222 0202 0011 8899 356 转过来，链接 https://pay-verify.top/abc 点开，电话 13800138000"
    entities = poxiang.honeypot_graph.extract_entities(text)

    assert entities["cards"] == ["6222020200118899356"], "未正确提取银行卡号：{}".format(entities["cards"])
    assert any("pay-verify.top" in link for link in entities["links"]), "未提取涉诈链接"
    assert "13800138000" in entities["phones"], "未提取手机号"


def test_知识库_覆盖300条以上及要求场景():
    store = poxiang.rag_store.get_store()
    stats = store.stats()

    assert stats["documents"] >= 300, "知识库条目应不少于 300 条，实际 {}".format(stats["documents"])
    assert stats["categories"] >= 10, "知识库应覆盖 10 大类，实际 {} 类".format(stats["categories"])
    assert str(stats["source"]).startswith("json"), "知识库应来自 data/antifraud_kb.json"
    for query, keyword in [
        ("AI 换脸 熟人 视频 借钱", "换脸"),
        ("老板 财务 转账 保证金", "老板"),
        ("安全账户 涉案 公检法", "安全账户"),
        ("刷单 垫付 返利", "刷单"),
        ("退款 验证码 客服", "验证码"),
        ("原始股 导师 投资", "投资"),
    ]:
        hits = store.search(query, top_k=3)
        assert hits, "查询「{}」无召回".format(query)
        blob = " ".join(
            "{}{}{}".format(
                hit.get("category", ""), hit["scene"], "".join(hit.get("tags") or [])
            )
            for hit in hits
        )
        assert keyword in blob, "查询「{}」召回结果未覆盖关键词「{}」".format(query, keyword)
        scenes = [hit["scene"] for hit in hits]
        assert len(scenes) == len(set(scenes)), "检索结果未按场景去重：{}".format(scenes)


def test_知识库JSON_结构可被CI校验器接受():
    import json
    from pathlib import Path

    kb_path = Path(poxiang.__file__).resolve().parent / "data" / "antifraud_kb.json"
    payload = json.loads(kb_path.read_text(encoding="utf-8"))
    entries = payload["entries"]

    assert len(entries) >= 300
    required = {"id", "category", "scene", "scam_script", "risk_level", "counter_strategy", "keywords"}
    assert all(required <= set(item) for item in entries), "存在字段缺失的条目"
    assert len({item["id"] for item in entries}) == len(entries), "条目 id 存在重复"
    assert len({item["scam_script"] for item in entries}) == len(entries), "话术存在重复"
    assert {item["risk_level"] for item in entries} <= {"high", "medium", "low"}


def test_知识库自进化_写入后可检索并导出():
    import json

    store = poxiang.rag_store.get_store()
    before = store.stats()["documents"]
    entry = store.add_entry(
        scene="测试用例：冒充社区网格员上门登记",
        scam_script="自称社区网格员，需要登记银行卡和验证码发放补贴。",
        counter_strategy="要求出示工作证并拨打社区电话核实，不提供任何验证码。",
        category="验证码与账户盗刷",
        risk_level="high",
        keywords=["网格员", "补贴", "验证码"],
    )

    assert store.stats()["documents"] == before + 1, "写入后条目数未增加"
    assert entry["id"].startswith("EV-"), "自进化条目应使用 EV- 前缀 id"

    hits = store.search("网格员 登记 银行卡 补贴", top_k=5)
    assert any(hit["scene"] == entry["scene"] for hit in hits), "新写入条目未被检索到"

    snippet = json.loads(store.export_entries([entry]))
    assert snippet["count"] == 1 and snippet["entries"][0]["id"] == entry["id"], "导出片段不合法"


def test_MCP工具链_威胁情报与PDF归档():
    intel = poxiang.mcp_bridge.call_tool("check_threat_intel", {"target": "https://pay-verify.top/login"})
    assert intel["ok"] and intel["transport"] == "mcp", "威胁情报工具未通过 MCP 协议调用"
    assert intel["result"]["risk"] in ("high", "medium"), "高危域名应给出中高风险"

    archive = poxiang.mcp_bridge.call_tool(
        "generate_and_archive_pdf",
        {
            "report": {
                "bpm": 72,
                "snr_db": 18.4,
                "risk_score": 57,
                "verdict": "中风险 · 建议人工复核",
                "account": "6222020200118899356",
                "physical_events": [{"t": 3.2, "kind": "大角度侧脸", "detail": "偏航 52°"}],
            }
        },
    )
    assert archive["ok"], "MCP PDF 工具失败：{}".format(archive.get("error"))
    payload = archive["result"]
    assert payload["bytes"] > 4000 and payload["pages"] >= 1
    assert len(payload["sha256"]) == 64, "SHA-256 指纹长度不正确"


def test_蜜罐工作流_输出trace与MCP调用():
    result = poxiang.honeypot_graph.run_turn(
        "我是经侦支队的，你的账户涉案，请把钱转到安全账户 6222 0202 0011 8899 356",
        turn_index=0,
    )

    assert result["intent"] == "冒充公检法"
    assert result["entities"]["cards"] == ["6222020200118899356"]
    tools = [call.get("tool") for call in result["mcp_calls"]]
    assert "check_threat_intel" in tools, "工作流未调用威胁情报工具"
    levels = {item["level"] for item in result["trace"]}
    assert {"GRAPH", "CALL", "RESPONSE"} <= levels, "trace 缺少完整协议往返记录"


class _LegacyStore:
    """模拟线上旧进程缓存下来的旧版 RagStore：只有 entries，没有 categories()。"""

    def __init__(self):
        self.entries = [
            {"category": "冒充公检法"},
            {"category": "刷单返利与兼职"},
            {"category": "冒充公检法"},
            {"category": ""},
            "不是字典的脏数据",
        ]


def test_知识库分类_旧版Store缺少categories方法时仍可回退():
    cats = poxiang._kb_categories(_LegacyStore())

    assert cats == ["冒充公检法", "刷单返利与兼职"], "回退逻辑应按首次出现顺序去重并跳过脏数据，实际：{}".format(cats)


def test_知识库分类_正常Store返回全部10类():
    cats = poxiang._kb_categories(poxiang.rag_store.get_store())

    assert len(cats) == 10, "知识库应有 10 个分类，实际 {} 个：{}".format(len(cats), cats)
    assert "AI换脸与拟声冒充" in cats, "分类列表缺少「AI换脸与拟声冒充」"


class _OldStoreWithDocs:
    """模拟更早期的实现：条目挂在 docs 上，且没有 categories()。"""

    def __init__(self):
        self.docs = [
            {"category": "冒充公检法"},
            {"category": "验证码与账户盗刷"},
        ]

    def stats(self):
        return {"documents": 2}


def test_知识库分类_兼容docs属性名():
    cats = poxiang._kb_categories(_OldStoreWithDocs())

    assert cats == ["冒充公检法", "验证码与账户盗刷"], "应兼容 docs 属性，实际：{}".format(cats)


def test_知识库计数_以条目实际内容为准():
    # 用独立实例，避免受其他用例向单例 add_entry 的影响
    store = poxiang.rag_store.RagStore()
    doc, cat = poxiang._kb_counts(store)

    assert doc == 320, "条目数应读 JSON 语料的 320 条，实际 {}".format(doc)
    assert cat == 10, "分类数应为 10，实际 {}".format(cat)


def test_模块自愈_检测到旧版schema时自动重载():
    """线上曾出现「34 条 / 0 类」：进程里残留 v3 的 rag_store，热重载不会重载它。"""
    original = getattr(poxiang.rag_store, "KB_SCHEMA_VERSION", 0)
    try:
        poxiang.rag_store.KB_SCHEMA_VERSION = 0          # 伪装成旧版模块
        poxiang._ensure_fresh_modules()                  # 触发自愈
        assert getattr(poxiang.rag_store, "KB_SCHEMA_VERSION", 0) >= 2, "旧版模块未被重载"
        doc, cat = poxiang._kb_counts(poxiang.rag_store.get_store())
        assert doc >= 320 and cat == 10, "重载后仍读不到 320+ 条 / 10 类：{} / {}".format(doc, cat)
    finally:
        poxiang.rag_store.KB_SCHEMA_VERSION = original if original else 2
