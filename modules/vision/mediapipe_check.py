"""MediaPipe 物理破防检测模块（v2.0）。

用 MediaPipe Tasks API（FaceLandmarker + HandLandmarker）逐帧分析视频，
检测三类“物理破防”异常并输出判定结果与异常时间戳：

1. 大角度侧脸：头部偏航角（yaw）超过阈值，换脸模型在此姿态下最易穿帮；
2. 手部遮挡：手部关键点落入人脸包围盒，遮挡边缘易出现融合伪影；
3. 关键点异常跳变 / 丢失：相邻帧稳定关键点位移异常，或人脸跟踪中断。

依赖：mediapipe、opencv-python-headless、numpy
模型：首次运行自动下载官方 ``.task`` 模型到项目 ``models/`` 目录（已被 .gitignore 忽略）。
"""

from __future__ import annotations

import os
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Union

import numpy as np

# 临时文件统一落项目内 data/tmp/，绝不写系统盘
_TMP_DIR = Path(__file__).resolve().parents[2] / "data" / "tmp"
_TMP_DIR.mkdir(parents=True, exist_ok=True)

# MediaPipe / LiteRT 默认会向 stderr 打印大量 INFO，压低日志级别避免污染 Streamlit 控制台
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

try:  # 依赖缺失时不让整个应用 import 失败
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import vision
    from mediapipe.tasks.python.core.base_options import BaseOptions

    DEPS_AVAILABLE = True
    _DEPS_ERROR = ""
except Exception as exc:  # pragma: no cover - 仅依赖缺失时触发
    mp = None  # type: ignore[assignment]
    vision = None  # type: ignore[assignment]
    BaseOptions = None  # type: ignore[assignment]
    cv2 = None  # type: ignore[assignment]
    DEPS_AVAILABLE = False
    _DEPS_ERROR = "{}: {}".format(type(exc).__name__, exc)

MODEL_DIR = Path(__file__).resolve().parents[2] / "models"

FACE_MODEL_NAME = "face_landmarker.task"
FACE_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
FACE_MODEL_BYTES = 3_758_596

HAND_MODEL_NAME = "hand_landmarker.task"
HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)
HAND_MODEL_BYTES = 7_819_105

YAW_THRESHOLD_DEG = 35.0
JITTER_THRESHOLD = 0.065
JITTER_YAW_TOLERANCE = 5.0
MIN_DURATION_S = 2.0
MAX_ANALYZE_SECONDS = 15.0
SAMPLE_FPS = 12.0  # 物理破防按 10–15 FPS 抽帧，兼顾云端 CPU 与动作捕捉


class PhysicalCheckError(RuntimeError):
    """物理破防检测失败（模型缺失 / 未检测到人脸 / 解码失败等）。"""


@dataclass
class AnomalyEvent:
    """单条异常事件。"""

    t: float
    kind: str
    detail: str
    severity: str = "中"

    def as_dict(self) -> dict:
        return {
            "时间": "{:.1f}s".format(self.t),
            "类型": self.kind,
            "详情": self.detail,
            "等级": self.severity,
            "_t": round(float(self.t), 2),
        }


@dataclass
class PhysicalCheckResult:
    """一次物理破防分析的结构化结果。"""

    risk_score: float
    verdict: str
    events: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    frames_analyzed: int = 0
    face_ratio: float = 0.0
    duration: float = 0.0
    source: str = "video"
    truncated: bool = False
    source_duration: float = 0.0
    warnings: list = field(default_factory=list)

    def to_summary(self) -> dict:
        return {
            "risk_score": round(float(self.risk_score), 1),
            "verdict": self.verdict,
            "events": len(self.events),
            "frames": int(self.frames_analyzed),
            "face_ratio": round(float(self.face_ratio), 3),
            "source": self.source,
        }


# ---------------------------------------------------------------------------
# 模型管理
# ---------------------------------------------------------------------------


def _download(url: str, target: Path, timeout: float = 120.0) -> None:
    tmp = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(url, timeout=timeout) as resp, open(tmp, "wb") as fh:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
    if tmp.stat().st_size < 100_000:
        tmp.unlink(missing_ok=True)
        raise PhysicalCheckError("模型下载不完整：{}".format(target.name))
    tmp.replace(target)


