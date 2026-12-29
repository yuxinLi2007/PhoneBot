"""PhoneBot S02-B：可视化叠加与图像编码工具（供调试台和批量报告使用）。"""

from __future__ import annotations

import base64

import cv2
import numpy as np

from ..vision.screen_detector import ScreenDetection


GREEN = (60, 220, 60)       # 识别成功的屏幕轮廓
RED = (40, 40, 230)         # 屏幕四个角点
YELLOW = (40, 210, 240)     # 候选区域
BLUE = (230, 120, 40)       # 屏幕中心


def _fit(img: np.ndarray, max_width: int):
    h, w = img.shape[:2]
    if w <= max_width:
        return img, 1.0
    s = max_width / float(w)
    return cv2.resize(img, (int(round(w * s)), int(round(h * s))),
                      interpolation=cv2.INTER_AREA), s


def draw_detection_overlay(image_bgr: np.ndarray, det: ScreenDetection,
                           max_width: int = 960) -> np.ndarray:
    """绘制调试叠加图：候选(黄)、屏幕轮廓(绿)、角点(红)、中心(蓝)。"""
    vis, s = _fit(image_bgr.copy(), max_width)

    if det.ok and det.corners is not None:
        for c in det.candidates[:8]:
            q = (np.asarray(c["quad"], dtype=np.float32) * s).astype(np.int32)
            cv2.polylines(vis, [q.reshape(-1, 1, 2)], True, YELLOW, 1, cv2.LINE_AA)

        q = (det.corners * s).astype(np.int32)
        cv2.polylines(vis, [q.reshape(-1, 1, 2)], True, GREEN, 3, cv2.LINE_AA)

        labels = ["TL", "TR", "BR", "BL"]
        for i, (x, y) in enumerate(q):
            cv2.circle(vis, (int(x), int(y)), 8, RED, 2, cv2.LINE_AA)
            cv2.circle(vis, (int(x), int(y)), 2, RED, -1, cv2.LINE_AA)
            tx = int(x) + 10 if i != 1 else int(x) - 34
            ty = int(y) - 10 if i < 2 else int(y) + 24
            cv2.putText(vis, labels[i], (tx, ty), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6, RED, 2, cv2.LINE_AA)

        cx, cy = det.center
        cx, cy = int(cx * s), int(cy * s)
        cv2.drawMarker(vis, (cx, cy), BLUE, cv2.MARKER_CROSS, 26, 2, cv2.LINE_AA)
        cv2.circle(vis, (cx, cy), 5, BLUE, 1, cv2.LINE_AA)

        tag = f"OK  Q={det.quality:.1f}  {det.elapsed_ms:.0f}ms  aspect={det.aspect:.2f}  tilt={det.tilt_deg:+.1f}deg"
        cv2.rectangle(vis, (0, 0), (min(vis.shape[1], 560), 30), (0, 0, 0), -1)
        cv2.putText(vis, tag, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, GREEN, 1, cv2.LINE_AA)
    else:
        for c in det.candidates[:8]:
            q = (np.asarray(c["quad"], dtype=np.float32) * s).astype(np.int32)
            cv2.polylines(vis, [q.reshape(-1, 1, 2)], True, YELLOW, 1, cv2.LINE_AA)
        tag = f"FAILED  {det.reason_code}  {det.elapsed_ms:.0f}ms"
        cv2.rectangle(vis, (0, 0), (min(vis.shape[1], 560), 30), (0, 0, 0), -1)
        cv2.putText(vis, tag, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (60, 60, 240), 2, cv2.LINE_AA)
    return vis


def draw_edges_image(det: ScreenDetection, max_width: int = 960) -> np.ndarray:
    """边缘检测结果（白线黑底）。"""
    if det.debug_edges is not None:
        edges = det.debug_edges
    else:
        edges = np.zeros((4, 4, 3), dtype=np.uint8)
    vis, _ = _fit(edges.copy(), max_width)
    return vis


def encode_image_data_url(img_bgr: np.ndarray, fmt: str = ".jpg", quality: int = 82) -> str:
    """把 BGR 图编码成 data URL，便于网页直接显示。"""
    if img_bgr is None:
        return ""
    params = []
    if fmt == ".jpg":
        params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
    ok, buf = cv2.imencode(fmt, img_bgr, params)
    if not ok:
        return ""
    mime = "image/jpeg" if fmt == ".jpg" else "image/png"
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def annotate_rectified(img_bgr: np.ndarray, max_edge: int = 640) -> np.ndarray:
    """矫正图缩放（用于预览）。"""
    h, w = img_bgr.shape[:2]
    m = max(h, w)
    if m <= max_edge:
        return img_bgr
    s = max_edge / float(m)
    return cv2.resize(img_bgr, (max(1, int(w * s)), max(1, int(h * s))),
                      interpolation=cv2.INTER_AREA)
