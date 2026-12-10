#!/usr/bin/env python
"""一键离线验收：离线必过项全跑一遍，输出 PASS/FAIL 表并落盘 data/last_verify_report.json。

用法：
    python scripts/verify.py

设计约束（面试演示 / 离线环境必须能跑）：
1. **仅标准库**：只用 subprocess / json / re / sqlite3，不 import requests、pytest 等第三方
2. **不依赖网络**：不装包、不请求外网
3. 顺序跑五项，任一项 FAIL **也继续跑完其余项**，最后才决定退出码（0 全过 / 1 有失败）
4. 每项有超时上限，超时记 FAIL 并继续
5. 子进程解释器优先用项目 .venv（依赖装在 .venv 里），报告开头会打印实际用的解释器

五项被测项与判据：
    ① scripts/validate_kb.py        退出码 0 + 末行「校验通过：N 条，M 类，无重复。」
    ② python -m pytest tests -q     退出码 0 + 输出含「N passed」且无 failed / error
    ③ scripts/clean_and_seed_db.py  退出码恒 0，只能看 JSON：inserted == 0 且 total_in_db 与运行前基线一致
                                    （--force 会 DELETE 全表，本脚本绝不传）
    ④ npm run build（cwd=frontend） 退出码 0 + 输出含「✓ built in Xs」
    ⑤ frontend/src/views/EvidenceView.vue 静态文本检查：不得出现前端自造编号 `EVID-`
                                    （编号必须来自后端 judicial_evidences.id → PX-日期-id）

注意：第 ② 步跑全量 pytest 会经 TestClient 触发 lifespan → clean_and_seed，**会写 data/poxiang.db**，
这是项目既有行为（不是本脚本引入的）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
DB_PATH = DATA_DIR / "poxiang.db"
REPORT_JSON = DATA_DIR / "last_verify_report.json"
NPM_CACHE_DIR = DATA_DIR / ".npm-cache"  # 别写默认的 ~/AppData/Local/npm-cache（C 盘）

# 每项超时上限（秒）：pytest 含 test_rag_perf 性能基准，给足余量
TIMEOUT_KB = 60
TIMEOUT_PYTEST = 300
TIMEOUT_SEED = 60
TIMEOUT_NPM = 180

EXCERPT_MAX_LINES = 20
EXCERPT_MAX_BYTES = 4096
_ANSI = re.compile(r"\x1b\[[0-9;]*m")  # vite 构建输出带颜色码，落盘前去掉

# ⑤ 前端编号约定：证据编号只能由后端 judicial_evidences.id 生成（PX-YYYYMMDD-NNNNNN），
# 前端自造的 EVID-xxx 说明有人又开了一套编号，与后端口径打架。
FRONTEND_EVIDENCE_VIEW = FRONTEND_DIR / "src" / "views" / "EvidenceView.vue"
_EVID_LITERAL = re.compile(r"evid-", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _pick_python() -> Tuple[Path, str]:
    """优先项目 .venv 的解释器（依赖装在那里），没有则回退当前解释器。"""
    candidates = [
        PROJECT_ROOT / ".venv" / "Scripts" / "python.exe",  # Windows
        PROJECT_ROOT / ".venv" / "bin" / "python",  # POSIX
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate, "项目 .venv"
    return Path(sys.executable), "当前解释器"


def _py_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"  # 子进程中文输出别触发 gbk 编码错误
    env["PYTHONUTF8"] = "1"
    return env


def _run(
    cmd: List[str], cwd: Path, timeout: int, env: Optional[Dict[str, str]] = None
) -> Tuple[Optional[int], str, float, bool]:
    """跑子进程，返回 (退出码, 合并输出, 耗时, 是否超时)。启动失败时退出码为 None。"""
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode, output, time.time() - started, False
    except subprocess.TimeoutExpired as exc:
        chunks = []
        for part in (exc.stdout, exc.stderr):
            if isinstance(part, bytes):
                chunks.append(part.decode("utf-8", "replace"))
            elif part:
                chunks.append(part)
        return None, "".join(chunks) + "\n[超时] 超过 {}s".format(timeout), time.time() - started, True
    except OSError as exc:
        return None, "启动失败：{}".format(exc), time.time() - started, False


def _excerpt(text: str) -> str:
    """截取日志尾部：≤ 20 行且 ≤ 4KB（顺带去掉 ANSI 颜色码）。"""
    lines = [_ANSI.sub("", line).rstrip() for line in (text or "").splitlines()]
    lines = [line for line in lines if line.strip()]
    snippet = "\n".join(lines[-EXCERPT_MAX_LINES:])
    raw = snippet.encode("utf-8")
    if len(raw) > EXCERPT_MAX_BYTES:
        snippet = raw[-EXCERPT_MAX_BYTES:].decode("utf-8", "ignore")
    return snippet


def _display_width(text: str) -> int:
    """终端显示宽度：中日韩全角字符占 2 列（对齐汇总表用）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _display_width(text))