def ensure_model(name: str, url: str, expected_bytes: int) -> Path:
    """确保模型文件存在且完整；缺失或大小不符时自动下载到 ``models/``。

    以官方文件大小作为完整性基准（允许 2% 误差），避免把半截下载当成可用模型。
    """
    path = MODEL_DIR / name
    threshold = int(expected_bytes * 0.98)
    if path.exists() and path.stat().st_size >= threshold:
        return path

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink(missing_ok=True)
    try:
        _download(url, path)
    except Exception as exc:
        raise PhysicalCheckError(
            "物理破防模型未就绪（{}）。请检查网络后重试，或点击「加载内置演示数据」体验流程。原始错误：{}".format(
                name, exc
            )
        )

    if path.stat().st_size < threshold:
        size = path.stat().st_size
        path.unlink(missing_ok=True)
        raise PhysicalCheckError(
            "模型文件不完整（{}：{} 字节，应为 {} 字节），请检查网络后重试".format(name, size, expected_bytes)
        )
    return path


def _build_face_landmarker(model_path: Path, fps: float):
    options = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=0.5,
        min_face_presence_confidence=0.5,
        min_tracking_confidence=0.5,
        output_face_blendshapes=False,
        output_facial_transformation_matrixes=True,
    )
    return vision.FaceLandmarker.create_from_options(options)


def _build_hand_landmarker(model_path: Path):
    options = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.4,
        min_hand_presence_confidence=0.4,
        min_tracking_confidence=0.4,
    )
    return vision.HandLandmarker.create_from_options(options)


# ---------------------------------------------------------------------------
# 视频处理
# ---------------------------------------------------------------------------


def _materialize(source: Union[str, Path, bytes, bytearray]) -> tuple:
    if isinstance(source, (bytes, bytearray)):
        if not source:
            raise PhysicalCheckError("视频内容为空")
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4", dir=str(_TMP_DIR))
        tmp.write(source)
        tmp.close()
        return tmp.name, True
    path = Path(str(source))
    if not path.exists():
        raise PhysicalCheckError("找不到视频文件：{}".format(path.name))
    if path.stat().st_size == 0:
        raise PhysicalCheckError("视频文件为空：{}".format(path.name))
    return str(path), False


def _yaw_from_matrix(matrix) -> Optional[float]:
    """从 4x4 人脸变换矩阵解出偏航角（度）。"""
    try:
        m = np.asarray(matrix, dtype=np.float64)
        if m.shape[0] < 3:
            return None
        rotation = m[:3, :3]
        angles = cv2.RQDecomp3x3(rotation)[0]
        return float(angles[1])
    except Exception:
        return None


def _bbox_from_landmarks(landmarks) -> tuple:
    xs = [p.x for p in landmarks]
    ys = [p.y for p in landmarks]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _palm_center(hand_landmarks) -> tuple:
    idx = [0, 5, 9, 13, 17]
    xs = [hand_landmarks[i].x for i in idx]
    ys = [hand_landmarks[i].y for i in idx]
    return float(np.mean(xs)), float(np.mean(ys))


def _event_is_new(events: list, kind: str, t: float, min_gap: float = 0.8) -> bool:
    return not any(e.kind == kind and abs(e.t - t) < min_gap for e in events)


