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


# ---------------------------------------------------------------------------
# 安全基线（P0-1 / P0-2 / P0-3 / P0-4）
# ---------------------------------------------------------------------------


def test_健康检查_不泄露数据库凭据(client, monkeypatch):
    """/health 的 database 段不得回显数据库用户名、密码或完整连接串。

    分两个层次：A = 当前真实配置（SQLite）；B = 伪造一条带密码的 PostgreSQL
    连接串并让探针失败，验证异常路径也只吐异常类型名。
    """
    # --- 层次 A：当前配置（SQLite）不得回显绝对路径，更不能带凭据段 -------------
    r = client.get("/health")
    assert r.status_code == 200
    db = r.json()["database"]
    assert "@" not in db["url"], "健康检查回显里出现了带凭据的连接串：{}".format(db["url"])
    assert db["url"] == "sqlite (local)"

    # --- 层次 B：带密码的 PG 配置 + 探针失败 ------------------------------------
    from api import database as db_module

    class OperationalError(Exception):
        """模拟驱动层报错：真实 psycopg 的报错原文里就带着完整连接串。"""

    class _BoomEngine:
        """只支持 connect() 的假 engine：一连接就抛带密码的报错，不需要真连 PG。"""

        def connect(self):
            raise OperationalError(
                'connection to server at "db.internal" failed: password authentication '
                "failed for user svc_admin with postgresql://svc_admin:p@ssw0rd@db.internal:5432/poxiang"
            )

    monkeypatch.setattr(
        db_module,
        "DATABASE_URL",
        "postgresql+psycopg://svc_admin:p%40ssw0rd@db.internal:5432/poxiang",
    )
    # 必须同时改 IS_SQLITE，否则 _safe_db_target() 仍走 SQLite 分支，本层次就白测了
    monkeypatch.setattr(db_module, "IS_SQLITE", False)
    monkeypatch.setattr(db_module, "engine", _BoomEngine())

    info = db_module.ping()

    assert info["ok"] is False
    assert info["driver"] == "postgresql"
    # 只允许 host:port/database 三元组，不含用户名
    assert info["url"] == "db.internal:5432/poxiang"
    assert "@" not in info["url"]
    assert "svc_admin" not in info["url"], "数据库用户名不应出现在健康检查里"
    # 异常只落类型名，不带原始报错
    assert info["error"] == "OperationalError"

    dumped = str(info)
    for secret in ("p@ssw0rd", "p%40ssw0rd", "password", "postgresql://", "postgresql+psycopg://"):
        assert secret not in dumped, "健康检查泄露了数据库凭据片段 {!r}：{}".format(secret, dumped)


