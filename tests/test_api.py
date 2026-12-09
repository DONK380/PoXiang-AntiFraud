"""破相 PoXiang · FastAPI 接口测试（v5.1）。

用 FastAPI TestClient 直接打接口，不启动 uvicorn、不占端口：

- 健康检查：版本、知识库规模、模块可用性
- 蜜罐对话：意图识别 + 情报提取
- 知识库自进化：写入后条目数 +1
- 视频鉴伪：文件类型白名单、坏视频的中文错误（422），不外泄堆栈
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.server import ENGINE_VERSION, app  # noqa: E402  —— 必须在 sys.path 调整之后导入


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as c:
        yield c


def test_健康检查_返回版本与知识库规模(client):
    resp = client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == ENGINE_VERSION
    assert body["status"] in {"ok", "degraded"}
    import json

    expected = json.loads((PROJECT_ROOT / "data" / "antifraud_kb.json").read_text(encoding="utf-8"))["count"]
    assert body["kb"]["documents"] == expected, "知识库条数应等于 JSON 语料实际条数 {}，实际 {}".format(
        expected, body["kb"]["documents"]
    )
    assert body["kb"]["categories"] == 10, "分类应为 10 类，实际 {}".format(body["kb"]["categories"])
    assert set(body["modules"]) == {"rppg", "mediapipe", "langgraph", "mcp"}


def test_健康检查_暴露uptime与引擎标识(client):
    body = client.get("/health").json()

    assert body["uptime_seconds"] >= 0
    assert "PoXiang v5.1" in body["engine"]


def test_swagger文档可访问(client):
    resp = client.get("/docs")

    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]


def test_蜜罐对话_识别冒充公检法并提取卡号(client):
    resp = client.post(
        "/api/v1/honeypot/chat",
        json={
            "utterance": "我是经侦支队的，你的账户涉案，请把钱转到安全账户 6222 0202 0011 8899 356",
            "turn_index": 0,
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "冒充公检法"
    assert body["reply"], "反制回复不能为空"
    assert "6222020200118899356" in body["entities"]["cards"]
    assert isinstance(body["trace"], list) and body["trace"]


def test_蜜罐对话_空话术被拒绝(client):
    resp = client.post("/api/v1/honeypot/chat", json={"utterance": ""})

    assert resp.status_code == 422, "空话术应被 Pydantic 校验拦下"


def test_知识库自进化_写入后条目数增加(client):
    before = client.get("/health").json()["kb"]["documents"]

    resp = client.post(
        "/api/v1/kb/evolve",
        json={
            "scene": "API 测试：冒充 4S 店称车辆补贴",
            "scam_script": "自称 4S 店售后，称有新能源购车补贴需先缴纳手续费。",
            "counter_strategy": "挂断后拨打厂家官方客服核实，绝不经私人账户缴费。",
            "category": "冒充客服退款与理赔",
            "risk_level": "high",
            "keywords": ["补贴", "4S店"],
        },
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["entry"]["id"].startswith("EV-")
    assert body["kb"]["documents"] == before + 1, "写入后条目数应 +1"


def test_知识库自进化_非法风险等级被拒绝(client):
    resp = client.post(
        "/api/v1/kb/evolve",
        json={
            "scene": "非法等级",
            "scam_script": "测试话术内容足够长以通过最小长度校验。",
            "counter_strategy": "测试反制策略内容足够长。",
            "risk_level": "critical",
        },
    )

    assert resp.status_code == 422


def test_视频鉴伪_拒绝非白名单扩展名(client):
    resp = client.post(
        "/api/v1/detect/video",
        files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
    )

    assert resp.status_code == 415
    assert "不支持的文件类型" in resp.json()["detail"]


def test_视频鉴伪_坏视频返回中文错误而非堆栈(client):
    resp = client.post(
        "/api/v1/detect/video",
        files={"file": ("broken.mp4", b"not a real video stream", "video/mp4")},
    )

    assert resp.status_code == 422, "无法解码的视频应返回 422，实际 {}".format(resp.status_code)
    detail = resp.json()["detail"]
    assert "rPPG" in detail and "失败" in detail
    assert "Traceback" not in detail, "错误信息不应包含堆栈"


def test_视频鉴伪_缺少文件返回422(client):
    resp = client.post("/api/v1/detect/video")

    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 图片 / 截图鉴伪
# ---------------------------------------------------------------------------


def test_图片鉴伪_正常照片判低风险(client):
    sample = Path("data/samples/images/01_normal_photo.jpg")
    if not sample.is_file():
        pytest.skip("缺少内置图片样本")

    resp = client.post(
        "/api/v1/detect/image",
        files={"file": (sample.name, sample.read_bytes(), "image/jpeg")},
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["risk_score"] < 30
    assert data["ela"]["heatmap"].startswith("data:image/png;base64,")
    assert data["exif"]["camera"], "正常照片应带有相机元数据"


def test_图片鉴伪_假通缉令判高风险并识别公文版式(client):
    sample = Path("data/samples/images/04_fake_warrant.png")
    if not sample.is_file():
        pytest.skip("缺少内置图片样本")

    resp = client.post(
        "/api/v1/detect/image",
        files={"file": (sample.name, sample.read_bytes(), "image/png")},
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["risk_score"] >= 60
    assert not data["exif"]["camera"]
    assert any("公文版式" == label or "ELA" in label for label in data["labels"])
    assert data["ela"]["block_ratio"] >= 5


def test_图片鉴伪_不支持的格式返回415(client):
    resp = client.post(
        "/api/v1/detect/image",
        files={"file": ("note.txt", b"hello", "text/plain")},
    )

    assert resp.status_code == 415
    assert "不支持的图片类型" in resp.json()["detail"]
