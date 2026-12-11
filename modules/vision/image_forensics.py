"""图片 / 截图鉴伪：ELA、EXIF、人脸边缘与频域伪影，全部本地计算。

设计约束：
- 不依赖外网，纯 Pillow + OpenCV，单张图 < 1 秒；
- 未配置视觉大模型时，用图像取证结论 + 规则推断兜底，绝不返回 500；
- 输出里的 ELA 图统一压到 640 宽并转 Base64，避免前端拉大图。
"""

from __future__ import annotations

import base64
import io
import os
import re
from pathlib import Path
from typing import Any, Dict, List

import cv2
import numpy as np
from PIL import Image, ImageChops

# 解压炸弹防护：超大图直接由 Pillow 抛错，而不是把内存打满
Image.MAX_IMAGE_PIXELS = 40_000_000

MAX_SIDE = 640
ALLOWED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# EXIF 里能说明「这不是相机直出」的软件痕迹
SOFTWARE_TRACES = [
    ("Photoshop", "Adobe Photoshop"),
    ("Lightroom", "Adobe Lightroom"),
    ("GIMP", "GIMP"),
    ("Stable Diffusion", "Stable Diffusion"),
    ("ComfyUI", "ComfyUI"),
    ("Midjourney", "Midjourney"),
    ("DALL", "DALL·E"),
    ("Firefly", "Adobe Firefly"),
    ("美图", "美图秀秀"),
    ("Snapseed", "Snapseed"),
    ("AIGC", "AIGC 生成工具"),
]


def _b64_png(array_bgr: np.ndarray) -> str:
    ok, buf = cv2.imencode(".png", array_bgr)
    if not ok:
        return ""
    return "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def _fit(img: Image.Image) -> Image.Image:
    if max(img.size) <= MAX_SIDE:
        return img
    scale = MAX_SIDE / float(max(img.size))
    return img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)


def _load_exif(img: Image.Image) -> Dict[str, Any]:
    """读取 EXIF 与 PNG 文本块里的软件信息。"""
    info: Dict[str, Any] = {"present": False, "camera": "", "software": "", "datetime": "", "raw": {}}
    try:
        exif = img.getexif()
        mapping = {271: "make", 272: "model", 305: "software", 306: "datetime", 274: "orientation"}
        for tag, key in mapping.items():
            value = exif.get(tag)
            if value:
                info["raw"][key] = str(value).strip()
    except Exception:
        pass

    # PNG 常见 tEXt 块
    for key in ("Software", "software", "Comment", "comment"):
        value = (img.info or {}).get(key)
        if value and not info["raw"].get("software"):
            info["raw"]["software"] = str(value).strip()

    make = info["raw"].get("make", "")
    model = info["raw"].get("model", "")
    info["camera"] = " ".join(x for x in (make, model) if x)
    info["software"] = info["raw"].get("software", "")
    info["datetime"] = info["raw"].get("datetime", "")
    info["present"] = bool(info["raw"])

    traces: List[str] = []
    software_text = (info["software"] + " " + str((img.info or {}).get("Comment", ""))).lower()
    for needle, label in SOFTWARE_TRACES:
        if needle.lower() in software_text:
            traces.append(label)
    info["traces"] = traces
    return info


