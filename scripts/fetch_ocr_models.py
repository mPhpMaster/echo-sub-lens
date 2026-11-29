# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Mohammad Al-Safadi
"""Downloads the Korean reading model for manga and comics (13 MB, Apache-2.0) into echosub_lens/assets/ocr.

The models for Latin letters, Japanese and Chinese come with the rapidocr package; the Korean one does not.
scripts\\build.ps1 runs this, so the installed Lens never downloads it. Run it once when working from source.
"""
import hashlib
import os
import sys

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "korean_PP-OCRv5_rec_mobile.onnx"
URL = f"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/{NAME}"
SHA256 = "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b"
TARGET = os.path.join(ROOT, "echosub_lens", "assets", "ocr", NAME)


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    if os.path.isfile(TARGET) and digest(TARGET) == SHA256:
        print(f"{NAME} is already there")
        return 0
    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    print(f"Downloading {NAME}...")
    response = requests.get(URL, timeout=120)
    response.raise_for_status()
    found = hashlib.sha256(response.content).hexdigest()
    if found != SHA256:
        print(f"The download is not the expected file (SHA-256 {found})", file=sys.stderr)
        return 1
    with open(TARGET, "wb") as f:
        f.write(response.content)
    print(f"Saved {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