def _clip(text: str, width: int) -> str:
    if _display_width(text) <= width:
        return text
    out = ""
    for ch in text:
        if _display_width(out + ch) > width - 1:
            break
        out += ch
    return out + "…"


def _local_db_path() -> Optional[Path]:
    """入库脚本实际写哪个 SQLite —— 尊重 DATABASE_URL（api/database.py 同款优先级）。

    返回 None 表示基线不可读（DATABASE_URL 指向 PostgreSQL 等），交由预热分支处理。
    """
    raw = os.getenv("DATABASE_URL", "").strip()
    if not raw:
        return DB_PATH
    if not raw.startswith("sqlite:"):
        return None
    tail = raw[len("sqlite:") :]
    tail = tail[3:] if tail.startswith("///") else tail.lstrip("/")
    path = Path(tail)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _db_total(path: Optional[Path]) -> Optional[int]:
    """只读打开 SQLite 取条目总数；库/表不存在返回 None（不创建文件）。"""
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect("file:{}?mode=ro".format(path.as_posix()), uri=True, timeout=5)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute("SELECT COUNT(*) FROM antifraud_kb").fetchone()
        return int(row[0]) if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _seed_json(text: str) -> Dict[str, Any]:
    """从 clean_and_seed_db.py 的输出里取 JSON 对象（它用 indent=2 打印）。"""
    idx = (text or "").find("{")
    if idx < 0:
        return {}
    try:
        payload, _ = json.JSONDecoder().raw_decode(text[idx:])
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _fmt_seconds(seconds: float) -> str:
    return "{:.1f}s".format(seconds)


def _check(
    name: str,
    cmd_text: str,
    exit_code: Optional[int],
    ok: bool,
    duration: float,
    summary: str,
    log: str,
) -> Dict[str, Any]:
    return {
        "name": name,
        "cmd": cmd_text,
        "exit": exit_code,
        "ok": bool(ok),
        "duration_s": round(duration, 1),
        "summary": summary,
        "log_excerpt": _excerpt(log),
    }


# ---------------------------------------------------------------------------
# 四项检查
# ---------------------------------------------------------------------------


def check_kb(python: Path) -> Dict[str, Any]:
    """① 知识库结构 / 规模 / 去重校验。"""
    cmd_text = "python scripts/validate_kb.py"
    code, output, duration, timed_out = _run(
        [str(python), "scripts/validate_kb.py"], PROJECT_ROOT, TIMEOUT_KB, _py_env()
    )
    passed = re.search(r"校验通过：(\d+) 条，(\d+) 类", output)
    failed = re.search(r"校验失败：(\d+) 个问题", output)
    if passed:
        summary = "{} 条 / {} 类 / 无重复".format(passed.group(1), passed.group(2))
    elif failed:
        summary = "{} 个问题".format(failed.group(1))
    elif timed_out:
        summary = "超时 {}s".format(TIMEOUT_KB)
    else:
        summary = "无校验结论输出"
    ok = code == 0 and bool(passed) and not timed_out
    return _check("知识库校验", cmd_text, code, ok, duration, summary, output)


def check_pytest(python: Path) -> Dict[str, Any]:
    """② 回归测试（全量，约 1 分钟；会写 data/poxiang.db，见模块 docstring）。"""
    cmd_text = "python -m pytest tests -q"
    code, output, duration, timed_out = _run(
        [str(python), "-m", "pytest", "tests", "-q"], PROJECT_ROOT, TIMEOUT_PYTEST, _py_env()
    )
    passed = re.search(r"(\d+) passed", output)
    failed = re.search(r"(\d+) failed", output)
    errors = re.search(r"(\d+) error", output)
    parts = []
    if passed:
        parts.append("{} passed".format(passed.group(1)))
    if failed:
        parts.append("{} failed".format(failed.group(1)))
    if errors:
        parts.append("{} error".format(errors.group(1)))
    if timed_out:
        summary = "超时 {}s".format(TIMEOUT_PYTEST)
    elif parts:
        summary = ", ".join(parts)
    elif code == 5:
        summary = "未收集到测试（exit 5）"
    else:
        summary = "无测试结论输出"
    ok = code == 0 and bool(passed) and not failed and not errors and not timed_out
    return _check("回归测试", cmd_text, code, ok, duration, summary, output)


