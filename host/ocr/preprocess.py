"""PhoneBot S03：送 OCR 之前的图像准备（尺寸保护 + 可选增强）。

实测结论（docs/DECISIONS.md D-018）：
  在 6 张真实照片（B03~B08）上比较了 6 种预处理：原图、检测分辨率 1100、放大 1.5 倍、
  放大 2 倍、CLAHE、锐化。CLAHE 与锐化会让命中数下降（45 -> 41/44），放大 1.5/2 倍更慢且没有提升；
  真正有效的是把检测模型的短边下限 det_limit_side_len 从 736 提到 960（45 -> 47 命中 / 69）。
  因此默认只做“规范化 + 尺寸保护”，增强算子保留为可选项，默认关闭，不虚报收益。
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class PreprocessConfig:
    min_short_side: int = 480     # 短边小于该值时等比放大（保证文字像素高度）
    max_short_side: int = 1280    # 短边大于该值时等比缩小（避免无谓耗时）
    clahe: bool = False           # 可选：LAB 的 L 通道 CLAHE；实测无提升，默认关
    clahe_clip: float = 2.0
    sharpen: bool = False         # 可选：USM 锐化；实测无提升，默认关
    sharpen_amount: float = 0.6

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _ensure_bgr(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return img[:, :, :3]


def prepare_for_ocr(img_bgr: np.ndarray, cfg: PreprocessConfig | None = None):
    """返回 (处理后的 BGR 图, 处理记录 dict)。不修改输入图。"""
    cfg = cfg or PreprocessConfig()
    info = {"ops": [], "input_size": None, "output_size": None, "scale": 1.0,
            "mean_brightness": None, "enhanced": False}
    if img_bgr is None or img_bgr.size == 0:
        return None, info
    img = _ensure_bgr(img_bgr)
    h, w = img.shape[:2]
    info["input_size"] = [int(w), int(h)]
    info["mean_brightness"] = round(float(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).mean()), 1)

    short = min(h, w)
    scale = 1.0
    if short < cfg.min_short_side:
        scale = cfg.min_short_side / float(short)
        info["ops"].append(f"upscale_x{scale:.2f}")
    elif short > cfg.max_short_side:
        scale = cfg.max_short_side / float(short)
        info["ops"].append(f"downscale_x{scale:.2f}")
    if abs(scale - 1.0) > 1e-3:
        interp = cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA
        img = cv2.resize(img, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                         interpolation=interp)
    info["scale"] = round(scale, 4)

    if cfg.clahe:
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        l2 = cv2.createCLAHE(clipLimit=cfg.clahe_clip, tileGridSize=(8, 8)).apply(l)
        img = cv2.cvtColor(cv2.merge([l2, a, b]), cv2.COLOR_LAB2BGR)
        info["ops"].append("clahe")
        info["enhanced"] = True
    if cfg.sharpen:
        blur = cv2.GaussianBlur(img, (0, 0), 1.2)
        img = cv2.addWeighted(img, 1.0 + cfg.sharpen_amount, blur, -cfg.sharpen_amount, 0)
        info["ops"].append("unsharp")
        info["enhanced"] = True

    if not info["ops"]:
        info["ops"].append("none(尺寸合适，未做增强)")
    h2, w2 = img.shape[:2]
    info["output_size"] = [int(w2), int(h2)]
    return img, info
