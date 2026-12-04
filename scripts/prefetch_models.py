"""构建期预下载 MediaPipe 模型，消除首次鉴伪的 85 秒冷启动。

在 Dockerfile 中于切换非 root 用户之前执行，下载完成后统一 chown 给 uid 10001。
模型文件不进 Git（见 .gitignore），但会随镜像分发，因此首次请求即可命中本地文件。
"""

from __future__ import annotations

import sys
import time

from modules.vision.mediapipe_check import (
    FACE_MODEL_BYTES,
    FACE_MODEL_NAME,
    FACE_MODEL_URL,
    HAND_MODEL_BYTES,
    HAND_MODEL_NAME,
    HAND_MODEL_URL,
    MODEL_DIR,
    ensure_model,
)

TARGETS = [
    ("face", FACE_MODEL_NAME, FACE_MODEL_URL, FACE_MODEL_BYTES),
    ("hand", HAND_MODEL_NAME, HAND_MODEL_URL, HAND_MODEL_BYTES),
]


def main() -> int:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for label, name, url, size in TARGETS:
        for attempt in range(1, 4):
            try:
                path = ensure_model(name, url, size)
                print("[prefetch] {} ok -> {} ({} bytes)".format(label, path, path.stat().st_size))
                break
            except Exception as exc:
                print("[prefetch] {} attempt {} failed: {}".format(label, attempt, exc), file=sys.stderr)
                if attempt == 3:
                    print("[prefetch] 模型预下载失败，构建终止（否则运行期会反复重试）", file=sys.stderr)
                    return 1
                time.sleep(3 * attempt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
