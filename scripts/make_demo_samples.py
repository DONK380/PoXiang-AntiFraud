"""生成内置演示样本库（2 个正常对照 + 6 个异常对照）。

用法：
    python scripts/make_demo_samples.py

素材来自 ``assets/demo/face_sample_12s.mp4``（12 秒 / 12 FPS / 768×432），
输出统一缩到 480×270 以控制体积（单个 1~3MB），并写入 ``data/samples/manifest.json``。

异常样本全部用 OpenCV 合成，目的是让 rPPG 与 MediaPipe 两条链路分别暴露问题：
静态帧没有血流、遮挡会让关键点丢失、侧脸会让 FaceMesh 退化、闪烁与压缩会污染脉搏信号。
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Dict, List

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT_ROOT / "assets" / "demo" / "face_sample_12s.mp4"
OUT_DIR = PROJECT_ROOT / "data" / "samples"

WIDTH, HEIGHT = 480, 270
SEED = 20251205

MANIFEST: List[Dict] = []


def _reader():
    cap = cv2.VideoCapture(str(SOURCE))
    if not cap.isOpened():
        raise SystemExit("打不开源视频：{}".format(SOURCE))
    fps = cap.get(cv2.CAP_PROP_FPS) or 12.0
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(cv2.resize(frame, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA))
    cap.release()
    return frames, float(fps)


def _writer(path: Path, fps: float):
    for codec in ("avc1", "mp4v"):
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codec), fps, (WIDTH, HEIGHT))
        if writer.isOpened():
            return writer
        writer.release()
    raise SystemExit("无法创建视频写入器（avc1 / mp4v 均不可用）")


def _save(name: str, frames, fps: float, meta: Dict) -> None:
    path = OUT_DIR / name
    writer = _writer(path, fps)
    for frame in frames:
        writer.write(frame)
    writer.release()
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    entry = {"file": name, "size_mb": size_mb}
    entry.update(meta)
    MANIFEST.append(entry)
    print("  {:<34} {:>5.2f} MB  {}".format(name, size_mb, meta["name"]))


# ---------------------------------------------------------------------------
# 正常对照
# ---------------------------------------------------------------------------


def normal_natural(frames):
    return frames


def normal_slight_turn(frames):
    """小幅转头：整体做 ±3° 旋转加轻微平移，真人做这种动作很自然。"""
    out = []
    total = len(frames)
    for i, frame in enumerate(frames):
        angle = 3.0 * np.sin(2 * np.pi * i / total)
        dx = 4.0 * np.sin(2 * np.pi * i / total)
        matrix = cv2.getRotationMatrix2D((WIDTH / 2, HEIGHT / 2), angle, 1.0)
        matrix[0, 2] += dx
        out.append(cv2.warpAffine(frame, matrix, (WIDTH, HEIGHT), borderMode=cv2.BORDER_REFLECT))
    return out


# ---------------------------------------------------------------------------
# 异常对照
# ---------------------------------------------------------------------------


def deepfake_edge_flicker(frames):
    """换脸边缘闪烁：每 4 帧把面部区域整体位移几像素，制造接缝抖动与时间不连续。"""
    out = []
    for i, frame in enumerate(frames):
        if i % 4 == 0:
            shift = 6 if (i // 4) % 2 == 0 else -6
            face = frame[40:230, 90:390].copy()
            canvas = frame.copy()
            canvas[40:230, 90:390] = 0
            canvas[40:230, 90 + shift:390 + shift] = face
            frame = cv2.GaussianBlur(canvas, (3, 3), 0)
        out.append(frame)
    return out


def hand_occlusion(frames):
    """手掌遮脸：中段 4 秒整只手盖住面部，人脸关键点会成片丢失。"""
    out = []
    total = len(frames)
    for i, frame in enumerate(frames):
        canvas = frame.copy()
        if 36 <= i <= 68:
            cx = int(240 + 18 * np.sin(i / 6.0))
            cy = int(120 + 10 * np.cos(i / 5.0))
            cv2.ellipse(canvas, (cx, cy), (150, 118), 12, 0, 360, (58, 62, 68), -1)
            cv2.ellipse(canvas, (cx - 70, cy + 40), (48, 70), 24, 0, 360, (66, 70, 76), -1)
        out.append(canvas)
    return out


def static_photo(frames):
    """静态照片翻拍：整段复用首帧，没有任何血流引起的颜色变化。"""
    first = frames[0]
    return [first.copy() for _ in frames]


def profile_side(frames):
    """大角度侧脸：水平压缩 + 旋转，并周期性错位面部贴图，模拟 45° 侧脸时贴图脱落。"""
    out = []
    for i, frame in enumerate(frames):
        squeezed = cv2.resize(frame, (int(WIDTH * 0.72), HEIGHT), interpolation=cv2.INTER_AREA)
        canvas = np.zeros_like(frame)
        offset = 40 + (5 if (i // 6) % 2 == 0 else -5)
        canvas[:, offset:offset + squeezed.shape[1]] = squeezed
        matrix = cv2.getRotationMatrix2D((WIDTH / 2, HEIGHT / 2), -10.0, 1.0)
        out.append(cv2.warpAffine(canvas, matrix, (WIDTH, HEIGHT), borderMode=cv2.BORDER_REFLECT))
    return out


def low_quality(frames):
    """低画质强压缩：先缩到 200 宽再放大，并逐帧做低质量 JPEG 编解码。"""
    out = []
    for frame in frames:
        small = cv2.resize(frame, (200, 112), interpolation=cv2.INTER_AREA)
        blurry = cv2.resize(small, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)
        ok, buf = cv2.imencode(".jpg", blurry, [int(cv2.IMWRITE_JPEG_QUALITY), 18])
        out.append(cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else blurry)
    return out


def high_freq_flicker(frames):
    """高频闪烁：逐帧随机亮度抖动，叠加每 5 帧一次重复帧，污染脉搏波形。"""
    rng = random.Random(SEED)
    out = []
    previous = None
    for i, frame in enumerate(frames):
        if previous is not None and i % 5 == 0:
            out.append(previous.copy())
            continue
        gain = 1.0 + rng.uniform(-0.16, 0.16)
        noisy = np.clip(frame.astype(np.float32) * gain, 0, 255).astype(np.uint8)
        # 叠加 1-3 像素的逐帧抖动，模拟摄像头/编码不稳定造成的关键点跳动
        shift = 3 if i % 2 == 0 else -3
        noisy = np.roll(noisy, shift, axis=0)
        previous = noisy
        out.append(noisy)
    return out


# ---------------------------------------------------------------------------
# 元数据
# ---------------------------------------------------------------------------

SPECS = [
    (normal_natural, "01_normal_natural.mp4", {
        "id": "normal-natural",
        "name": "正常真人 · 自然光照",
        "kind": "normal",
        "expected": "低风险（实测 14.2）",
        "desc": "正脸、光线均匀、12 秒。作为所有异常样本的基线。",
    }),
    (normal_slight_turn, "02_normal_slight_turn.mp4", {
        "id": "normal-turn",
        "name": "正常真人 · 轻微转头",
        "kind": "normal",
        "expected": "低风险（实测 14.0）",
        "desc": "整体 ±3° 缓慢转头，真人做这个动作不会掉关键点。",
    }),
    (deepfake_edge_flicker, "03_deepfake_edge_flicker.mp4", {
        "id": "fake-flicker",
        "name": "AI 换脸 · 边缘闪烁跳帧",
        "kind": "anomaly",
        "expected": "中风险（实测 52.9）",
        "desc": "每 4 帧面部区域位移 6 像素，模拟换脸接缝抖动与跳帧。",
    }),
    (hand_occlusion, "04_hand_occlusion.mp4", {
        "id": "occlusion",
        "name": "手掌遮脸 · 关键点穿模",
        "kind": "anomaly",
        "expected": "高风险（实测 64.9）",
        "desc": "中段约 2.7 秒整只手盖住面部，模拟遮挡攻击下关键点丢失。",
    }),
    (static_photo, "05_static_photo.mp4", {
        "id": "static",
        "name": "静态照片翻拍 · 无心跳",
        "kind": "anomaly",
        "expected": "高风险（实测 72.0）",
        "desc": "整段复用首帧，像素完全不变，rPPG 提不到任何脉搏。",
    }),
    (profile_side, "06_profile_side.mp4", {
        "id": "profile",
        "name": "大角度侧脸 · 贴图错位",
        "kind": "anomaly",
        "expected": "中风险（实测 57.7）",
        "desc": "压缩 + 旋转 10°，并周期性错位面部贴图。",
    }),
    (low_quality, "07_low_quality.mp4", {
        "id": "low-quality",
        "name": "低画质强压缩 · 信号噪声",
        "kind": "anomaly",
        "expected": "中风险（实测 58.1）",
        "desc": "缩到 200 宽再放大，逐帧 JPEG 质量 18，模拟多次转发后的视频。",
    }),
    (high_freq_flicker, "08_high_freq_flicker.mp4", {
        "id": "flicker",
        "name": "高频闪烁 · 波形污染",
        "kind": "anomaly",
        "expected": "中风险（实测 53.5）",
        "desc": "逐帧 ±16% 亮度随机抖动，并每 5 帧插入重复帧。",
    }),
]


def main() -> int:
    if not SOURCE.is_file():
        raise SystemExit("缺少源样本：{}".format(SOURCE))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    frames, fps = _reader()
    print("源：{} 帧 @ {} fps，输出 {}×{}".format(len(frames), fps, WIDTH, HEIGHT))

    for func, name, meta in SPECS:
        _save(name, func(frames), fps, meta)

    manifest = {
        "source": SOURCE.name,
        "fps": fps,
        "resolution": [WIDTH, HEIGHT],
        "count": len(MANIFEST),
        "items": MANIFEST,
    }
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n共 {} 个样本，清单写入 {}".format(len(MANIFEST), OUT_DIR / "manifest.json"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