def _ela(img: Image.Image) -> Dict[str, Any]:
    """误差水平分析：JPEG 重压缩后做差，放大后转热力图。"""
    rgb = img.convert("RGB")
    buffer = io.BytesIO()
    rgb.save(buffer, format="JPEG", quality=90)
    buffer.seek(0)
    recompressed = Image.open(buffer).convert("RGB")

    diff = np.asarray(ImageChops.difference(rgb, recompressed)).astype(np.float32)
    amplified = np.clip(diff * 22.0, 0, 255).astype(np.uint8)
    heat = amplified.max(axis=2)

    colored = cv2.applyColorMap(heat, cv2.COLORMAP_JET)
    # 只在误差明显的地方着色，保留原图可读性，否则整张图会被染成蓝色
    base = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR).astype(np.float32)
    alpha = np.clip((heat.astype(np.float32) - 25.0) / 110.0, 0.0, 0.9)[..., None]
    overlay = (base * (1.0 - alpha) + colored.astype(np.float32) * alpha).astype(np.uint8)

    p99 = float(np.percentile(heat, 99))
    hotspot_ratio = float((heat > 60).mean())
    mean = float(heat.mean())

    # 分块一致性：整图均匀重压缩时各块差异接近，局部粘贴会有一两块明显偏高
    block = 32
    block_means = [
        float(heat[y : y + block, x : x + block].mean())
        for y in range(0, heat.shape[0] - block + 1, block)
        for x in range(0, heat.shape[1] - block + 1, block)
    ]
    median_block = float(np.median(block_means)) if block_means else 0.0
    max_block = float(max(block_means)) if block_means else 0.0
    block_ratio = round(max_block / max(median_block, 0.05), 2)

    # 只保留最亮的两块区域，作为「可疑区域」提示
    hotspots: List[Dict[str, Any]] = []
    try:
        mask = (heat > max(70.0, p99 * 0.8)).astype(np.uint8) * 255
        mask = cv2.dilate(mask, np.ones((5, 5), np.uint8), iterations=2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = sorted(
            (cv2.boundingRect(c) for c in contours if cv2.contourArea(c) > 200),
            key=lambda b: b[2] * b[3],
            reverse=True,
        )
        h, w = heat.shape[:2]
        for x, y, bw, bh in boxes[:2]:
            hotspots.append(
                {"x": round(x / w, 3), "y": round(y / h, 3), "w": round(bw / w, 3), "h": round(bh / h, 3)}
            )
    except Exception:
        pass

    return {
        "mean": round(mean, 2),
        "p99": round(p99, 2),
        "hotspot_ratio": round(hotspot_ratio, 4),
        "block_ratio": block_ratio,
        "max_block": round(max_block, 2),
        "hotspots": hotspots,
        "heatmap": _b64_png(colored),
        "overlay": _b64_png(overlay),
    }


def _face_metrics(rgb: np.ndarray) -> Dict[str, Any]:
    """人脸清晰度 / 背景清晰度 / 高频能量 / 肤色与背景色差。"""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    # OpenCV 5 的 headless 包移除了 CascadeClassifier，这里做能力检测后优雅降级
    faces = []
    cascade = None
    if hasattr(cv2, "CascadeClassifier"):
        try:
            cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        except Exception:
            cascade = None
    if cascade is not None and not cascade.empty() and gray.size:
        faces = cascade.detectMultiScale(gray, 1.1, 5, minSize=(60, 60))

    hf_ratio = 0.0
    try:
        spectrum = np.abs(np.fft.fftshift(np.fft.fft2(gray.astype(np.float32))))
        h, w = spectrum.shape
        cy, cx = h // 2, w // 2
        radius = min(h, w) // 2
        yy, xx = np.ogrid[:h, :w]
        dist = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2) / max(1, radius)
        total = float(spectrum.sum()) or 1.0
        hf_ratio = float(spectrum[dist > 0.45].sum() / total)
    except Exception:
        pass

    if len(faces) == 0:
        issues = [] if cascade is not None else ["当前 OpenCV 缺少级联分类器，未做面部指标计算"]
        return {
            "count": 0,
            "sharpness_face": None,
            "sharpness_bg": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1),
            "blur_gap": None,
            "hf_ratio": round(hf_ratio, 4),
            "color_shift": None,
            "issues": issues,
        }

    x, y, fw, fh = max(faces, key=lambda b: int(b[2]) * int(b[3]))
    face_gray = gray[y : y + fh, x : x + fw]
    sharp_face = float(cv2.Laplacian(face_gray, cv2.CV_64F).var())

    bg_mask = np.ones_like(gray, dtype=np.uint8) * 255
    bg_mask[y : y + fh, x : x + fw] = 0
    bg_gray = np.where(bg_mask > 0, gray, 0).astype(np.uint8)
    sharp_bg = float(cv2.Laplacian(bg_gray, cv2.CV_64F).var())

    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    face_lab = lab[y : y + fh, x : x + fw].reshape(-1, 3)
    bg_lab = lab[bg_mask > 0].reshape(-1, 3)
    color_shift = float(np.linalg.norm(face_lab.mean(axis=0)[1:] - bg_lab.mean(axis=0)[1:]))

    blur_gap = round(sharp_face / max(sharp_bg, 1e-3), 3)
    issues: List[str] = []
    if blur_gap < 0.30:
        issues.append("面部清晰度明显低于背景，可能存在磨皮、贴图或生成痕迹")
    if color_shift > 16:
        issues.append("面部与背景存在明显色差，疑似换脸融合或局部拼接")
    if hf_ratio < 0.012:
        issues.append("高频细节偏少，画面可能经过强降噪或由生成模型输出")

    return {
        "count": int(len(faces)),
        "sharpness_face": round(sharp_face, 1),
        "sharpness_bg": round(sharp_bg, 1),
        "blur_gap": blur_gap,
        "hf_ratio": round(hf_ratio, 4),
        "color_shift": round(color_shift, 1),
        "issues": issues,
    }


