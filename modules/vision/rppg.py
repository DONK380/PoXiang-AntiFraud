"""rPPG 生物活体信号提取模块（v2.0）。

从视频中提取人脸额头 / 双脸颊 ROI 的绿色通道（G 通道）均值序列，
经去趋势、0.7–3.0 Hz 带通滤波与 FFT 频谱分析，得到心率（BPM）与信噪比（SNR）。

设计要点：
- 纯信号处理函数（``bandpass_filter`` / ``compute_bpm``）与视频 I/O 解耦，便于单元测试；
- 所有异常统一抛 ``RppgError``，由 UI 层转成友好提示，绝不向上抛裸异常；
- 可选 ``progress`` 回调（0.0–1.0），供 Streamlit 进度条使用。

依赖：opencv-python-headless、numpy、scipy
"""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Union

import numpy as np

# 临时文件统一落项目内 data/tmp/，绝不写系统盘
_TMP_DIR = Path(__file__).resolve().parents[2] / "data" / "tmp"
_TMP_DIR.mkdir(parents=True, exist_ok=True)

try:  # 依赖缺失时不让整个应用 import 失败
    import cv2
    from scipy import signal as sp_signal

    DEPS_AVAILABLE = True
    _DEPS_ERROR = ""
except Exception as exc:  # pragma: no cover - 仅依赖缺失时触发
    cv2 = None  # type: ignore[assignment]
    sp_signal = None  # type: ignore[assignment]
    DEPS_AVAILABLE = False
    _DEPS_ERROR = "{}: {}".format(type(exc).__name__, exc)

# 生理合理区间
LOW_HZ = 0.7
HIGH_HZ = 3.0
MIN_DURATION_S = 3.0
MIN_VALID_SAMPLES = 30
MAX_ANALYZE_SECONDS = 15.0  # 云端 CPU 友好：超过 15 秒只分析前 15 秒
_ROI_LABELS = {"forehead": "额头", "left_cheek": "左脸颊", "right_cheek": "右脸颊"}


class RppgError(RuntimeError):
    """rPPG 分析失败（未检测到人脸 / 视频过短 / 解码失败等）。"""


@dataclass
class RppgResult:
    """一次 rPPG 分析的结构化结果。"""

    bpm: float
    snr_db: float
    waveform: np.ndarray
    reference: np.ndarray
    times: np.ndarray
    fps: float
    duration: float
    frames_analyzed: int
    face_ratio: float
    quality: float
    roi: str = "额头 + 双脸颊"
    source: str = "video"
    truncated: bool = False
    source_duration: float = 0.0
    warnings: list = field(default_factory=list)
    static_scene: bool = False  # 画面几乎无变化（静态图 / 冻结帧）
    timings: dict = field(default_factory=dict)  # 分阶段耗时（秒）：decode / roi / signal

    def to_summary(self) -> dict:
        """可 JSON 序列化的摘要（供报告 / 日志使用）。"""
        return {
            "bpm": round(float(self.bpm), 1),
            "snr_db": round(float(self.snr_db), 2),
            "duration": round(float(self.duration), 2),
            "frames": int(self.frames_analyzed),
            "face_ratio": round(float(self.face_ratio), 3),
            "quality": round(float(self.quality), 3),
            "roi": self.roi,
            "source": self.source,
        }


# ---------------------------------------------------------------------------
# 纯信号处理
# ---------------------------------------------------------------------------


def bandpass_filter(
    sig: np.ndarray, fs: float, low: float = LOW_HZ, high: float = HIGH_HZ, order: int = 3
) -> np.ndarray:
    """0.7–3.0 Hz 零相位带通滤波（Butterworth + sosfiltfilt）。"""
    if not DEPS_AVAILABLE:
        raise RppgError("缺少信号处理依赖（scipy）: {}".format(_DEPS_ERROR))
    x = np.asarray(sig, dtype=np.float64)
    if x.size < 8:
        raise RppgError("信号过短，无法滤波（仅 {} 个采样点）".format(x.size))

    nyq = fs / 2.0
    high_eff = min(high, nyq * 0.95)
    low_eff = max(low, 0.1)
    if low_eff >= high_eff:
        raise RppgError("采样率过低（{:.1f} Hz），无法覆盖 0.7–3.0 Hz 心率频段".format(fs))

    sos = sp_signal.butter(order, [low_eff / nyq, high_eff / nyq], btype="bandpass", output="sos")
    padlen = min(3 * (2 * len(sos) + 1), x.size - 1)
    return sp_signal.sosfiltfilt(sos, x, padlen=max(0, padlen))


