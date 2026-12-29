"""PhoneBot S03：本地中文 OCR 引擎封装（RapidOCR 1.4.4 + ONNX Runtime 1.20.1，CPU 推理）。

只负责“把一张 BGR 图变成文字行列表”：文字、置信度、四点检测框（已还原到调用方传入图像的坐标系）。
屏幕检测、透视矫正、镜像翻转、坐标映射分别在 host.vision.screen_detector 与 host.ocr.mapping / pipeline 里。

重要环境约束（docs/DECISIONS.md D-017）：
  onnxruntime 1.32.0 在本机 import 时直接崩溃（0xC0000005），必须锁定 onnxruntime==1.20.1。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

MODEL_FILES = ("ch_PP-OCRv4_det_infer.onnx", "ch_PP-OCRv4_rec_infer.onnx", "ch_ppocr_mobile_v2.0_cls_infer.onnx")


@dataclass
class OcrConfig:
    """RapidOCR 参数（与 config.yaml 同名，经 RapidOCR(**kwargs) 覆盖）。"""

    det_limit_side_len: int = 960      # 检测模型输入短边下限；736 是默认值，实测 960 命中更多
    det_limit_type: str = "min"
    det_box_thresh: float = 0.5
    det_unclip_ratio: float = 1.6
    rec_batch_num: int = 16
    text_score: float = 0.3            # 保留 0.3 以上的低置信度行，供 S03-B “低置信度拒绝”判断
    auto_orient_landscape: bool = True  # 矫正图为横向（横屏手机）时，自动尝试 0/±90° 取置信度最高者

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class OcrLine:
    text: str
    score: float
    box: list            # 4 个 [x, y]，已还原到调用方图像坐标（顺时针，第 0 点为左上）
    center: tuple        # (x, y)

    def to_json(self) -> dict:
        return {
            "text": self.text,
            "score": round(float(self.score), 4),
            "box": [[round(float(x), 2), round(float(y), 2)] for x, y in self.box],
            "center": [round(float(self.center[0]), 2), round(float(self.center[1]), 2)],
        }


@dataclass
class OcrResult:
    ok: bool
    reason_code: str = ""
    reason_text: str = ""
    lines: list = field(default_factory=list)
    rotation_deg: int = 0          # 送入 OCR 前对输入图做的旋转角度（逆时针为正）：0 / 90 / -90
    elapsed_ms: float = 0.0        # 识别墙钟耗时（含方向尝试）
    det_ms: float = 0.0
    cls_ms: float = 0.0
    rec_ms: float = 0.0
    input_size: Optional[tuple] = None
    n_raw: int = 0                 # 引擎返回的原始行数
    config: dict = field(default_factory=dict)

    @property
    def texts(self) -> list:
        return [l.text for l in self.lines]

    def to_json(self) -> dict:
        return {
            "ok": self.ok,
            "reason_code": self.reason_code,
            "reason_text": self.reason_text,
            "text_count": len(self.lines),
            "n_raw": self.n_raw,
            "rotation_deg": self.rotation_deg,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "det_ms": round(self.det_ms, 1),
            "cls_ms": round(self.cls_ms, 1),
            "rec_ms": round(self.rec_ms, 1),
            "input_size": list(self.input_size) if self.input_size else None,
            "lines": [l.to_json() for l in self.lines],
            "config": self.config,
        }


# ---------------------------------------------------------------------------
# 引擎（懒加载单例）
# ---------------------------------------------------------------------------

_ENGINE_CACHE: dict = {}
_ENGINE_LOCK = threading.Lock()


def _engine_key(cfg: OcrConfig) -> tuple:
    return (int(cfg.det_limit_side_len), str(cfg.det_limit_type), float(cfg.det_box_thresh),
            float(cfg.det_unclip_ratio), int(cfg.rec_batch_num), float(cfg.text_score))


def get_engine(cfg: Optional[OcrConfig] = None):
    """创建或复用 RapidOCR 引擎（进程内按参数缓存）。"""
    cfg = cfg or OcrConfig()
    key = _engine_key(cfg)
    with _ENGINE_LOCK:
        if key not in _ENGINE_CACHE:
            from rapidocr_onnxruntime import RapidOCR  # 延迟导入：避免仅做坐标测试时加载 ONNX
            _ENGINE_CACHE[key] = RapidOCR(
                det_limit_side_len=cfg.det_limit_side_len,
                det_limit_type=cfg.det_limit_type,
                det_box_thresh=cfg.det_box_thresh,
                det_unclip_ratio=cfg.det_unclip_ratio,
                rec_batch_num=cfg.rec_batch_num,
                text_score=cfg.text_score,
            )
        return _ENGINE_CACHE[key]


def engine_loaded() -> bool:
    return len(_ENGINE_CACHE) > 0


def clear_engine() -> None:
    with _ENGINE_LOCK:
        _ENGINE_CACHE.clear()


def process_memory_mb() -> dict:
    """当前进程内存占用（Windows，仅用于报告记录）。"""
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _PMC(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        c = _PMC()
        c.cb = ctypes.sizeof(c)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wt.HANDLE
        h = kernel32.GetCurrentProcess()
        try:
            fn = kernel32.K32GetProcessMemoryInfo
        except AttributeError:
            fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wt.HANDLE, ctypes.POINTER(_PMC), wt.DWORD]
        fn.restype = wt.BOOL
        if not fn(h, ctypes.byref(c), c.cb):
            return {}
        return {"working_set_mb": round(c.WorkingSetSize / 1048576.0, 1),
                "peak_working_set_mb": round(c.PeakWorkingSetSize / 1048576.0, 1)}
    except Exception:  # noqa: BLE001 - 非 Windows 环境直接跳过
        return {}


def runtime_info() -> dict:
    """OCR 运行时与模型文件信息（写报告用，不含任何隐私）。"""
    info = {"python": sys.version.split()[0], "onnxruntime": None, "providers": [],
            "rapidocr": None, "models": [], "model_total_bytes": 0, "error": ""}
    try:
        import onnxruntime as ort
        info["onnxruntime"] = ort.__version__
        info["providers"] = list(ort.get_available_providers())
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"onnxruntime 导入失败: {exc!r}"
    try:
        import rapidocr_onnxruntime as ro
        try:
            from importlib.metadata import version as _pkg_version
            info["rapidocr"] = _pkg_version("rapidocr-onnxruntime")
        except Exception:  # noqa: BLE001
            info["rapidocr"] = getattr(ro, "__version__", "")
        pkg_dir = os.path.dirname(os.path.abspath(ro.__file__))
        for name in MODEL_FILES:
            path = os.path.join(pkg_dir, "models", name)
            size = os.path.getsize(path) if os.path.isfile(path) else None
            info["models"].append({"name": name, "bytes": size,
                                   "mb": round(size / 1048576.0, 2) if size else None})
            if size:
                info["model_total_bytes"] += size
    except Exception as exc:  # noqa: BLE001
        info["error"] = (info["error"] + "; " if info["error"] else "") + f"rapidocr 导入失败: {exc!r}"
    return info


# ---------------------------------------------------------------------------
# 旋转与坐标还原
# ---------------------------------------------------------------------------

def rotate_image(img: np.ndarray, deg: int) -> np.ndarray:
    """deg ∈ {0, 90, -90}：90 = 逆时针，-90 = 顺时针（与 np.rot90 一致）。"""
    if deg == 0:
        return img
    k = 1 if deg == 90 else -1
    return np.ascontiguousarray(np.rot90(img, k))


def unrotate_point(x: float, y: float, deg: int, orig_w: int, orig_h: int) -> tuple:
    """把旋转后图像里的点 (x, y) 还原到旋转前图像坐标。"""
    if deg == 90:      # 原图 -> 逆时针 90°
        return (orig_w - 1 - y, x)
    if deg == -90:     # 原图 -> 顺时针 90°
        return (y, orig_h - 1 - x)
    return (x, y)


def order_box(points) -> list:
    """把 4 个角点按顺时针排列，并从最靠近左上角的点开始。"""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    c = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    order = np.argsort(ang)
    pts = pts[order]
    start = int(np.argmin(pts[:, 0] + pts[:, 1]))
    pts = np.roll(pts, -start, axis=0)
    return [[float(p[0]), float(p[1])] for p in pts]


def _parse_result(res, deg: int, orig_w: int, orig_h: int) -> list:
    lines = []
    if not res:
        return lines
    for item in res:
        try:
            box, text, score = item[0], item[1], float(item[2])
        except Exception:  # noqa: BLE001
            continue
        text = str(text).strip()
        if not text:
            continue
        pts = [unrotate_point(float(p[0]), float(p[1]), deg, orig_w, orig_h) for p in box]
        pts = order_box(pts)
        cx = float(np.mean([p[0] for p in pts]))
        cy = float(np.mean([p[1] for p in pts]))
        lines.append(OcrLine(text=text, score=score, box=pts, center=(cx, cy)))
    # 从上到下、从左到右排序，便于阅读和日志对照
    lines.sort(key=lambda l: (round(l.center[1] / 12.0), l.center[0]))
    return lines


def _ensure_bgr(img) -> Optional[np.ndarray]:
    if img is None or not hasattr(img, "size") or img.size == 0:
        return None
    if img.dtype != np.uint8:
        img = np.clip(img, 0, 255).astype(np.uint8)
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.ndim == 3 and img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    if img.ndim == 3 and img.shape[2] >= 3:
        return img[:, :, :3]
    return None


def recognize(img_bgr: np.ndarray, cfg: Optional[OcrConfig] = None) -> OcrResult:
    """识别一张图里的全部文字行。不修改输入图，不写磁盘。"""
    cfg = cfg or OcrConfig()
    t0 = time.perf_counter()
    img = _ensure_bgr(img_bgr)
    if img is None:
        return OcrResult(ok=False, reason_code="INVALID_IMAGE", reason_text="OCR 输入图像无效",
                         elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())
    h, w = img.shape[:2]
    degrees = [0]
    if cfg.auto_orient_landscape and w > h:
        degrees = [0, 90, -90]

    best = None   # (score_key, deg)
    results = {}
    for deg in degrees:
        rot = rotate_image(img, deg)
        try:
            engine = get_engine(cfg)
            res, elapse = engine(rot)
        except Exception as exc:  # noqa: BLE001
            return OcrResult(ok=False, reason_code="ENGINE_ERROR", reason_text=f"OCR 引擎异常: {exc!r}",
                             elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                             input_size=(w, h), config=cfg.to_dict())
        lines = _parse_result(res, deg, w, h)
        el = list(elapse) if elapse else []
        det_ms = float(el[0]) * 1000.0 if len(el) > 0 else 0.0
        cls_ms = float(el[1]) * 1000.0 if len(el) > 1 else 0.0
        rec_ms = float(el[2]) * 1000.0 if len(el) > 2 else 0.0
        n_raw = len(res) if res else 0
        results[deg] = (lines, det_ms, cls_ms, rec_ms, n_raw)
        key = (sum(l.score for l in lines), len(lines))
        if best is None or key > best[0]:
            best = (key, deg)

    deg = best[1]
    lines, det_ms, cls_ms, rec_ms, n_raw = results[deg]
    elapsed = (time.perf_counter() - t0) * 1000.0
    ok = len(lines) > 0
    return OcrResult(
        ok=ok,
        reason_code="" if ok else "NO_TEXT",
        reason_text="" if ok else "未在图像中识别到任何文字",
        lines=lines,
        rotation_deg=deg,
        elapsed_ms=elapsed,
        det_ms=det_ms,
        cls_ms=cls_ms,
        rec_ms=rec_ms,
        input_size=(w, h),
        n_raw=n_raw,
        config=cfg.to_dict(),
    )


def warmup(cfg: Optional[OcrConfig] = None) -> float:
    """预热：把 3 个 ONNX 模型加载进内存，返回耗时（秒）。"""
    t0 = time.perf_counter()
    get_engine(cfg)
    return time.perf_counter() - t0


def warmup_inference(cfg: Optional[OcrConfig] = None) -> float:
    """完整预热（加载模型并做一次丢弃的推理），返回耗时毫秒。

    只调用 warmup() 不会触发 ONNX 首次推理；批量计时前应调用本函数，避免把首次
    推理的初始化开销混进正式样本。预热结果不参与任何准确率或耗时统计。
    """
    from dataclasses import replace

    cfg = cfg or OcrConfig()
    t0 = time.perf_counter()
    get_engine(cfg)
    dummy = np.full((480, 320, 3), 255, dtype=np.uint8)
    cv2.putText(dummy, "WARMUP 2026", (18, 250), cv2.FONT_HERSHEY_SIMPLEX,
                0.8, (0, 0, 0), 2, cv2.LINE_AA)
    recognize(dummy, replace(cfg, auto_orient_landscape=False))
    return (time.perf_counter() - t0) * 1000.0