def _qr_count(rgb: np.ndarray) -> int:
    try:
        detector = cv2.QRCodeDetector()
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        result = detector.detectMulti(gray)
        # OpenCV 4.x 返回 3 个值，5.x 只返回 2 个，这里统一处理
        ok = bool(result[0]) if result else False
        points = result[1] if len(result) > 1 else None
        if not ok and points is None:
            single = detector.detect(gray)
            if single and single[0]:
                return 1
        if points is not None:
            return int(len(points))
    except Exception:
        pass
    return 0


def _content_rules(rgb: np.ndarray, exif: Dict, face: Dict, qr: int) -> Dict[str, Any]:
    """无 OCR 时的规则推断：白底截图、红头文件、公章、二维码、AI 人脸。"""
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    white_ratio = float(((hsv[:, :, 1] < 28) & (hsv[:, :, 2] > 200)).mean())
    red_mask = (((hsv[:, :, 0] < 10) | (hsv[:, :, 0] > 168)) & (hsv[:, :, 1] > 110) & (hsv[:, :, 2] > 80))
    red_ratio = float(red_mask.mean())

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 60, 160)
    horizontal = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=80, minLineLength=rgb.shape[1] * 0.45, maxLineGap=8)
    line_count = 0 if horizontal is None else len(horizontal)

    elements: List[str] = []
    if white_ratio > 0.45 and line_count >= 2:
        elements.append("疑似聊天 / 转账 / 订单截图（白底、多横线）")
    if red_ratio > 0.004 and white_ratio > 0.35:
        elements.append("疑似红头文件或加盖公章的通缉令 / 通知")
    if qr:
        elements.append("图中含二维码，可能用于引流或收款")
    if face.get("count") and face.get("issues") and not exif.get("camera"):
        elements.append("人脸区域存在合成或过度处理痕迹")
    if not exif.get("camera") and not elements:
        elements.append("缺少相机拍摄信息，来源不明")

    summary = "；".join(elements) if elements else "未发现明显的图文诈骗元素"
    return {"source": "rules", "elements": elements, "summary": summary}


def _llm_content(path: Path, timeout_hint: str = "") -> Dict[str, Any] | None:
    """配置了 OPENAI_API_KEY 时，用视觉模型做图文涉诈识别。"""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        from openai import OpenAI

        with Image.open(path) as raw:
            img = _fit(raw.convert("RGB"))
        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=85)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

        client = OpenAI(
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1") or None,
        )
        prompt = (
            "你是反诈审核员。判断这张图片是否属于涉诈素材（假通缉令、假银行回单、刷单/投资引流、"
            "杀猪盘人设照、AI 合成人脸等）。只输出 JSON："
            '{"elements":["中文短语，最多4条"],"summary":"一句话大白话结论","risk":"low|medium|high"}'
        )
        resp = client.chat.completions.create(
            model=os.getenv("OPENAI_VISION_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini")),
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
            temperature=0.1,
        )
        text = resp.choices[0].message.content or ""
        match = re.search(r"\{[\s\S]*\}", text)
        if not match:
            return None
        import json

        data = json.loads(match.group(0))
        elements = [str(x)[:40] for x in (data.get("elements") or [])][:4]
        return {
            "source": "llm",
            "elements": elements,
            "summary": str(data.get("summary", ""))[:120] or "视觉模型未给出结论",
            "risk_hint": str(data.get("risk", "")).lower(),
        }
    except Exception:
        return None


def _data_sufficiency(width: int, height: int) -> Dict[str, Any]:
    """数据充分性：尺寸过小时 ELA / 人脸指标都不可靠，必须标记而不是给低分。

    典型假阴性：16×16 纯黑 PNG 在旧实现里只有 26 分（低风险），会被读成「安全」。
    """
    reasons: List[str] = []
    if min(int(width or 0), int(height or 0)) < 64:
        reasons.append("图片尺寸过小，无法做可靠的篡改分析")
    return {"level": "insufficient" if reasons else "ok", "reasons": reasons}


