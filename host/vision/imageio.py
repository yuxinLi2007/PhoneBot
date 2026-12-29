"""支持中文路径的 OpenCV 读写工具。只读取原始文件，不覆盖原始照片。"""
from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np


def imread_any(path) -> np.ndarray | None:
    """读取任意路径（含中文）的图片为 BGR 数组；失败返回 None。"""
    p = Path(path)
    if not p.exists():
        return None
    data = np.fromfile(str(p), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def imwrite_any(path, image, params=None) -> bool:
    """把图片写到任意路径（含中文）；不会覆盖被保护的原图目录之外的文件由调用方负责。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower() or ".png"
    ok, buf = cv2.imencode(ext, image, params or [])
    if not ok:
        return False
    buf.tofile(str(p))
    return True
