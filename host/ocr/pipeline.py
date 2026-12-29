# -*- coding: utf-8 -*-
"""PhoneBot S03：从原始实拍到 OCR 结果与三套坐标的完整流水线。

流程：读取图片 -> S02-B 屏幕检测/透视矫正 -> 水平翻转为“可读矫正图”
      -> 尺寸保护 -> RapidOCR 识别 -> 每个文字框映射为 rect / camera / screen_norm 三套坐标。

本模块只做离线或“已取得图片”后的处理，不直接切换 Wi-Fi；摄像头取图在 camera_client.py。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..vision.imageio import imread_any
from ..vision.screen_detector import DetectConfig, ScreenDetection, detect_screen
from .mapping import ReadableScreenMapping, TargetPoint
from .ocr_engine import OcrConfig, OcrLine, engine_loaded, recognize
from .preprocess import PreprocessConfig, prepare_for_ocr


@dataclass
class PipelineConfig:
    detector: DetectConfig = field(default_factory=DetectConfig)
    preprocess: PreprocessConfig = field(default_factory=PreprocessConfig)
    ocr: OcrConfig = field(default_factory=OcrConfig)
    flip_horizontal: bool = True       # eye_wifi 摄像头输出左右镜像（D-016），OCR 前必须翻转
    keep_candidates: bool = True       # 调试界面需要候选框；批处理可关闭以省内存
    want_edges: bool = True            # 调试界面需要边缘图

    def to_dict(self) -> dict:
        return {
            "flip_horizontal": self.flip_horizontal,
            "preprocess": self.preprocess.to_dict(),
            "ocr": self.ocr.to_dict(),
            "detector": {"work_width": self.detector.work_width,
                         "min_area_ratio": self.detector.min_area_ratio,
                         "aspect_min": self.detector.aspect_min,
                         "aspect_max": self.detector.aspect_max,
                         "min_score": self.detector.min_score},
        }


@dataclass
class ScreenTextLine:
    """一行 OCR 文字及其三套坐标。"""

    text: str
    score: float
    box_rect: list                 # 4 点，可读矫正图（已水平翻转）像素坐标
    center_rect: tuple
    box_camera: list               # 4 点，原始摄像头图像素坐标
    box_screen_norm: list          # 4 点，屏幕归一化坐标
    point: TargetPoint             # 中心点三套坐标

    def to_json(self) -> dict:
        return {
            "text": self.text,
            "score": round(float(self.score), 4),
            "box_rect": [[round(float(x), 2), round(float(y), 2)] for x, y in self.box_rect],
            "center_rect": [round(float(self.center_rect[0]), 2), round(float(self.center_rect[1]), 2)],
            "box_camera": [[round(float(x), 2), round(float(y), 2)] for x, y in self.box_camera],
            "box_screen_norm": [[round(float(u), 5), round(float(v), 5)] for u, v in self.box_screen_norm],
            "camera_px": [round(float(self.point.camera_px[0]), 2), round(float(self.point.camera_px[1]), 2)],
            "screen_norm": [round(float(self.point.screen_norm[0]), 5), round(float(self.point.screen_norm[1]), 5)],
        }


@dataclass
class ScreenOcrResult:
    ok: bool
    reason_code: str = ""
    reason_text: str = ""
    source: str = ""
    image_size: Optional[tuple] = None
    detection: Optional[ScreenDetection] = None
    mapping: Optional[ReadableScreenMapping] = None
    rectified_raw: Optional[np.ndarray] = None       # S02 原始矫正图（文字左右反）
    readable_image: Optional[np.ndarray] = None      # OCR 实际使用的可读矫正图（未缩放前）
    ocr_input_image: Optional[np.ndarray] = None     # 尺寸保护后的图（可能被缩放）
    lines: list = field(default_factory=list)        # list[ScreenTextLine]
    rotation_deg: int = 0
    preprocess_info: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)
    config: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    engine_warm: bool = False

    @property
    def texts(self) -> list:
        return [l.text for l in self.lines]

    def screen_summary(self) -> Optional[dict]:
        d = self.detection
        if d is None:
            return None
        return {
            "ok": bool(d.ok),
            "reason_code": d.reason_code,
            "reason_text": d.reason_text,
            "quality": round(float(d.quality), 2),
            "quality_level": d.quality_level,
            "elapsed_ms": round(float(d.elapsed_ms), 1),
            "corners": d.corners_list(),
            "center": None if d.center is None else [round(float(c), 2) for c in d.center],
            "tilt_deg": round(float(d.tilt_deg), 3),
            "aspect": round(float(d.aspect), 4),
            "area_ratio": round(float(d.area_ratio), 4),
            "rectified_size": None if d.rectified_size is None else list(d.rectified_size),
        }

    def to_json(self, include_lines: bool = True) -> dict:
        out = {
            "ok": bool(self.ok),
            "reason_code": self.reason_code,
            "reason_text": self.reason_text,
            "source": self.source,
            "image_size": list(self.image_size) if self.image_size else None,
            "screen": self.screen_summary(),
            "mapping": None if self.mapping is None else self.mapping.info(),
            "rotation_deg": int(self.rotation_deg),
            "preprocess": self.preprocess_info,
            "timings_ms": {k: round(float(v), 2) for k, v in self.timings.items()},
            "config": self.config,
            "warnings": list(self.warnings),
            "engine_warm": bool(self.engine_warm),
            "text_count": len(self.lines),
        }
        if include_lines:
            out["lines"] = [l.to_json() for l in self.lines]
        return out


def _make_text_line(ol: OcrLine, mapping: ReadableScreenMapping) -> ScreenTextLine:
    box_rect = [[float(p[0]), float(p[1])] for p in ol.box]
    center_rect = (float(ol.center[0]), float(ol.center[1]))
    point = mapping.make_point(*center_rect)
    box_camera = []
    box_norm = []
    for x, y in box_rect:
        cx, cy = mapping.rect_to_camera(x, y)
        u, v = mapping.rect_to_norm(x, y)
        box_camera.append((cx, cy))
        box_norm.append((u, v))
    return ScreenTextLine(
        text=ol.text, score=float(ol.score), box_rect=box_rect,
        center_rect=center_rect, box_camera=box_camera,
        box_screen_norm=box_norm, point=point,
    )


def process_image(image_bgr: Optional[np.ndarray], cfg: Optional[PipelineConfig] = None,
                  source: str = "", load_ms: float = 0.0) -> ScreenOcrResult:
    """处理一张已经解码的 BGR 图（只读，不改原图；所有返回图都是新数组）。"""
    cfg = cfg or PipelineConfig()
    t_total = time.perf_counter()
    timings = {"load_ms": float(load_ms), "detect_ms": 0.0, "preprocess_ms": 0.0,
               "ocr_ms": 0.0, "total_ms": 0.0}
    if image_bgr is None or not hasattr(image_bgr, "size") or image_bgr.size == 0:
        timings["total_ms"] = (time.perf_counter() - t_total) * 1000.0 + load_ms
        return ScreenOcrResult(ok=False, reason_code="IMAGE_LOAD_FAILED",
                               reason_text="图片为空或无法解码", source=source,
                               timings=timings, config=cfg.to_dict())
    h, w = image_bgr.shape[:2]
    img = image_bgr if image_bgr.ndim == 3 and image_bgr.shape[2] == 3 else cv2.cvtColor(image_bgr, cv2.COLOR_GRAY2BGR)

    det = detect_screen(img, cfg=cfg.detector, want_rectified=True,
                        keep_candidates=cfg.keep_candidates, want_debug=cfg.want_edges)
    timings["detect_ms"] = float(det.elapsed_ms)
    if not det.ok or det.rectified is None or det.corners is None or det.homography is None:
        timings["total_ms"] = (time.perf_counter() - t_total) * 1000.0 + load_ms
        return ScreenOcrResult(ok=False, reason_code="SCREEN_DETECT_FAILED",
                               reason_text=f"手机屏幕检测失败：{det.reason_code} {det.reason_text}".strip(),
                               source=source, image_size=(w, h), detection=det,
                               timings=timings, config=cfg.to_dict(),
                               warnings=[f"s02_reason_code={det.reason_code}"])

    mapping = ReadableScreenMapping.from_detection(det, flip_horizontal=cfg.flip_horizontal)
    raw_rect = det.rectified.copy()
    readable = cv2.flip(raw_rect, 1) if cfg.flip_horizontal else raw_rect.copy()

    t_pre = time.perf_counter()
    ocr_input, prep_info = prepare_for_ocr(readable, cfg.preprocess)
    timings["preprocess_ms"] = (time.perf_counter() - t_pre) * 1000.0
    if ocr_input is None:
        timings["total_ms"] = (time.perf_counter() - t_total) * 1000.0 + load_ms
        return ScreenOcrResult(ok=False, reason_code="PREPROCESS_FAILED", reason_text="OCR 预处理失败",
                               source=source, image_size=(w, h), detection=det, mapping=mapping,
                               rectified_raw=raw_rect, readable_image=readable,
                               preprocess_info=prep_info, timings=timings, config=cfg.to_dict())

    was_warm = engine_loaded()
    ocr = recognize(ocr_input, cfg.ocr)
    timings["ocr_ms"] = float(ocr.elapsed_ms)
    warnings = []
    if ocr.rotation_deg != 0:
        warnings.append(f"检测到横向/旋转文字：OCR 自动采用 {ocr.rotation_deg:+d}° 旋转，耗时包含方向尝试")
    if not cfg.flip_horizontal:
        warnings.append("未执行水平翻转：仅适用于非镜像图源")
    if prep_info.get("ops") and prep_info["ops"][0] != "none(尺寸合适，未做增强)":
        warnings.append("预处理操作: " + ", ".join(prep_info["ops"]))
    if not was_warm:
        warnings.append("本次包含 OCR 模型首次加载（冷启动），耗时会高于预热后")

    lines = [_make_text_line(ol, mapping) for ol in ocr.lines] if ocr.ok else []
    timings["total_ms"] = (time.perf_counter() - t_total) * 1000.0 + load_ms

    if not ocr.ok:
        code = ocr.reason_code or "OCR_FAILED"
        text = ocr.reason_text or "OCR 识别失败"
    elif not lines:
        code, text = "NO_TEXT", "未识别到文字"
    else:
        code, text = "", ""

    return ScreenOcrResult(
        ok=bool(ocr.ok and lines), reason_code=code, reason_text=text,
        source=source, image_size=(w, h), detection=det, mapping=mapping,
        rectified_raw=raw_rect, readable_image=readable, ocr_input_image=ocr_input,
        lines=lines, rotation_deg=int(ocr.rotation_deg), preprocess_info=prep_info,
        timings=timings, config=cfg.to_dict(), warnings=warnings, engine_warm=was_warm,
    )


def process_path(path, cfg: Optional[PipelineConfig] = None) -> ScreenOcrResult:
    """读取本地图片（支持中文路径）并跑完整流程；不修改、不覆盖原始文件。"""
    p = Path(path)
    t0 = time.perf_counter()
    img = imread_any(p)
    load_ms = (time.perf_counter() - t0) * 1000.0
    if img is None:
        cfg = cfg or PipelineConfig()
        return ScreenOcrResult(ok=False, reason_code="IMAGE_LOAD_FAILED",
                               reason_text=f"无法读取或解码图片：{p.name}", source=p.name,
                               timings={"load_ms": round(load_ms, 2), "detect_ms": 0.0,
                                        "preprocess_ms": 0.0, "ocr_ms": 0.0, "total_ms": round(load_ms, 2)},
                               config=cfg.to_dict())
    return process_image(img, cfg=cfg, source=p.name, load_ms=load_ms)


def decode_image_bytes(data: bytes) -> Optional[np.ndarray]:
    """从 JPEG/PNG 字节解码为 BGR（不落盘）。"""
    if not data:
        return None
    arr = np.frombuffer(data, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)