def analyze_image(path: str | Path, use_llm: bool = False) -> Dict[str, Any]:
    """执行一次图片取证；任何单步失败都不阻断整体结论。"""
    path = Path(path)
    warnings: List[str] = []

    with Image.open(path) as raw:
        full = raw.convert("RGB")
        img = _fit(full)
    rgb = np.asarray(img)

    exif = _load_exif(img)
    ela = _ela(img)
    face = _face_metrics(rgb)
    qr = _qr_count(np.asarray(full))  # 二维码要在原分辨率上找，缩放会丢模块
    content = _content_rules(rgb, exif, face, qr)

    if use_llm:
        llm = _llm_content(path)
        if llm:
            content = {"source": "llm", "elements": llm["elements"], "summary": llm["summary"]}
        else:
            warnings.append("视觉大模型不可用，已回退到本地图像取证结论")

    # ---- 风险评分：每一项都对应一条可解释的取证要点 ----
    score = 8.0
    points: List[str] = []

    if exif.get("traces"):
        score += 28
        points.append("EXIF / 文本块命中编辑或生成软件：{}".format("、".join(exif["traces"])))
    if not exif.get("camera"):
        score += 12
        points.append("缺少相机厂商与机型信息，不是相机直出")
    if ela["block_ratio"] >= 8:
        score += 22
        points.append(
            "ELA 分块差异达 {:.1f} 倍（最亮块 {:}），存在局部篡改或拼接".format(
                ela["block_ratio"], ela["max_block"]
            )
        )
    elif ela["block_ratio"] >= 5:
        score += 10
        points.append("ELA 分块差异 {:.1f} 倍，局部区域误差偏高，建议放大核对".format(ela["block_ratio"]))

    has_camera = bool(exif.get("camera"))
    if face.get("blur_gap") is not None and face["blur_gap"] < 0.30 and not has_camera:
        score += 14
        points.append("面部清晰度仅为背景的 {:.0%}，且无相机元数据，疑似磨皮 / 换脸融合".format(face["blur_gap"]))
    if face.get("color_shift") is not None and face["color_shift"] > 20:
        score += 8
        points.append("面部与背景色差 {}，肤色过渡不自然".format(face["color_shift"]))
    if face.get("hf_ratio", 1) < 0.18 and not has_camera:
        score += 6
        points.append("高频细节偏少且无相机元数据，可能由生成模型输出或强降噪处理")
    if qr:
        score += 8
        points.append("检测到 {} 个二维码，常见于引流或收款".format(qr))
    if any("红头文件" in e for e in content["elements"]):
        score += 20
        points.append("红头 + 公章的公文版式，是假通缉令 / 假通知的高发形态")
    if any("截图" in e for e in content["elements"]):
        score += 6
        points.append("白底多横线的截图版式，常见于伪造转账与聊天记录")

    if content.get("source") == "llm" and content.get("risk_hint") == "high":
        score = max(score, 62)
    score = float(min(98.0, score))
    verdict = (
        "高风险 · 高度疑似伪造或涉诈素材"
        if score >= 60
        else ("中风险 · 存在可疑痕迹，建议人工复核" if score >= 30 else "低风险 · 未发现明显伪造痕迹")
    )

    if content["source"] == "rules":
        points.append(content["summary"])

    labels = []
    if exif.get("traces"):
        labels.append("软件痕迹")
    if not exif.get("camera"):
        labels.append("无相机元数据")
    if ela["block_ratio"] >= 5:
        labels.append("ELA 异常")
    if qr:
        labels.append("含二维码")
    if any("红头文件" in e for e in content["elements"]):
        labels.append("公文版式")

    if not exif.get("present"):
        warnings.append("图片没有任何 EXIF 信息（社交平台转发、截图或刻意清除都会这样）")

    return {
        "risk_score": round(score, 1),
        "verdict": verdict,
        # 数据充分性由后端判（前端只展示），判据是原图尺寸而不是缩放后的分析图
        "data_sufficiency": _data_sufficiency(full.width, full.height),
        "labels": labels,
        "points": points,
        "warnings": warnings,
        "ela": ela,
        "exif": {
            "present": exif["present"],
            "camera": exif["camera"],
            "software": exif["software"],
            "datetime": exif["datetime"],
            "traces": exif["traces"],
        },
        "face": face,
        "content": content,
        "image": {
            "width": int(img.width),
            "height": int(img.height),
            "preview": _b64_png(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)),
            "size_kb": round(path.stat().st_size / 1024, 1),
        },
    }


def save_shot(data_url: str, out_path: str | Path) -> Path | None:
    """把前端回传的 dataURL 落盘（供测试或二次处理）。"""
    try:
        payload = data_url.split(",", 1)[1]
        out = Path(out_path)
        out.write_bytes(base64.b64decode(payload))
        return out
    except Exception:
        return None