def check_seed_idempotent(python: Path) -> Dict[str, Any]:
    """③ 入库幂等：inserted == 0 且 total_in_db 与运行前基线一致。

    退出码恒 0（main() 永远 return 0），只能解析 JSON 判断。
    绝不可传 --force：那会 DELETE 全表。
    """
    cmd_text = "python scripts/clean_and_seed_db.py"
    seed_cmd = [str(python), "scripts/clean_and_seed_db.py"]
    env = _py_env()
    logs: List[str] = []
    db_path = _local_db_path()

    baseline = _db_total(db_path)
    if os.getenv("DATABASE_URL", "").strip():
        logs.append("[基线] DATABASE_URL 生效（{}）".format(db_path or "非 SQLite，基线不可直读"))
    if baseline is None or baseline == 0:
        # 空库首跑：先预热入库一次（合法写入），把它不计入幂等判定
        logs.append("[预热] 基线为空（库/表不存在或 0 条），先跑一次建立基线，本次不计入判定")
        code0, out0, _, timed0 = _run(seed_cmd, PROJECT_ROOT, TIMEOUT_SEED, env)
        logs.append(out0)
        if timed0:
            logs.append("[预热] 超时 {}s".format(TIMEOUT_SEED))
        primed = _seed_json(out0).get("total_in_db")
        baseline = primed if isinstance(primed, int) else _db_total(db_path)
        if code0 not in (0, None):
            logs.append("[预热] 退出码 {}".format(code0))

    code, output, duration, timed_out = _run(seed_cmd, PROJECT_ROOT, TIMEOUT_SEED, env)
    logs.append(output)
    stats = _seed_json(output)
    inserted = stats.get("inserted")
    total = stats.get("total_in_db")
    if total is None and isinstance(inserted, int):
        total = _db_total(db_path)

    if timed_out:
        summary = "超时 {}s".format(TIMEOUT_SEED)
        ok = False
    elif not isinstance(inserted, int) or not isinstance(total, int):
        summary = "无法解析入库统计"
        ok = False
    else:
        summary = "inserted={}, total_in_db={}".format(inserted, total)
        ok = code == 0 and inserted == 0 and total == baseline
        if inserted != 0:
            summary += "（非幂等：本次新增 {} 条）".format(inserted)
        elif baseline is not None and total != baseline:
            summary += "（条目总数变化：{} → {}）".format(baseline, total)
    if baseline is not None:
        logs.append("[基线] 运行前 total_in_db={}".format(baseline))
    return _check("数据幂等", cmd_text, code, ok, duration, summary, "\n".join(logs))


def _npm_executable() -> Optional[str]:
    """Windows 上 npm 是 .cmd 脚本，优先拿可执行包装。"""
    names = ("npm.cmd", "npm.exe", "npm") if os.name == "nt" else ("npm",)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def check_frontend_build() -> Dict[str, Any]:
    """④ 前端生产构建；npm 缓存指向 data/.npm-cache，绝不写系统盘缓存目录。"""
    cmd_text = "npm run build (cwd=frontend)"
    npm = _npm_executable()
    if not npm:
        return _check(
            "前端构建", cmd_text, None, False, 0.0, "未找到 npm（PATH 里没有）", "PATH 中没有 npm/npm.cmd"
        )
    if not FRONTEND_DIR.is_dir():
        return _check(
            "前端构建", cmd_text, None, False, 0.0, "frontend/ 目录不存在", str(FRONTEND_DIR)
        )

    try:
        NPM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # 建不出来就用默认缓存，不阻断构建

    env = os.environ.copy()
    env["npm_config_cache"] = str(NPM_CACHE_DIR)
    env["NPM_CONFIG_CACHE"] = str(NPM_CACHE_DIR)
    env["npm_config_update_notifier"] = "false"

    code, output, duration, timed_out = _run([npm, "run", "build"], FRONTEND_DIR, TIMEOUT_NPM, env)
    built = re.search(r"built in\s+([\d.]+)\s*s", output)
    if built:
        summary = "✓ built in {}s".format(built.group(1))
    elif timed_out:
        summary = "超时 {}s".format(TIMEOUT_NPM)
    elif code == 0:
        summary = "构建完成（未匹配到 built in 行）"
    else:
        summary = "构建失败（exit {}）".format(code)
    ok = code == 0 and not timed_out and (bool(built) or "built in" in output)
    return _check("前端构建", cmd_text, code, ok, duration, summary, output)