def analyze_video(
    source: Union[str, Path, bytes, bytearray],
    sample_fps: float = SAMPLE_FPS,
    max_seconds: float = MAX_ANALYZE_SECONDS,
    use_hands: bool = True,
    progress: Optional[Callable[[float], None]] = None,
) -> PhysicalCheckResult:
    """对视频做物理破防检测（默认前 15 秒、12 FPS 抽帧）。

    Raises:
        PhysicalCheckError: 依赖/模型缺失、解码失败、视频过短或全程未检测到人脸。
    """
    if not DEPS_AVAILABLE:
        raise PhysicalCheckError("缺少 MediaPipe 依赖：{}".format(_DEPS_ERROR))

    face_model = ensure_model(FACE_MODEL_NAME, FACE_MODEL_URL, FACE_MODEL_BYTES)

    hand_model = None
    hand_warning = ""
    if use_hands:
        try:
            hand_model = ensure_model(HAND_MODEL_NAME, HAND_MODEL_URL, HAND_MODEL_BYTES)
        except PhysicalCheckError as exc:
            hand_warning = "手部模型不可用，已降级为几何遮挡启发式：{}".format(exc)

    path, is_tmp = _materialize(source)
    face_landmarker = hand_landmarker = None
    cap = None

    try:
        try:
            cap = cv2.VideoCapture(path)
        except Exception as exc:
            raise PhysicalCheckError("视频解码器初始化失败：{}".format(exc))
        if cap is None or not cap.isOpened():
            raise PhysicalCheckError("无法解码该视频，请确认格式为 MP4 / MOV / AVI")

        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not (1.0 <= src_fps <= 240.0):
            src_fps = 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / src_fps if total_frames else 0.0
        if duration and duration < MIN_DURATION_S:
            raise PhysicalCheckError("视频过短（{:.1f} 秒），至少需要 {:.0f} 秒".format(duration, MIN_DURATION_S))

        try:
            face_landmarker = _build_face_landmarker(face_model, src_fps)
        except Exception as exc:
            raise PhysicalCheckError("人脸关键点模型加载失败：{}".format(exc))

        if hand_model is not None:
            try:
                hand_landmarker = _build_hand_landmarker(hand_model)
            except Exception as exc:  # 手部模型损坏时降级，不拖垮整体检测
                hand_warning = "手部模型加载失败，已降级为几何遮挡启发式：{}".format(exc)
                hand_landmarker = None

        step = max(1, int(round(src_fps / max(1.0, sample_fps))))
        eff_fps = src_fps / step
        max_frames = int(max_seconds * src_fps)

        events: list = []
        yaws: list = []
        analyzed = 0
        detections = 0
        occlusion_frames = 0
        big_yaw_frames = 0
        lost_frames = 0
        lost_run = 0
        jitter_events = 0
        prev_nose = None
        prev_yaw = None
        ts_ms = 0

        frame_idx = 0
        inference_errors = 0
        while frame_idx < max_frames:
            try:
                ok, frame = cap.read()
            except Exception:  # 损坏帧 / 截断文件：停止读取，用已分析结果出结论
                break
            if not ok:
                break
            if frame_idx % step:
                frame_idx += 1
                continue

            analyzed += 1
            t = frame_idx / src_fps
            try:
                if frame.shape[1] > 512:
                    scale = 512.0 / frame.shape[1]
                    frame = cv2.resize(frame, (512, max(1, int(frame.shape[0] * scale))))

                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

                ts_ms = max(ts_ms + 1, int(t * 1000))
                face_result = face_landmarker.detect_for_video(mp_image, ts_ms)
                inference_errors = 0
            except Exception as exc:  # 单帧推理失败不致命，连续失败才判定为模型异常
                inference_errors += 1
                if inference_errors > 8:
                    raise PhysicalCheckError(
                        "MediaPipe 推理连续失败，可能模型文件损坏或运行环境缺库：{}".format(exc)
                    )
                frame_idx += 1
                continue

            landmarks = face_result.face_landmarks[0] if face_result.face_landmarks else None
            if landmarks:
                detections += 1
                lost_run = 0
                bx, by, bw, bh = _bbox_from_landmarks(landmarks)
                yaw = None
                if face_result.facial_transformation_matrixes:
                    yaw = _yaw_from_matrix(face_result.facial_transformation_matrixes[0])
                if yaw is not None:
                    yaws.append(abs(yaw))
                    if abs(yaw) > YAW_THRESHOLD_DEG:
                        big_yaw_frames += 1
                        if _event_is_new(events, "大角度侧脸", t):
                            events.append(
                                AnomalyEvent(
                                    t=t,
                                    kind="大角度侧脸",
                                    detail="偏航角 {:.0f}°，超出 {:.0f}° 阈值，侧脸轮廓易暴露".format(
                                        abs(yaw), YAW_THRESHOLD_DEG
                                    ),
                                    severity="中" if abs(yaw) < 55 else "高",
                                )
                            )

                nose = landmarks[1]
                if prev_nose is not None and bw > 1e-3:
                    shift = float(np.hypot(nose.x - prev_nose[0], nose.y - prev_nose[1])) / bw
                    stabilized = prev_yaw is None or yaw is None or abs(abs(yaw) - abs(prev_yaw)) < JITTER_YAW_TOLERANCE
                    if shift > JITTER_THRESHOLD and stabilized:
                        jitter_events += 1
                        if _event_is_new(events, "关键点异常跳变", t):
                            events.append(
                                AnomalyEvent(
                                    t=t,
                                    kind="关键点异常跳变",
                                    detail="鼻尖关键点单帧位移 {:.1f}% 脸宽，头部姿态未同步变化".format(shift * 100),
                                    severity="高" if shift > 0.12 else "中",
                                )
                            )
                prev_nose = (nose.x, nose.y)
                prev_yaw = yaw

                if hand_landmarker is not None and analyzed % 2 == 1:
                    hand_result = hand_landmarker.detect_for_video(mp_image, ts_ms)
                    for hand in hand_result.hand_landmarks or []:
                        px, py = _palm_center(hand)
                        if bx - 0.08 * bw <= px <= bx + 1.08 * bw and by - 0.08 * bh <= py <= by + 1.08 * bh:
                            occlusion_frames += 2  # 隔帧检测，按 2 帧计入遮挡时长
                            if _event_is_new(events, "手部遮挡面部", t):
                                events.append(
                                    AnomalyEvent(
                                        t=t,
                                        kind="手部遮挡面部",
                                        detail="手掌中心进入人脸包围盒，遮挡边缘易出现融合伪影",
                                        severity="中",
                                    )
                                )
                            break
            else:
                lost_frames += 1
                lost_run += 1
                prev_nose = None
                if lost_run == 2 and _event_is_new(events, "人脸跟踪丢失", t):
                    events.append(
                        AnomalyEvent(
                            t=max(0.0, t - 1.0 / max(eff_fps, 1.0)),
                            kind="人脸跟踪丢失",
                            detail="连续 2 帧以上未检测到人脸关键点",
                            severity="中",
                        )
                    )

            frame_idx += 1
            if progress and analyzed % 10 == 0 and total_frames:
                progress(min(0.95, frame_idx / float(min(total_frames, max_frames))))

        if analyzed == 0:
            raise PhysicalCheckError("视频没有可读取的画面帧")
        if detections == 0:
            raise PhysicalCheckError("整段视频未检测到人脸，请上传正脸清晰、单人出镜的视频")

        face_ratio = detections / float(analyzed)
        occlusion_seconds = occlusion_frames / eff_fps
        big_yaw_seconds = big_yaw_frames / eff_fps
        loss_ratio = lost_frames / float(analyzed)

        risk = 100.0 * (
            0.42 * min(1.0, occlusion_seconds / 2.0)
            + 0.28 * min(1.0, big_yaw_seconds / 3.0)
            + 0.20 * min(1.0, jitter_events / 6.0)
            + 0.10 * min(1.0, loss_ratio / 0.30)
        )
        # 单看某一项时权重会被稀释，这里给三类强证据补下限
        if jitter_events >= 8:
            risk = max(risk, 55.0)
        if loss_ratio >= 0.20:
            risk = max(risk, 65.0)
        if occlusion_seconds >= 1.5:
            risk = max(risk, 62.0)

        risk = float(np.clip(risk, 0.0, 100.0))
        verdict = (
            "未发现明显物理破防特征"
            if risk < 25
            else ("存在可疑物理交互异常，建议人工复核" if risk < 55 else "高度疑似实时换脸 / 遮挡攻击")
        )

        warnings = []
        if hand_warning:
            warnings.append(hand_warning)
        if face_ratio < 0.6:
            warnings.append("人脸检出率偏低（{:.0%}），判定置信度受影响".format(face_ratio))

        if progress:
            progress(1.0)

        metrics = {
            "max_yaw": round(max(yaws), 1) if yaws else 0.0,
            "avg_yaw": round(float(np.mean(yaws)), 1) if yaws else 0.0,
            "big_yaw_seconds": round(big_yaw_seconds, 2),
            "occlusion_seconds": round(occlusion_seconds, 2),
            "jitter_events": jitter_events,
            "lost_ratio": round(loss_ratio, 3),
            "face_ratio": round(face_ratio, 3),
            "hand_model": hand_landmarker is not None,
        }

        return PhysicalCheckResult(
            risk_score=risk,
            verdict=verdict,
            events=events,
            metrics=metrics,
            frames_analyzed=analyzed,
            face_ratio=face_ratio,
            duration=float(min(duration or 0.0, max_seconds)) if duration else float(analyzed / eff_fps),
            source="video",
            truncated=bool(duration and duration > max_seconds + 0.1),
            source_duration=float(duration or 0.0),
            warnings=warnings,
        )
    finally:
        if face_landmarker is not None:
            face_landmarker.close()
        if hand_landmarker is not None:
            hand_landmarker.close()
        if cap is not None:
            cap.release()
        if is_tmp:
            try:
                os.unlink(path)
            except OSError:
                pass


def demo_result() -> PhysicalCheckResult:
    """内置演示数据：构造一段典型的“换脸穿帮”判定结果。"""
    events = [
        AnomalyEvent(3.2, "大角度侧脸", "偏航角 52°，超出 35° 阈值，侧脸轮廓易暴露", "高"),
        AnomalyEvent(7.8, "手部遮挡面部", "手掌中心进入人脸包围盒，遮挡边缘出现融合伪影", "中"),
        AnomalyEvent(11.4, "关键点异常跳变", "鼻尖关键点单帧位移 14.2% 脸宽，头部姿态未同步变化", "高"),
    ]
    return PhysicalCheckResult(
        risk_score=78.0,
        verdict="高度疑似实时换脸 / 遮挡攻击",
        events=events,
        metrics={
            "max_yaw": 52.0,
            "avg_yaw": 14.6,
            "big_yaw_seconds": 2.4,
            "occlusion_seconds": 1.3,
            "jitter_events": 3,
            "lost_ratio": 0.08,
            "face_ratio": 0.94,
            "hand_model": True,
        },
        frames_analyzed=120,
        face_ratio=0.94,
        duration=12.0,
        source="demo",
        warnings=["当前为内置演示数据，非真实视频检测结果"],
    )