def compute_bpm(sig: np.ndarray, fs: float, low: float = LOW_HZ, high: float = HIGH_HZ) -> tuple:
    """对已滤波信号做 FFT，返回 ``(bpm, snr_db, peak_hz)``。

    SNR 定义为心率峰值 ±0.15 Hz 内的平均功率谱密度与同频段其余频点平均 PSD 之比（dB）。
    """
    x = np.asarray(sig, dtype=np.float64)
    x = x - np.mean(x)
    n = x.size
    if n < 16:
        raise RppgError("有效采样点过少（{}），无法做频谱分析".format(n))

    win = np.hanning(n)
    spectrum = np.fft.rfft(x * win)
    freqs = np.fft.rfftfreq(n, d=1.0 / fs)
    power = np.abs(spectrum) ** 2

    band = (freqs >= low) & (freqs <= high)
    if not np.any(band):
        raise RppgError("频谱分辨率不足，无法定位心率峰")

    masked = np.where(band, power, 0.0)
    idx = int(np.argmax(masked))
    peak_hz = float(freqs[idx])

    # 抛物线插值，提升峰值频率精度
    if 0 < idx < len(power) - 1:
        a, b, c = power[idx - 1], power[idx], power[idx + 1]
        denom = a - 2.0 * b + c
        if abs(denom) > 1e-12:
            delta = 0.5 * (a - c) / denom
            df = float(freqs[1] - freqs[0])
            peak_hz = float(freqs[idx] + np.clip(delta, -0.5, 0.5) * df)

    bpm = peak_hz * 60.0

    sig_band = (freqs >= peak_hz - 0.15) & (freqs <= peak_hz + 0.15)
    noise_band = band & ~sig_band
    p_sig = float(np.mean(power[sig_band])) if np.any(sig_band) else 0.0
    p_noise = float(np.mean(power[noise_band])) if np.any(noise_band) else 0.0
    snr_db = 10.0 * np.log10(p_sig / max(p_noise, 1e-12) + 1e-12)
    snr_db = float(np.clip(snr_db, -20.0, 40.0))

    return bpm, snr_db, peak_hz


def _normalize(sig: np.ndarray, peak: float = 1.0) -> np.ndarray:
    x = np.asarray(sig, dtype=np.float64)
    scale = float(np.max(np.abs(x)))
    if scale < 1e-9:
        return np.zeros_like(x)
    return x / scale * peak


def _build_reference(times: np.ndarray, bpm: float) -> np.ndarray:
    """按测得心率生成相位对齐的基准正弦波，用于“实测 vs 基准”对比。"""
    freq = max(bpm, 1.0) / 60.0
    return _normalize(np.sin(2.0 * np.pi * freq * times), peak=0.85)


# ---------------------------------------------------------------------------
# 视频处理
# ---------------------------------------------------------------------------


def _materialize(source: Union[str, Path, bytes, bytearray]) -> tuple:
    """把输入统一成本地文件路径，返回 (路径, 是否临时文件)。"""
    if isinstance(source, (bytes, bytearray)):
        if not source:
            raise RppgError("视频内容为空")
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4", dir=str(_TMP_DIR))
        tmp.write(source)
        tmp.close()
        return tmp.name, True
    path = Path(str(source))
    if not path.exists():
        raise RppgError("找不到视频文件：{}".format(path.name))
    if path.stat().st_size == 0:
        raise RppgError("视频文件为空：{}".format(path.name))
    return str(path), False