def check_frontend_evidence_naming() -> Dict[str, Any]:
    """⑤ 前端编号约定：EvidenceView.vue 不得再出现前端自造的证据编号 `EVID-...`。

    只做纯静态文本检查（读文件 + 正则），不跑 Node、不依赖网络。
    目标文件不存在也记 FAIL —— 静默跳过等于把回归放过去了。
    """
    cmd_text = "grep -in evid- frontend/src/views/EvidenceView.vue"
    target = FRONTEND_EVIDENCE_VIEW
    if not target.is_file():
        return _check(
            "前端编号约定",
            cmd_text,
            None,
            False,
            0.0,
            "目标文件不存在",
            "{} 不存在（检查目标是硬约定，缺文件不能当通过）".format(target.as_posix()),
        )

    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return _check("前端编号约定", cmd_text, None, False, 0.0, "读取失败", "读取失败：{}".format(exc))

    hits = [
        (lineno, line.strip())
        for lineno, line in enumerate(text.splitlines(), 1)
        if _EVID_LITERAL.search(line)
    ]
    if hits:
        summary = "{} 处前端自造编号".format(len(hits))
        # 末行必须带行号：_print_row 在 FAIL 时只补打日志最后一行
        log = "\n".join("{}:{} {}".format(target.name, lineno, line) for lineno, line in hits[:10])
        log += "\n命中行号：{}（证据编号请改用后端返回的 PX-日期-id）".format(
            "、".join(str(lineno) for lineno, _ in hits)
        )
        return _check("前端编号约定", cmd_text, 1, False, 0.0, summary, log)

    return _check(
        "前端编号约定",
        cmd_text,
        0,
        True,
        0.0,
        "无 EVID- 字面量",
        "{} 未出现 EVID- 字面量，编号统一走后端 PX-日期-id".format(target.name),
    )


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def _print_row(result: Dict[str, Any]) -> None:
    status = "PASS" if result["ok"] else "FAIL"
    print(
        "  {}  {}  {}  {}".format(
            status,
            _pad(result["name"], 18),
            _pad(_clip(result["summary"], 40), 42),
            _fmt_seconds(result["duration_s"] or 0.0),
        )
    )
    if not result["ok"]:
        # FAIL 时补一行线索（日志末行），省得再去翻报告
        lines = [line for line in (result["log_excerpt"] or "").splitlines() if line.strip()]
        if lines:
            print("         └─ {}".format(_clip(lines[-1], 110)))


def _write_report(report: Dict[str, Any]) -> None:
    """落盘惯例同 scripts/web_harvest_kb.py:_save_state —— 写失败不阻断主流程。"""
    try:
        REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
        REPORT_JSON.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception as exc:  # noqa: BLE001 - 报告写不了不能影响验收结论
        print("警告：报告落盘失败（不影响退出码）：{}".format(exc))


def main() -> int:
    try:  # 控制台编码兜底：Windows 默认 cp936 时中文不炸
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    python, python_origin = _pick_python()
    started = time.time()

    print("破相 PoXiang · 一键离线验收（5 项离线必过项）")
    print("解释器：{}（{}）".format(python.as_posix(), python_origin))
    print("项目根：{}".format(PROJECT_ROOT.as_posix()))
    print("提示：回归测试会经 TestClient 触发 lifespan → clean_and_seed，会写 data/poxiang.db")
    print("")
    print("[离线必过项]")

    results: List[Dict[str, Any]] = []
    steps = (
        lambda: check_kb(python),
        lambda: check_pytest(python),
        lambda: check_seed_idempotent(python),
        check_frontend_build,
        check_frontend_evidence_naming,
    )
    for step in steps:
        try:
            result = step()
        except Exception as exc:  # noqa: BLE001 - 单项崩了也必须跑完其余项
            result = _check("未命名项", "-", None, False, 0.0, "执行异常：{}".format(exc), repr(exc))
        results.append(result)
        _print_row(result)

    duration = time.time() - started
    passed = sum(1 for item in results if item["ok"])
    total = len(results)
    ok = passed == total

    print("-" * 60)
    footer = "  {}/{} PASS".format(passed, total)
    if not ok:
        failed_names = "、".join(item["name"] for item in results if not item["ok"])
        footer += "   FAIL: {}".format(failed_names)
    footer += "   总耗时 {}   报告: data/last_verify_report.json".format(_fmt_seconds(duration))
    print(footer)

    _write_report(
        {
            "last_run": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "ok": ok,
            "duration_s": round(duration, 1),
            "python": python.as_posix(),
            "checks": results,
        }
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
