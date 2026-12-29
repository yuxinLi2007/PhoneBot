# -*- coding: utf-8 -*-
"""PhoneBot S03：原图/矫正图上的 OCR 与目标可视化叠加（不修改原图）。"""
from __future__ import annotations

import cv2
import numpy as np

from .pipeline import ScreenOcrResult
from .target_search import TargetResult

GREEN = (60, 220, 60)     # 识别成功的文字框
RED = (40, 40, 230)       # 最终目标点击准星
YELLOW = (40, 210, 240)   # 低置信度文字框 / 候选
BLUE = (230, 120, 40)     # 屏幕边界 / 文字中心
CYAN = (230, 220, 40)     # 已选可点击区域
WHITE = (245, 245, 245)
GRAY = (150, 150, 150)


def _fit(img: np.ndarray, max_width: int):
    h, w = img.shape[:2]
    if w <= max_width:
        return img, 1.0
    s = max_width / float(w)
    return cv2.resize(img, (max(1, int(round(w * s))), max(1, int(round(h * s)))),
                      interpolation=cv2.INTER_AREA), s


def _put_label(img, text, org, color, scale=0.48):
    x, y = int(org[0]), int(org[1])
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    x0 = max(0, min(img.shape[1] - tw - 6, x))
    y0 = max(th + 4, min(img.shape[0] - 2, y))
    cv2.rectangle(img, (x0, y0 - th - 4), (x0 + tw + 6, y0 + 2), (0, 0, 0), -1)
    cv2.putText(img, text, (x0 + 3, y0 - 1), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


def _draw_crosshair(img, x, y, color=RED, size=28, thickness=3):
    cx, cy = int(round(x)), int(round(y))
    cv2.drawMarker(img, (cx, cy), color, cv2.MARKER_CROSS, size * 2, thickness, cv2.LINE_AA)
    cv2.circle(img, (cx, cy), size // 2, color, 2, cv2.LINE_AA)
    cv2.circle(img, (cx, cy), 2, color, -1, cv2.LINE_AA)


def draw_raw_overlay(image_bgr: np.ndarray, result: ScreenOcrResult,
                     target: TargetResult | None = None, max_width: int = 1280) -> np.ndarray:
    """原始摄像头画面：蓝色屏幕边界、绿色文字框、黄色候选、红色最终点击准星。"""
    vis, s = _fit(image_bgr.copy(), max_width)
    det = result.detection
    if det is not None and det.ok and det.corners is not None:
        q = (np.asarray(det.corners, dtype=np.float32) * s).astype(np.int32)
        cv2.polylines(vis, [q.reshape(-1, 1, 2)], True, BLUE, 3, cv2.LINE_AA)
        corner_names = ("TL", "TR", "BR", "BL")
        for i, (x, y) in enumerate(q):
            cv2.circle(vis, (int(x), int(y)), 5, BLUE, -1, cv2.LINE_AA)
            if i < len(corner_names):
                _put_label(vis, corner_names[i], (x + 7, y - 7), BLUE, 0.42)
        if det.center is not None:
            scx, scy = float(det.center[0]) * s, float(det.center[1]) * s
            cv2.drawMarker(vis, (int(round(scx)), int(round(scy))), BLUE,
                           cv2.MARKER_CROSS, 26, 2, cv2.LINE_AA)
            _put_label(vis, "SCREEN CENTER", (scx + 14, scy - 12), BLUE, 0.42)

    if result.ok:
        for i, ln in enumerate(result.lines):
            pts = (np.asarray(ln.box_camera, dtype=np.float32) * s).astype(np.int32)
            color = GREEN if ln.score >= 0.55 else YELLOW
            cv2.polylines(vis, [pts.reshape(-1, 1, 2)], True, color, 1, cv2.LINE_AA)
            _put_label(vis, f"#{i}", (pts[0][0], pts[0][1] - 1), color, 0.38)

    if target is not None and target.candidates:
        shown = set()
        for c in target.candidates:
            if c.eligible_top_tier and (target.status == "needs_choice" or c is not target.selected):
                pts = (np.asarray(c.text_box_camera, dtype=np.float32) * s).astype(np.int32)
                cv2.polylines(vis, [pts.reshape(-1, 1, 2)], True, YELLOW, 2, cv2.LINE_AA)
                shown.add(c.line_index)
        if target.click_point is not None:
            cx, cy = target.click_point.camera_px
            _draw_crosshair(vis, cx * s, cy * s, RED, 24, 3)
            _put_label(vis, f"TARGET {target.target_type}", (cx * s + 16, cy * s - 16), RED)

    status = "OK" if result.ok else (result.reason_code or "FAILED")
    tag = f"{status}  texts={len(result.lines)}  step={result.timings.get('total_ms', 0):.0f}ms"
    cv2.rectangle(vis, (0, 0), (min(vis.shape[1], 520), 28), (0, 0, 0), -1)
    cv2.putText(vis, tag, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.52, GREEN if result.ok else YELLOW, 1, cv2.LINE_AA)
    return vis


def draw_readable_overlay(result: ScreenOcrResult, target: TargetResult | None = None,
                          min_ocr_score: float = 0.55, max_edge: int = 1000) -> np.ndarray:
    """完整可读矫正图（可能被缩放）：绿色可靠文字、黄色低置信度/候选、红色最终准星。"""
    if result.readable_image is None:
        return np.zeros((120, 360, 3), dtype=np.uint8)
    img = result.readable_image.copy()
    # 先按原坐标绘制，再统一缩放，保证坐标准确
    if result.ok:
        for i, ln in enumerate(result.lines):
            pts = np.asarray(ln.box_rect, dtype=np.float32).astype(np.int32)
            color = GREEN if ln.score >= min_ocr_score else YELLOW
            cv2.polylines(img, [pts.reshape(-1, 1, 2)], True, color, 2, cv2.LINE_AA)
            cx, cy = ln.center_rect
            cv2.circle(img, (int(round(cx)), int(round(cy))), 3, BLUE, -1, cv2.LINE_AA)
            _put_label(img, f"#{i} {ln.score:.2f}", (pts[0][0], pts[0][1] - 3), color, 0.45)

    if target is not None:
        if target.selected is not None and target.selected.click_region_rect is not None:
            x0, y0, x1, y1 = [int(round(v)) for v in target.selected.click_region_rect]
            cv2.rectangle(img, (x0, y0), (x1, y1), CYAN, 2, cv2.LINE_AA)
        for c in target.candidates:
            if target.status == "needs_choice" and c.eligible_top_tier:
                pts = np.asarray(c.text_box_rect, dtype=np.float32).astype(np.int32)
                cv2.polylines(img, [pts.reshape(-1, 1, 2)], True, YELLOW, 3, cv2.LINE_AA)
        if target.click_point is not None:
            cx, cy = target.click_point.rect_px
            _draw_crosshair(img, cx, cy, RED, 30, 4)
            _put_label(img, f"TARGET ({cx:.0f},{cy:.0f})", (cx + 20, cy - 20), RED, 0.55)
        elif target.selected is not None:
            cx, cy = target.selected.text_center.rect_px
            cv2.circle(img, (int(round(cx)), int(round(cy))), 18, YELLOW, 3, cv2.LINE_AA)
            _put_label(img, f"PENDING {target.status}", (cx + 20, cy - 16), YELLOW, 0.5)

    # 缩放到便于网页显示的尺寸
    h, w = img.shape[:2]
    m = max(h, w)
    if m > max_edge:
        sc = max_edge / float(m)
        img = cv2.resize(img, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
    return img


def draw_edge_overlay(result: ScreenOcrResult, max_width: int = 960) -> np.ndarray:
    """S02 边缘图（若检测阶段未生成则返回占位图）。"""
    det = result.detection
    if det is not None and det.debug_edges is not None:
        img, _ = _fit(det.debug_edges.copy(), max_width)
        return img
    return np.zeros((120, 360, 3), dtype=np.uint8)