def _roi_boxes(x: int, y: int, w: int, h: int) -> dict:
    """额头 + 左右脸颊三块 ROI（按人脸框比例，额头下移以避开刘海）。"""
    return {
        "forehead": (x + int(0.22 * w), y + int(0.12 * h), int(0.56 * w), int(0.18 * h)),
        "left_cheek": (x + int(0.12 * w), y + int(0.55 * h), int(0.24 * w), int(0.26 * h)),
        "right_cheek": (x + int(0.64 * w), y + int(0.55 * h), int(0.24 * w), int(0.26 * h)),
    }


def _sample_frame(frame, cascade, roi_names: tuple) -> dict:
    """采样单帧：检测人脸并返回各 ROI 的 G 通道均值；无人脸返回空字典。"""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3:
        return {}
    if frame.shape[1] > 480:
        scale = 480.0 / frame.shape[1]
        small = cv2.resize(frame, (480, max(1, int(frame.shape[0] * scale))))
    else:
        small = frame

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))
    if len(faces) == 0:
        return {}

    x, y, w, h = max(faces, key=lambda box: int(box[2]) * int(box[3]))
    boxes = _roi_boxes(int(x), int(y), int(w), int(h))

    values = {}
    for name in roi_names:
        box = boxes.get(name)
        if not box:
            continue
        rx, ry, rw, rh = box
        if rw <= 4 or rh <= 4:
            continue
        roi = small[ry : ry + rh, rx : rx + rw]
        if roi.size:
            values[name] = float(np.mean(roi[:, :, 1]))
    return values


