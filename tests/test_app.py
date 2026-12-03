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


def test_冷启动渲染_无异常且恰好三个标签页():
    at = _new_app()

    _assert_no_exception(at, "冷启动首屏")
    assert len(at.tabs) == 3, "预期 3 个标签页，实际 {} 个：{}".format(
        len(at.tabs), [tab.label for tab in at.tabs]
    )


def test_冷启动渲染_三个标签页名称符合产品定义():
    at = _new_app()

    labels = [tab.label for tab in at.tabs]
    assert labels == ["活体与物理破防鉴伪", "AI 蜜罐反制周旋", "司法级举证报告"], (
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

    assert len(at.get("plotly_chart")) >= 1, "活体鉴伪页缺少 rPPG 波形对比图（plotly_chart）"
    assert len(at.chat_input) >= 1, "蜜罐反制页缺少接话输入框（chat_input）"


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


def test_rppg相关系数_稳定为031且波形长度正确():
    data = poxiang.compute_rppg()
    again = poxiang.compute_rppg()

    assert round(data["corr"], 2) == 0.31, "rPPG 相关系数应为 0.31，实际 {}".format(
        round(data["corr"], 2)
    )
    assert data["corr"] == again["corr"], "同一进程两次计算相关系数不一致，随机种子未固定"
    assert data["real"].shape == data["t"].shape == data["fake"].shape == (360,), (
        "rPPG 采样点数应为 30Hz × 12s = 360，实际 {}".format(data["real"].shape)
    )


@pytest.mark.parametrize(
    "utterance,expected_index",
    [
        ("您能把卡号再报一遍吗", 0),
        ("我要转到安全账户吗", 1),
        ("能不能屏幕共享", 2),
        ("验证码发到哪个手机", 3),
    ],
    ids=["card_no", "safe_account", "screen_share", "sms_code"],
)
def test_反制话术_关键词命中预置回复(utterance, expected_index):
    reply = poxiang._pick_reply(utterance)

    assert reply == poxiang.CHAT_REPLIES[expected_index][1], (
        "输入「{}」未命中第 {} 组反制话术，实际返回：{}".format(utterance, expected_index, reply[:40])
    )


def test_反制话术_未命中关键词返回兜底话术():
    reply = poxiang._pick_reply("今天天气不错，你吃饭了吗")

    assert reply == poxiang.CHAT_DEFAULT, "未命中关键词时应返回兜底话术"
