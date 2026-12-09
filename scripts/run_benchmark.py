"""破相 PoXiang · 本地基准评测（可复现）。

三部分：
1. 冷启动内存：子进程导入核心模块并加载知识库，读 RSS（MB），同时给解释器基线。
2. 涉诈账号提取：60 条自建标注对话（40 正 / 20 负），实算 Precision / Recall。
3. 视频鉴伪基线：真实样本 + 3 类合成攻击（静态帧 / 高噪声 / 遮挡），
   实测耗时、真人误报率与异常拦截率。

运行：
    python scripts/run_benchmark.py
    python scripts/run_benchmark.py --json .agent-runs/benchmark.json
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 临时文件统一落项目内 data/tmp/，绝不写系统盘
_TMP_DIR = PROJECT_ROOT / "data" / "tmp"
_TMP_DIR.mkdir(parents=True, exist_ok=True)

REAL_SAMPLES = [
    PROJECT_ROOT / "assets" / "demo" / "face_sample_12s.mp4",
    PROJECT_ROOT / "test_samples" / "face_sample_36s.mp4",
]


# ---------------------------------------------------------------------------
# 1) 冷启动内存
# ---------------------------------------------------------------------------

_BASELINE_CODE = """
import json, psutil
rss = psutil.Process().memory_info().rss / 1048576
print(json.dumps({"rss_mb": round(rss, 1)}))
"""

_CORE_CODE = """
import json, time, psutil
t0 = time.perf_counter()
import api.server  # noqa
from modules.agent import rag_store
_t1 = time.perf_counter()
stats = rag_store.get_store().stats()
kb_load_s = round(time.perf_counter() - _t1, 2)
rss = psutil.Process().memory_info().rss / 1048576
print(json.dumps({
    "rss_mb": round(rss, 1),
    "load_s": round(time.perf_counter() - t0, 2),
    "documents": int(stats.get("documents", 0)),
    "backend": stats.get("backend", ""),
    "kb_load_s": kb_load_s,
}))
"""


def _run_py(code: str) -> Dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-400:])
    return json.loads(proc.stdout.strip().splitlines()[-1])


def bench_cold_start() -> Dict[str, Any]:
    baseline = _run_py(_BASELINE_CODE)
    core = _run_py(_CORE_CODE)
    return {
        "baseline_rss_mb": baseline["rss_mb"],
        "core_rss_mb": core["rss_mb"],
        "kb_load_s": core.get("kb_load_s"),
        "delta_mb": round(core["rss_mb"] - baseline["rss_mb"], 1),
        "load_s": core["load_s"],
        "documents": core["documents"],
        "backend": core["backend"],
    }


# ---------------------------------------------------------------------------
# 2) 涉诈账号提取评测
# ---------------------------------------------------------------------------

CARDS = [
    "6222 0202 0011 8899 356", "6217 0038 8000 1234 567", "6228 4801 2345 6789 012",
    "6226 0912 3456 7890", "6214 8301 2345 6789", "6222 0210 0112 3456 789",
    "6217 0011 2233 4455 667", "6225 8801 2345 6789 001", "6230 5201 9876 5432 110",
    "6212 2602 0001 2345 678", "6228 0201 1122 3344 556", "6210 8801 4455 6677 889",
    "6229 0912 3344 5566 778", "6217 9900 1122 3344 556", "6222 0234 5566 7788 990",
    "6215 8401 2233 4455 667", "6222 0311 4455 6677 889", "6217 0023 8899 0011 223",
    "6226 0901 5566 7788 990", "6214 8401 3344 5566 778",
]
LINKS = [
    "http://t.cn/A6xk9abc", "https://pay-safe.com/order/8891", "www.antifraud-check.cn",
    "http://t.cn/A6x2mKd", "https://refund-now.top/claim", "www.safe-verify.xyz",
    "http://t.cn/A6xQ5pL", "https://bank-update.cc/login", "www.quick-refund.vip",
    "http://t.cn/A6xZ7nR", "https://claim-prize.shop/get", "www.account-check.io",
    "http://t.cn/A6xW3fH", "https://secure-pay.site/pay", "www.loan-approve.me",
]
PHONES = [
    "13800138000", "13911223344", "15012345678", "18600001111", "13122334455",
    "17788990011", "15866778899", "13355667788", "18922334455", "17600112233",
]

POS_TEMPLATES = [
    "警察同志，我记下来了，卡号是 {card}，户名陈某某。",
    "他说让我把钱转到 {card}，还发了个链接 {link}。",
    "您稍等，我儿子帮我操作，他电话是 {phone}。",
    "客服让我点 {link} 填资料，还说卡号 {card} 要核对。",
    "对方报了个卡号 {card}，又让我加微信 {phone}。",
    "退款要我先登录 {link}，还问我卡号 {card}。",
    "他说安全账户是 {card}，让我转完打 {phone} 确认。",
    "链接是 {link}，里面要填卡号 {card} 和验证码。",
]

NEG_TEMPLATES = [
    "我今天接到一个电话，对方说我的快递丢了，我觉得有点奇怪。",
    "那个人说话很急，让我不要挂电话，我有点慌。",
    "他自称是客服，但一直不肯说工号，我就把电话挂了。",
    "我想问问这种情况是不是诈骗，我没有转钱。",
    "对方说我账户有问题，让我配合调查，我没答应。",
    "我妈接到类似电话，我让她先别理会，等我回家再说。",
    "他说要给我退款，但我觉得流程不太对，先来问问。",
    "我不记得对方说了什么卡号，只记得他催得很急。",
    "电话里很吵，我没听清，也没有提供任何信息。",
    "对方让我下载一个软件，我没敢装，直接挂断了。",
]


HARD_POS = [
    ("6222-0202-0011-8899-356", "他说卡号是 6222-0202-0011-8899-356，让我抄下来。", {"cards": ["6222020200118899356"], "links": [], "phones": []}),
    ("＋86 13800138000", "对方留了个电话：＋86 13800138000，让我转完打过去。", {"cards": [], "links": [], "phones": ["13800138000"]}),
    ("https://pay-safe.com/order/8891。", "链接是 https://pay-safe.com/order/8891。他说点开就能退款。", {"cards": [], "links": ["https://pay-safe.com/order/8891"], "phones": []}),
    ("WWW.SAFE-VERIFY.XYZ", "他让我上 WWW.SAFE-VERIFY.XYZ 填资料。", {"cards": [], "links": ["WWW.SAFE-VERIFY.XYZ"], "phones": []}),
    ("1111 1111 1111 1112", "他念的卡号是 1111 1111 1111 1112，我怀疑是假的。", {"cards": ["1111111111111112"], "links": [], "phones": []}),
    ("013800138000", "他给了一串数字 013800138000，说是内部编号。", {"cards": [], "links": [], "phones": ["13800138000"]}),
]


def build_eval_set() -> List[Dict[str, Any]]:
    rng = random.Random(20261205)
    samples: List[Dict[str, Any]] = []

    for i in range(40):
        kind = i % 3
        card = CARDS[i % len(CARDS)]
        link = LINKS[i % len(LINKS)]
        phone = PHONES[i % len(PHONES)]
        if kind == 0:
            text = POS_TEMPLATES[0].format(card=card)
            gt = {"cards": [card.replace(" ", "")], "links": [], "phones": []}
        elif kind == 1:
            text = POS_TEMPLATES[1].format(card=card, link=link)
            gt = {"cards": [card.replace(" ", "")], "links": [link], "phones": []}
        else:
            tpl = POS_TEMPLATES[2 + (i % 6)]
            text = tpl.format(card=card, link=link, phone=phone)
            gt = {"cards": [], "links": [], "phones": []}
            if "{card}" in tpl:
                gt["cards"] = [card.replace(" ", "")]
            if "{link}" in tpl:
                gt["links"] = [link]
            if "{phone}" in tpl:
                gt["phones"] = [phone]
        samples.append({"id": "pos-{:02d}".format(i + 1), "text": text, "gt": gt})

    for i in range(20):
        text = NEG_TEMPLATES[i % len(NEG_TEMPLATES)]
        if i >= len(NEG_TEMPLATES):
            text = text + "（第 {} 次咨询）".format(i)
        samples.append({"id": "neg-{:02d}".format(i + 1), "text": text, "gt": {"cards": [], "links": [], "phones": []}})

    for i, (label, text, gt) in enumerate(HARD_POS):
        samples.append({"id": "hard-{:02d}".format(i + 1), "text": text, "gt": gt})

    rng.shuffle(samples)
    return samples


def bench_extraction() -> Dict[str, Any]:
    from modules.agent.honeypot_graph import extract_entities

    samples = build_eval_set()
    tp = fp = fn = 0
    per_type = {k: {"tp": 0, "fp": 0, "fn": 0} for k in ("cards", "links", "phones")}
    failures = []

    for sample in samples:
        pred = extract_entities(sample["text"])
        for key in per_type:
            gt_set = set(sample["gt"][key])
            pred_set = set(pred[key])
            hit = gt_set & pred_set
            per_type[key]["tp"] += len(hit)
            per_type[key]["fp"] += len(pred_set - gt_set)
            per_type[key]["fn"] += len(gt_set - pred_set)
            tp += len(hit)
            fp += len(pred_set - gt_set)
            fn += len(gt_set - pred_set)
        if any(set(sample["gt"][k]) - set(pred[k]) for k in per_type):
            failures.append(sample["id"])

    precision = round(tp / (tp + fp), 3) if tp + fp else 0.0
    recall = round(tp / (tp + fn), 3) if tp + fn else 0.0
    f1 = round(2 * precision * recall / (precision + recall), 3) if precision + recall else 0.0
    return {
        "samples": len(samples),
        "positive": sum(1 for s in samples if any(s["gt"].values())),
        "negative": sum(1 for s in samples if not any(s["gt"].values())),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "per_type": per_type,
        "missed_samples": len(failures),
        "missed_ids": failures[:8],
    }


def bench_rppg_repeat(runs: int = 3) -> Dict[str, Any]:
    """同一视频重复解算，衡量 rPPG 输出的稳定性（无标注集时不宣称 MAE）。"""
    from modules.vision import rppg

    sample = REAL_SAMPLES[0]
    if not sample.is_file():
        return {"skipped": True}
    bpms = []
    for _ in range(runs):
        result = rppg.analyze_video(sample, sample_fps=15, max_seconds=15.0)
        bpms.append(round(float(result.bpm), 2))
    return {
        "runs": runs,
        "bpms": bpms,
        "spread_bpm": round(max(bpms) - min(bpms), 2),
        "note": "无公开标注集，未宣称 MAE；本项为同视频重复测量一致性",
    }


# ---------------------------------------------------------------------------
# 3) 视频鉴伪基线
# ---------------------------------------------------------------------------


def _make_attacks(src: Path, out_dir: Path) -> List[Tuple[str, Path]]:
    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(src))
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        return []

    frames = frames[: int(min(len(frames), 15 * 8))]  # 最多 8 秒，控制耗时
    h, w = frames[0].shape[:2]
    fps = 15.0
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")

    def write(name: str, seq) -> Path:
        path = out_dir / name
        writer = cv2.VideoWriter(str(path), fourcc, fps, (w, h))
        for frame in seq:
            writer.write(frame)
        writer.release()
        return path

    attacks = []
    attacks.append(("static", write("attack_static.mp4", [frames[0]] * len(frames))))

    rng = np.random.default_rng(2026)
    noisy = [np.clip(frame.astype(np.float32) + rng.normal(0, 45, frame.shape), 0, 255).astype(np.uint8) for frame in frames]
    attacks.append(("noise", write("attack_noise.mp4", noisy)))

    occluded = []
    for frame in frames:
        copy = frame.copy()
        cv2.rectangle(copy, (int(w * 0.25), int(h * 0.18)), (int(w * 0.75), int(h * 0.72)), (0, 0, 0), -1)
        occluded.append(copy)
    attacks.append(("occlusion", write("attack_occlusion.mp4", occluded)))
    return attacks


def _analyze(path: Path) -> Dict[str, Any]:
    from modules.vision import mediapipe_check, rppg

    started = time.perf_counter()
    error = ""
    rppg_result = None
    physical = None
    try:
        rppg_result = rppg.analyze_video(path, sample_fps=15, max_seconds=15.0)
    except Exception as exc:
        error = "{}: {}".format(type(exc).__name__, exc)

    if rppg_result is not None:
        try:
            physical = mediapipe_check.analyze_video(path, sample_fps=12, max_seconds=15.0)
        except Exception:
            physical = None

    risk = None
    if rppg_result is not None:
        gap = 100.0 * (1.0 - float(rppg_result.quality))
        physical_risk = float(physical.risk_score) if physical is not None else 50.0
        risk = round(max(0.0, min(100.0, 0.7 * physical_risk + 0.3 * gap)), 1)

    return {
        "ms": int((time.perf_counter() - started) * 1000),
        "ok": rppg_result is not None,
        "error": error,
        "risk": risk,
        "bpm": round(float(rppg_result.bpm), 1) if rppg_result is not None else None,
        "snr_db": round(float(rppg_result.snr_db), 2) if rppg_result is not None else None,
        "quality": round(float(rppg_result.quality), 3) if rppg_result is not None else None,
    }


def bench_video() -> Dict[str, Any]:
    real = []
    for sample in REAL_SAMPLES:
        if sample.is_file():
            real.append({"name": sample.name, **_analyze(sample)})

    false_pos = sum(1 for r in real if r["ok"] and (r["risk"] or 0) >= 60)
    real_fp_rate = round(false_pos / len(real), 3) if real else None

    attacks = []
    with tempfile.TemporaryDirectory(dir=str(_TMP_DIR)) as tmp:
        out_dir = Path(tmp)
        src = REAL_SAMPLES[0]
        for name, path in _make_attacks(src, out_dir):
            result = _analyze(path)
            intercepted = (not result["ok"]) or (result["risk"] is not None and result["risk"] >= 30)
            attacks.append({"name": name, "intercepted": intercepted, **result})

        results = [r for r in attacks]
        intercept_rate = round(sum(1 for r in results if r["intercepted"]) / len(results), 3) if results else None

    times = [r["ms"] for r in real] + [r["ms"] for r in attacks]
    return {
        "real": real,
        "attacks": attacks,
        "real_fp_rate": real_fp_rate,
        "intercept_rate": intercept_rate,
        "avg_ms": int(sum(times) / len(times)) if times else 0,
        "max_ms": max(times) if times else 0,
        "sample_count": len(real) + len(attacks),
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="", help="把完整结果写入指定文件")
    parser.add_argument("--skip-video", action="store_true", help="只跑冷启动与情报提取")
    args = parser.parse_args()

    print("== 1/3 冷启动内存 ==")
    cold = bench_cold_start()
    print(json.dumps(cold, ensure_ascii=False))

    print("== 2/3 涉诈账号提取 ==")
    extraction = bench_extraction()
    print(json.dumps({k: v for k, v in extraction.items() if k != "missed_ids"}, ensure_ascii=False))

    print("== 附加：rPPG 重复测量 ==")
    repeat = bench_rppg_repeat()
    print(json.dumps(repeat, ensure_ascii=False))

    if args.skip_video:
        video = {"skipped": True}
        print("== 3/3 视频鉴伪基线（已跳过）==")
    else:
        print("== 3/3 视频鉴伪基线 ==")
        video = bench_video()
    if not args.skip_video:
        print(json.dumps({k: v for k, v in video.items() if k not in ("real", "attacks")}, ensure_ascii=False))
        for item in video["real"] + video["attacks"]:
            print("  {} ok={} risk={} ms={} err={}".format(item["name"], item["ok"], item["risk"], item["ms"], item["error"][:40]))

    result = {"cold_start": cold, "extraction": extraction, "rppg_repeat": repeat, "video": video}
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已写入", args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