def analyze_video(
    source: Union[str, Path, bytes, bytearray],
    sample_fps: float = 30.0,
    max_seconds: float = MAX_ANALYZE_SECONDS,
    progress: Optional[Callable[[float], None]] = None,
) -> RppgResult:
    """对视频做 rPPG 分析。

    Args:
        source: 视频路径或字节流（Streamlit UploadedFile 用 ``.getvalue()``）。
        sample_fps: 采样帧率，默认 30（尽量保持原帧率以保证心率精度）。
        max_seconds: 最多分析前 N 秒，默认 15（长视频自动截断，适配云端 CPU）。
        progress: 进度回调，入参 0.0–1.0。

    Raises:
        RppgError: 依赖缺失 / 解码失败 / 视频过短 / 未检测到稳定人脸。
    """
    if not DEPS_AVAILABLE:
        raise RppgError("缺少视觉依赖（opencv-python-headless / scipy）: {}".format(_DEPS_ERROR))

    path, is_tmp = _materialize(source)
    cap = None
    try:
        try:
            cap = cv2.VideoCapture(path)
        except Exception as exc:  # 解码器初始化异常（缺编解码器 / 文件头损坏）
            raise RppgError("视频解码器初始化失败：{}".format(exc))
        if cap is None or not cap.isOpened():
            raise RppgError("无法解码该视频，请确认格式为 MP4 / MOV / AVI")

        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not (1.0 <= src_fps <= 240.0):
            src_fps = 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / src_fps if total_frames > 0 else 0.0
        if duration and duration < MIN_DURATION_S:
            # 不抛 422：过短属于「样本不足」而不是「服务异常」，交给上层标 insufficient，
            # 前端显示「暂无法判断 + 转人工核验」，避免把后端错误栈暴露给用户。
            return RppgResult(
                bpm=0.0,
                snr_db=0.0,
                waveform=np.zeros(0),
                reference=np.zeros(0),
                times=np.zeros(0),
                fps=float(src_fps),
                duration=float(duration),
                frames_analyzed=0,
                face_ratio=0.0,
                quality=0.0,
                roi="未取到有效 ROI",
                source="video",
                truncated=False,
                source_duration=float(duration),
                warnings=[
                    "视频过短（{:.1f} 秒），样本不足以判断，建议转人工二次核验".format(duration)
                ],
                static_scene=False,
                timings={"decode_s": 0.0, "roi_s": 0.0, "signal_s": 0.0, "frames": 0, "fps": round(float(src_fps), 1)},
            )

        step = max(1, int(round(src_fps / max(1.0, sample_fps))))
        eff_fps = src_fps / step
        max_frames = int(max_seconds * src_fps)

        cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
        face_cascade = cv2.CascadeClassifier(cascade_path)
        if face_cascade.empty():
            raise RppgError("人脸检测模型加载失败（OpenCV cascade 缺失）")

        roi_names = ("forehead", "left_cheek", "right_cheek")
        roi_frames = {name: [] for name in roi_names}
        stamps = []
        frame_idx = 0
        analyzed = 0
        decode_s = 0.0
        roi_s = 0.0

        while frame_idx < max_frames:
            try:
                _t_read = time.perf_counter()
                ok, frame = cap.read()
                decode_s += time.perf_counter() - _t_read
            except Exception:  # 解码器异常（损坏帧 / 截断文件）直接收尾，用已采到的数据
                break
            if not ok:
                break
            if frame_idx % step:
                frame_idx += 1
                continue

            analyzed += 1
            stamps.append(frame_idx / src_fps)
            try:
                _t_roi = time.perf_counter()
                values = _sample_frame(frame, face_cascade, roi_names)
                roi_s += time.perf_counter() - _t_roi
            except Exception:  # 单帧处理失败（尺寸异常 / 色彩空间异常）按缺失处理
                values = {}
            for name in roi_names:
                roi_frames[name].append(values.get(name, np.nan))

            frame_idx += 1
            if progress and analyzed % 15 == 0 and total_frames:
                progress(min(0.95, frame_idx / float(min(total_frames, max_frames))))

        if analyzed == 0:
            raise RppgError("视频没有可读取的画面帧")
    finally:
        if cap is not None:
            cap.release()
        if is_tmp:
            try:
                os.unlink(path)
            except OSError:
                pass

    stamps_arr = np.asarray(stamps, dtype=np.float64)
    detected = np.zeros(stamps_arr.size, dtype=bool)
    for name in roi_names:
        detected |= ~np.isnan(np.asarray(roi_frames[name], dtype=np.float64))
    face_ratio = float(detected.mean()) if detected.size else 0.0

    if face_ratio < 0.3:
        raise RppgError("人脸出现比例过低（{:.0%}），无法提取连续脉搏信号".format(face_ratio))

    _t_signal = time.perf_counter()
    candidates = []
    for name in roi_names:
        series = np.asarray(roi_frames[name], dtype=np.float64)
        mask = ~np.isnan(series)
        if int(mask.sum()) < MIN_VALID_SAMPLES:
            continue
        ts = stamps_arr[mask]
        vals = series[mask]
        if ts[-1] - ts[0] < MIN_DURATION_S:
            continue
        grid_i = np.arange(ts[0], ts[-1], 1.0 / eff_fps)
        interp = np.interp(grid_i, ts, vals)
        wave = _normalize(bandpass_filter(sp_signal.detrend(interp), eff_fps))
        try:
            bpm_i, snr_i, _ = compute_bpm(wave, eff_fps)
        except RppgError:
            continue
        candidates.append({"name": name, "bpm": bpm_i, "snr": snr_i, "t": grid_i, "wave": wave})

    signal_s = time.perf_counter() - _t_signal

    if not candidates:
        raise RppgError(
            "未检测到稳定人脸（有效帧 {}/{}）。请使用正脸、光线均匀、单人出镜的视频".format(
                int(detected.sum()), analyzed
            )
        )

    # 三块 ROI 各自独立解算，取信噪比最高者，避免额头刘海/运动伪影拖累整体
    best = max(candidates, key=lambda item: item["snr"])
    bpm, snr_db = float(best["bpm"]), float(best["snr"])
    if not (40.0 <= bpm <= 180.0):
        raise RppgError("频谱峰值异常（{:.0f} BPM），疑似画面抖动或光照剧变".format(bpm))

    roi_label = _ROI_LABELS.get(best["name"], best["name"])
    quality = 0.55 * face_ratio + 0.45 * float(np.clip((snr_db + 5.0) / 30.0, 0.0, 1.0))
    warnings = []

    # 静态图 / 冻结帧：编码噪声会让信号"看起来有波动"，但相对幅度远低于真人血流
    best_series = np.asarray(roi_frames[best["name"]], dtype=np.float64)
    valid_series = best_series[~np.isnan(best_series)]
    rel_std = (
        float(np.std(valid_series) / max(1.0, abs(float(np.mean(valid_series))))) if valid_series.size else 0.0
    )
    static_scene = rel_std < 0.0035
    if static_scene:
        quality = min(quality, 0.08)
        warnings.append(
            "画面几乎无变化（相对波动 {:.4f}），疑似静态图或冻结帧，未取得有效脉搏".format(rel_std)
        )
    if face_ratio < 0.75:
        warnings.append("人脸出现比例偏低（{:.0%}），结果置信度受影响".format(face_ratio))
    if snr_db < 3.0:
        warnings.append("信噪比偏低（{:.1f} dB），建议在稳定光照下重拍".format(snr_db))
    if len(candidates) > 1:
        others = "、".join(
            "{} {:.0f}BPM/{:.1f}dB".format(_ROI_LABELS.get(c["name"], c["name"]), c["bpm"], c["snr"])
            for c in candidates
            if c["name"] != best["name"]
        )
        warnings.append("三块 ROI 独立解算，采用{}（SNR 最高）；对照 {}".format(roi_label, others))

    if progress:
        progress(1.0)

    grid = best["t"]
    return RppgResult(
        bpm=bpm,
        snr_db=snr_db,
        waveform=best["wave"],
        reference=_build_reference(grid, bpm),
        times=grid - grid[0],
        fps=float(eff_fps),
        duration=float(grid[-1] - grid[0]),
        frames_analyzed=int(analyzed),
        face_ratio=float(face_ratio),
        quality=float(np.clip(quality, 0.0, 1.0)),
        roi=roi_label,
        source="video",
        truncated=bool(duration and duration > max_seconds + 0.1),
        source_duration=float(duration or 0.0),
        warnings=warnings,
        static_scene=static_scene,
        timings={
            "decode_s": round(decode_s, 4),
            "roi_s": round(roi_s, 4),
            "signal_s": round(signal_s, 4),
            "frames": int(analyzed),
            "fps": round(float(eff_fps), 1),
        },
    )