def test_蜜罐对话_拦截内网base_url防SSRF(client, monkeypatch):
    """用户可控的 base_url 必须过 SSRF 闸门，且校验不能只在传了 api_key 时才生效。"""
    import api.server as server_module

    # 防御性清理：限流计数是模块级全局，pytest 下虽已关闭，仍避免跨用例污染
    server_module._RATE_HITS.clear()

    utterance = "你说是警察？那我怎么核实你的身份"
    for bad in (
        "http://169.254.169.254/latest/meta-data/",  # 云元数据；http 会被 require_https 先拦
        "http://127.0.0.1:8000",
        "https://169.254.169.254/latest/meta-data/",  # 换成 https 才真正走到 IP 属性判定
        "https://127.0.0.1:8000",
    ):
        r = client.post("/api/v1/honeypot/chat", json={"utterance": utterance, "base_url": bad})
        assert r.status_code == 400, "SSRF 地址未被拦截：{} → {}".format(bad, r.text)
        assert "非法的模型接口地址" in r.json()["detail"]

    # 不传 api_key 也必须被拦：证明校验在 if payload.api_key 分支之外
    for bad in ("http://127.0.0.1:8000", "https://127.0.0.1:8000"):
        r = client.post(
            "/api/v1/honeypot/chat",
            json={"utterance": utterance, "base_url": bad},  # 刻意不带 api_key
        )
        assert r.status_code == 400, "未带 api_key 时 SSRF 闸门失效：{}".format(bad)
        assert "非法的模型接口地址" in r.json()["detail"]

    # 反向断言：合法公网 https 地址必须放行。
    # 这里伪造 DNS 解析到公网 IP（93.184.216.34），让断言只考察「公网判定」本身，
    # 不依赖运行环境有没有外网 DNS —— 否则在无网 CI 上会因「域名无法解析」假失败。
    def _fake_getaddrinfo(host, port, *args, **kwargs):
        return [
            (2, 1, 6, "", ("93.184.216.34", port)),
            (10, 1, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", port, 0, 0)),
        ]

    monkeypatch.setattr("socket.getaddrinfo", _fake_getaddrinfo)
    ok = client.post(
        "/api/v1/honeypot/chat",
        json={"utterance": utterance, "base_url": "https://api.example.com/v1"},
    )
    assert ok.status_code != 400, "合法公网地址被误拦：{}".format(ok.text)


def test_管理接口_配置AdminToken后无令牌返回401(client, monkeypatch):
    """POXIANG_ADMIN_TOKEN 非空时，/kb/* 写接口必须带正确的 X-Admin-Token。"""
    monkeypatch.setenv("POXIANG_ADMIN_TOKEN", "secret-123")

    # 无令牌 → 401
    r = client.post("/api/v1/kb/clean")
    assert r.status_code == 401, "未带令牌竟被放行：{}".format(r.text)
    assert "管理员令牌" in r.json()["detail"]

    # 错令牌 → 401
    r = client.post("/api/v1/kb/clean", headers={"X-Admin-Token": "wrong"})
    assert r.status_code == 401
    assert "管理员令牌" in r.json()["detail"]

    # 正确令牌 → 不是 401。
    # 绝不传 force=true（那会 DELETE 整张表），只调无参版本，force 默认 false 是幂等重建。
    r = client.post("/api/v1/kb/clean", headers={"X-Admin-Token": "secret-123"})
    assert r.status_code != 401, "正确令牌被拒：{}".format(r.text)

    # /kb/evolve 同样受保护：body 必须合法（三个字段都 min_length=1），否则先吃 422 会假失败
    body = {
        "scene": "Admin 令牌测试：冒充航司客服办理退改签",
        "scam_script": "自称航空公司客服，称航班取消需办理退款，诱导点击链接填写银行卡与验证码。",
        "counter_strategy": "只通过航司官方 App 或官网核实，不点短信链接、不报验证码。",
    }
    r = client.post("/api/v1/kb/evolve", json=body)
    assert r.status_code == 401, "evolve 未被令牌保护：{}".format(r.text)
    assert "管理员令牌" in r.json()["detail"]

    # 未配置令牌时放行：不破坏本地演示与默认测试模式
    monkeypatch.delenv("POXIANG_ADMIN_TOKEN", raising=False)
    r = client.post("/api/v1/kb/clean")
    assert r.status_code != 401, "未配置令牌时不应要求令牌：{}".format(r.text)


def test_图片鉴伪_拒绝伪造后缀的非图片内容(client):
    """后缀名叫 .jpg 不代表内容是图片：写盘前必须过魔数校验。"""
    r = client.post(
        "/api/v1/detect/image",
        files={"file": ("fake.jpg", b"this is definitely not a JPEG", "image/jpeg")},
    )
    assert r.status_code == 415, "伪造后缀的非图片内容未被拒绝：{}".format(r.text)
    assert "魔数" in r.json()["detail"]

    # 空文件同样不是有效图片
    r2 = client.post("/api/v1/detect/image", files={"file": ("empty.png", b"", "image/png")})
    assert r2.status_code == 415
    assert "魔数" in r2.json()["detail"]


def test_响应头包含基础安全头(client):
    """nosniff / 可嵌入的 CSP / strict-origin-when-cross-origin。

    刻意不断言 ``X-Frame-Options: DENY``：魔搭 Studio 是以 iframe 嵌入本应用的，
    DENY 会让线上空间显示成"被阻止"的图标（2026-12-11 实际踩过，容器活着但页面打不开）。
    防点击劫持改由 CSP frame-ancestors 承担，只放行自己与魔搭域名。
    """
    r = client.get("/health")

    assert r.headers["x-content-type-options"] == "nosniff"
    csp = r.headers.get("content-security-policy", "")
    assert "frame-ancestors" in csp
    assert "modelscope.cn" in csp, "魔搭 Studio 用 iframe 嵌入，CSP 必须放行其域名"
    assert "x-frame-options" not in r.headers, (
        "不要同时下发 X-Frame-Options：它与 CSP frame-ancestors 冲突，"
        "且 DENY/SAMEORIGIN 都会封掉魔搭的 iframe 嵌入"
    )
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_限流_公网peer伪造XFF无效且内网peer正常采信(monkeypatch):
    """限流的三层判据：XFF 只在可信 peer 下生效、上传严配额、非 /api/ 不限流。

    三个前置条件缺任何一个，本用例都会假绿：
    1. ``_rate_limit_rpm()`` 在 pytest 下**恒返回 0**（``"pytest" in sys.modules``），
       整条限流路径被跳过。只 monkeypatch.setenv 无效，必须直接给函数打桩。
    2. ``_RATE_HITS`` 是模块级全局 dict，每段前清空，否则跨用例互相污染。
    3. 必须 ``TestClient(app, client=(ip, port))`` 指定 peer。默认 peer 是字符串
       ``"testclient"``（不是 IP），``_is_trusted_peer()`` 对它抛 ValueError 返回 False，
       **可信代理分支永远走不到** —— 本文件其余用例用的都是默认 client，覆盖不到这里。
    """
    import api.server as server_module
    from api.server import app as fastapi_app

    # --- 断言点 1：公网 peer 下 XFF 必须被忽略（伪造头部绕不过限流）--------------
    monkeypatch.setattr(server_module, "_rate_limit_rpm", lambda: 2)
    with TestClient(fastapi_app, client=("1.2.3.4", 1234)) as public_client:
        server_module._RATE_HITS.clear()
        public_codes = [
            public_client.get(
                "/api/v1/kb/search?q=x", headers={"X-Forwarded-For": "9.9.9.{}".format(i)}
            ).status_code
            for i in range(5)
        ]

    assert not any(code == 429 for code in public_codes[:2]), (
        "公网 peer 下配额算错，前 2 次就被限流：{}".format(public_codes)
    )
    assert all(code == 429 for code in public_codes[2:]), (
        "公网 peer 伪造轮换 X-Forwarded-For 绕过了限流（rpm=2，第 3 次起应恒定 429）：{}".format(
            public_codes
        )
    )

    # --- 断言点 2：内网 peer（Ingress/NAT）下 XFF 必须被采信，每用户独立配额 -------
    with TestClient(fastapi_app, client=("10.0.0.5", 1234)) as nat_client:
        server_module._RATE_HITS.clear()
        nat_codes = [
            nat_client.get(
                "/api/v1/kb/search?q=x", headers={"X-Forwarded-For": "9.9.9.{}".format(i)}
            ).status_code
            for i in range(5)
        ]

    assert all(code != 429 for code in nat_codes), (
        "内网 peer 下轮换 XFF 仍被限流 —— 回退成「NAT 后全站共桶」了：{}".format(nat_codes)
    )

    # --- 断言点 3：上传类走严配额 15/min（逐 path 各自验上限）--------------------
    # 刻意**不锁跨 path 关系**：两个路由（同 handler 的别名）是否共享计数桶属于产品策略
    # （「每客户端 15 次/分」还是「每端点 15 次/分」），不是测试该替产品决定的事。
    # 独立桶与归一化共桶两种实现都应通过；唯一要守的回归面是「别名漏配 → 退化成宽配额 60/min」。
    monkeypatch.setattr(server_module, "_rate_limit_rpm", lambda: 60)
    with TestClient(fastapi_app, client=("1.2.3.4", 1234)) as upload_client:
        for heavy_path in ("/api/v1/liveness/analyze", "/api/v1/detect/video"):
            server_module._RATE_HITS.clear()
            # 不带文件：前 15 次是 415/422，但中间件在路由前计数，所以照样吃配额。
            # 只判「是不是 429」，不断言具体 415/422 —— 否则用例和魔数/校验实现耦合。
            codes = [upload_client.post(heavy_path).status_code for _ in range(16)]

            assert not any(code == 429 for code in codes[:15]), (
                "{} 严配额 15/min 提前触发：{}".format(heavy_path, codes)
            )
            assert codes[15] == 429, (
                "{} 第 16 次应被严配额拦下（15/min）：{}".format(heavy_path, codes)
            )

        # --- 断言点 5：429 拒绝响应同样要带安全头 ---------------------------------
        # 上一轮循环刚把 /detect/video 的桶用满，这里再打一次必定 429
        rejected = upload_client.post("/api/v1/detect/video")
        assert rejected.status_code == 429
        assert rejected.headers.get("x-content-type-options") == "nosniff", (
            "429 拒绝响应漏了 X-Content-Type-Options：{}".format(dict(rejected.headers))
        )
        assert "modelscope.cn" in rejected.headers.get("content-security-policy", ""), (
            "429 拒绝响应漏了放行魔搭嵌入的 CSP：{}".format(dict(rejected.headers))
        )
        assert rejected.headers.get("retry-after") == "60", (
            "429 拒绝响应漏了 Retry-After: 60：{}".format(dict(rejected.headers))
        )

    # --- 断言点 4：非 /api/ 前缀不限流，K8s 探针不能被 429 打死 -----------------
    monkeypatch.setattr(server_module, "_rate_limit_rpm", lambda: 1)
    with TestClient(fastapi_app, client=("1.2.3.4", 1234)) as probe_client:
        server_module._RATE_HITS.clear()
        health_codes = [probe_client.get("/health").status_code for _ in range(5)]

    assert health_codes == [200] * 5, (
        "/health 不该建限流键（只对 /api/ 前缀限流），探针会被 429 打死：{}".format(health_codes)
    )

    # 收尾清空，避免残留计数影响后续用例（monkeypatch 会自动还原 _rate_limit_rpm）
    server_module._RATE_HITS.clear()
