"""生成 4 张图片鉴伪演示样本（正常 / PS 篡改 / AI 人脸 / 假通缉令）。

    python scripts/make_demo_images.py

输出到 ``data/samples/images/`` 并写 ``manifest.json``。
素材来源：``data/samples/01_normal_natural.mp4`` 的真人帧，其余全部用 Pillow 绘制。
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, PngImagePlugin

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "samples" / "images"
SRC_VIDEO = ROOT / "data" / "samples" / "01_normal_natural.mp4"
FONT_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def grab_frame(index: int = 40) -> Image.Image:
    cap = cv2.VideoCapture(str(SRC_VIDEO))
    frame = None
    i = 0
    while True:
        ok, current = cap.read()
        if not ok:
            break
        if i == index:
            frame = current
            break
        i += 1
    cap.release()
    if frame is None:
        raise SystemExit("读取素材帧失败：{}".format(SRC_VIDEO))
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


def vignette(img: Image.Image) -> Image.Image:
    w, h = img.size
    yy, xx = np.mgrid[0:h, 0:w]
    dist = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    mask = np.clip(1.06 - 0.30 * dist, 0.55, 1.0)[..., None]
    arr = np.asarray(img).astype(np.float32) * mask
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


# ---------------------------------------------------------------------------
# 1) 正常实拍照片
# ---------------------------------------------------------------------------


def make_normal() -> dict:
    img = grab_frame(40).resize((760, 428), Image.LANCZOS)
    img = vignette(img)
    img = ImageEnhance.Sharpness(img).enhance(1.25)
    exif = Image.Exif()
    exif[271] = "Canon"
    exif[272] = "EOS 80D"
    exif[305] = ""
    exif[306] = "2026:11:18 16:20:41"
    path = OUT / "01_normal_photo.jpg"
    img.save(path, quality=93, exif=exif)
    return {
        "id": "normal-photo",
        "file": path.name,
        "name": "正常实拍照片",
        "expect": "低风险",
        "desc": "带相机 EXIF 的真人照片（实测 8 分），作为其余三张的对照基线。",
    }


# ---------------------------------------------------------------------------
# 2) PS 篡改的转账截图
# ---------------------------------------------------------------------------


def make_receipt() -> dict:
    w, h = 660, 900
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 120], fill=(238, 240, 244))
    d.text((40, 34), "转账成功", font=font(44), fill=(28, 32, 40))
    d.text((40, 92), "XX 银行 · 手机银行", font=font(20), fill=(110, 118, 130))

    rows = [
        ("收款人", "陈某某"),
        ("收款账号", "6222 0202 0011 8899 356"),
        ("转账金额", "¥ 38,000.00"),
        ("手续费", "¥ 0.00"),
        ("转账时间", "2026-11-30 14:22:08"),
        ("交易流水号", "20261130142208009317"),
    ]
    y = 180
    for label, value in rows:
        d.text((48, y), label, font=font(22), fill=(130, 138, 150))
        d.text((200, y), value, font=font(24), fill=(30, 34, 42))
        d.line([48, y + 44, w - 48, y + 44], fill=(226, 230, 236), width=1)
        y += 70

    d.rectangle([48, y + 20, w - 48, y + 92], outline=(210, 214, 220), width=1)
    d.text((70, y + 38), "电子回单仅供参考，请以银行实际到账为准", font=font(18), fill=(150, 156, 166))

    # 关键一步：把「金额」整块裁下来，微调亮度后粘回去，制造 ELA 热点
    patch = img.crop((190, 300, 470, 348))
    patch = ImageEnhance.Brightness(patch).enhance(1.08)
    img.paste(patch, (196, 302))

    meta = PngImagePlugin.PngInfo()
    meta.add_text("Software", "Adobe Photoshop 24.0 (Windows)")
    meta.add_text("Comment", "edited receipt for client")
    path = OUT / "02_ps_receipt.png"
    img.save(path, pnginfo=meta)
    return {
        "id": "ps-receipt",
        "file": path.name,
        "name": "PS 篡改转账截图",
        "expect": "高风险",
        "desc": "回单金额被裁切粘贴并调亮（实测 76 分），ELA 会亮起，元数据残留 Photoshop。",
    }


# ---------------------------------------------------------------------------
# 3) AI 生成 / 换脸人脸
# ---------------------------------------------------------------------------


def make_ai_face() -> dict:
    img = grab_frame(60).resize((720, 405), Image.LANCZOS)
    arr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
    arr = cv2.bilateralFilter(arr, 15, 90, 90)  # 过度磨皮
    arr = cv2.resize(arr, (360, 203), interpolation=cv2.INTER_AREA)
    arr = cv2.resize(arr, (720, 405), interpolation=cv2.INTER_CUBIC)  # 先降后升，丢失高频
    arr = cv2.detailEnhance(arr, sigma_s=10, sigma_r=0.15)

    # 左右轻微镜像，制造不完全对称的“换脸感”
    half = arr[:, : arr.shape[1] // 2]
    mirrored = cv2.flip(half, 1)
    arr[:, arr.shape[1] // 2 :] = cv2.addWeighted(
        arr[:, arr.shape[1] // 2 :], 0.35, mirrored[:, : arr.shape[1] - half.shape[1]], 0.65, 0
    )

    out = Image.fromarray(cv2.cvtColor(arr, cv2.COLOR_BGR2RGB))
    exif = Image.Exif()
    exif[305] = "Stable Diffusion XL 1.0"
    exif[306] = "2026:11:29 02:14:55"
    path = OUT / "03_ai_face.jpg"
    out.save(path, quality=88, exif=exif)
    return {
        "id": "ai-face",
        "file": path.name,
        "name": "AI 生成 / 换脸人脸",
        "expect": "高风险",
        "desc": "过度磨皮 + 先降后升采样（实测 62 分），高频细节丢失，EXIF 残留 Stable Diffusion。",
    }


# ---------------------------------------------------------------------------
# 4) 假冒公检法通缉令
# ---------------------------------------------------------------------------


def qr_image(text: str, size: int = 150) -> Image.Image:
    try:
        encoder = cv2.QRCodeEncoder_create()
        qr = encoder.encode(text)
        qr = cv2.resize(qr, (size, size), interpolation=cv2.INTER_NEAREST)
        qr = cv2.copyMakeBorder(qr, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=255)
        return Image.fromarray(qr).convert("RGB")
    except Exception:
        return Image.new("RGB", (size, size), "white")


def make_warrant() -> dict:
    w, h = 720, 980
    img = Image.new("RGB", (w, h), (252, 252, 250))
    d = ImageDraw.Draw(img)

    d.rectangle([0, 0, w, 96], fill=(178, 34, 40))
    d.text((40, 26), "中华人民共和国公安部", font=font(34), fill=(255, 255, 255))

    d.text((w // 2 - 110, 128), "通  缉  令", font=font(52), fill=(160, 22, 28))
    d.line([110, 200, w - 110, 200], fill=(178, 34, 40), width=3)

    lines = [
        "犯罪嫌疑人：陈某某，男，1987 年生，身份证号 3xxxxxxxxxxxxxxx。",
        "涉嫌冒用他人身份实施电信网络诈骗，涉案金额特别巨大。",
        "该嫌疑人通过 AI 换脸冒充受害人亲属，诱导转账至所谓安全账户。",
        "现责令其于 3 日内到案接受调查，逾期将依法冻结名下全部资产。",
        "凡提供有效线索者奖励人民币 5 万元，举报电话 400-8123-456。",
        "办案单位：公安部经济犯罪侦查局   承办人：王××",
    ]
    y = 240
    for line in lines:
        d.text((70, y), line, font=font(21), fill=(40, 40, 44))
        y += 58

    # 红色公章
    cx, cy, r = w - 190, 640, 86
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(190, 30, 36), width=4)
    d.ellipse([cx - 26, cy - 26, cx + 26, cy + 26], outline=(190, 30, 36), width=3)
    for angle in range(0, 360, 45):
        rad = np.deg2rad(angle)
        d.line([cx, cy, cx + int(60 * np.cos(rad)), cy + int(60 * np.sin(rad))], fill=(190, 30, 36), width=2)
    d.text((cx - 78, cy + r + 12), "公安部经侦局", font=font(18), fill=(190, 30, 36))

    # 二维码引流
    qr = qr_image("https://fake-police.example/pay?id=8823", 150)
    img.paste(qr, (70, 700))
    d.text((70, 866), "扫码核实身份 / 缴纳保证金", font=font(18), fill=(120, 40, 40))

    path = OUT / "04_fake_warrant.png"
    img.save(path)
    return {
        "id": "fake-warrant",
        "file": path.name,
        "name": "假冒公检法通缉令",
        "expect": "高风险",
        "desc": "红头 + 公章 + 二维码的伪造公文版式（实测 64 分），无相机元数据。",
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    items = [make_normal(), make_receipt(), make_ai_face(), make_warrant()]
    for item in items:
        path = OUT / item["file"]
        item["size_kb"] = round(path.stat().st_size / 1024, 1)
        print("  {:<26} {:>7.1f} KB  {}".format(item["file"], item["size_kb"], item["name"]))

    (OUT / "manifest.json").write_text(
        json.dumps({"count": len(items), "items": items}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n共 {} 张，清单写入 {}".format(len(items), OUT / "manifest.json"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