def demo_result(bpm: float = 72.0) -> RppgResult:
    """内置演示数据：合成一段带噪声与呼吸调制的脉搏波，走同一套滤波 / FFT 流程。"""
    if not DEPS_AVAILABLE:
        raise RppgError("缺少视觉依赖（opencv-python-headless / scipy）: {}".format(_DEPS_ERROR))

    rng = np.random.default_rng(7)
    fs = 30.0
    duration = 12.0
    t = np.arange(0.0, duration, 1.0 / fs)
    f0 = bpm / 60.0

    pulse = np.sin(2 * np.pi * f0 * t)
    pulse += 0.32 * np.sin(2 * np.pi * 2 * f0 * t + 0.6)
    pulse += 0.14 * np.sin(2 * np.pi * 3 * f0 * t + 1.1)
    pulse += 0.28 * np.sin(2 * np.pi * 0.26 * t + 0.4)          # 呼吸调制
    pulse += 0.10 * np.sin(2 * np.pi * 0.05 * t)                 # 基线漂移
    pulse += 0.09 * rng.standard_normal(t.size)                  # 传感器噪声
    pulse += 0.03 * rng.standard_normal(t.size) * np.sin(2 * np.pi * 1.7 * t)

    filtered = bandpass_filter(sp_signal.detrend(pulse), fs)
    filtered = _normalize(filtered)
    measured_bpm, snr_db, _ = compute_bpm(filtered, fs)

    return RppgResult(
        bpm=float(measured_bpm),
        snr_db=float(snr_db),
        waveform=filtered,
        reference=_build_reference(t, measured_bpm),
        times=t,
        fps=fs,
        duration=duration,
        frames_analyzed=int(t.size),
        face_ratio=0.97,
        quality=0.92,
        source="demo",
        warnings=["当前为内置演示数据，非真实视频提取结果"],
    )
