# -*- coding: utf-8 -*-
"""PhoneBot S03：可视化调试台（本机 127.0.0.1 小网页，不是公网服务）。

给没有编程基础的使用者一个“点按钮就能看结果”的本地界面，七个区域：
  ① 原始摄像头画面（屏幕边界/文字框/目标准星）
  ② 透视矫正后的手机屏幕（可读方向）
  ③ 边缘检测结果
  ④ 目标搜索输入框
  ⑤ 目标定位结果（三套坐标）
  ⑥ 性能统计
  ⑦ OCR 识别结果列表 + 运行日志
按钮：选择本地图片 / 获取摄像头图片（高清原图或预览）/ 开始识别 / 搜索目标 /
      显示识别框 / 清除目标 / 保存调试结果 / 停止任务

启动（在仓库根目录下）：
    .venv\\Scripts\\python.exe -m host.ui.s03_debug --open
或者双击 tools\\s03_debug.bat（一键启动并自动打开浏览器）。

边界：
- 只监听 127.0.0.1（本机），不对外网开放；不上传任何照片、不保存 Wi-Fi 密码。
- 本地图片只在内存中处理，不覆盖原始文件；“保存调试结果”写到 logs\\s03_debug\\ 的新目录。
- 只在点击“获取摄像头图片”时才访问局域网开发板；不切换电脑 Wi-Fi，不修改固件。
- 同一时间只跑一个 OCR 任务（模型推理不可重入，也避免把 CPU 跑满）。
"""
from __future__ import annotations

import argparse
import base64
import json
import queue
import sys
import threading
import time
import traceback
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.ocr.camera_client import CameraClient  # noqa: E402
from host.ocr.ocr_engine import process_memory_mb, runtime_info, warmup_inference  # noqa: E402
from host.ocr.pipeline import PipelineConfig, ScreenOcrResult, decode_image_bytes, process_image  # noqa: E402
from host.ocr.target_search import MatchConfig, TargetResult, search_target  # noqa: E402
from host.ocr.visualize import draw_edge_overlay, draw_raw_overlay, draw_readable_overlay  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_TRIES = 20
MAX_UPLOAD_BYTES = 30 * 1024 * 1024
PAGE_FILE = Path(__file__).with_name("s03_debug_page.html")
SAVE_ROOT = ROOT / "logs" / "s03_debug"

TYPE_CN = {
    "list_row_estimate": "列表整行（估计）",
    "button_row_estimate": "按钮行（估计）",
    "app_icon_estimate": "桌面图标（估计）",
    "heading": "页面标题（通常不可点）",
    "ocr_text_center": "仅文字中心",
}


class _Cancelled(Exception):
    """内部异常：任务已被“停止任务”取消，结果丢弃。"""


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _fit_long_edge(img: np.ndarray, max_edge: int) -> np.ndarray:
    h, w = img.shape[:2]
    m = max(h, w)
    if m <= max_edge:
        return img
    s = max_edge / float(m)
    return cv2.resize(img, (max(1, int(round(w * s))), max(1, int(round(h * s)))),
                      interpolation=cv2.INTER_AREA)


def _jpeg_data_url(img, quality: int = 82) -> str:
    if img is None or not hasattr(img, "size") or img.size == 0:
        return ""
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def _safe_stem(name: str) -> str:
    """把文件名变成只含字母数字下划线的短词，防止路径穿越。"""
    base = Path(str(name or "image")).name
    stem = Path(base).stem or "image"
    keep = "".join(ch for ch in stem if (ch.isalnum() or ch in "-_"))[:40]
    return keep or "image"


def _pts(p, nd: int = 1) -> str:
    return f"({float(p[0]):.{nd}f}, {float(p[1]):.{nd}f})"


# --------------------------------------------------------------------------- #
# 状态 + 单个后台工作线程
# --------------------------------------------------------------------------- #
class DebugState:
    def __init__(self, pipeline_cfg: PipelineConfig, match_cfg: MatchConfig,
                 camera: CameraClient, base_url: str):
        self._lock = threading.RLock()
        self._queue: "queue.Queue[Optional[dict]]" = queue.Queue()
        self._job_seq = 0
        self.job: Optional[dict] = None
        self.version = 0
        self.images_version = 0
        self.image: Optional[np.ndarray] = None
        self.image_meta: Optional[dict] = None
        self.result: Optional[ScreenOcrResult] = None
        self.target: Optional[TargetResult] = None
        self.query = ""
        self.log: "deque[dict]" = deque(maxlen=300)
        self._overlays: dict = {}
        self._data_urls: dict = {}
        self.pipeline_cfg = pipeline_cfg
        self.match_cfg = match_cfg
        self.camera = camera
        self.base_url = base_url
        self.started_at = time.time()
        self.warm_ms: Optional[float] = None
        self._worker = threading.Thread(target=self._worker_loop, name="s03-ocr-worker", daemon=True)
        self._worker.start()

    # ----- 日志 -----
    def _log(self, msg: str, level: str = "info") -> None:
        rec = {"t": time.strftime("%H:%M:%S"), "level": level, "msg": msg}
        with self._lock:
            self.log.append(rec)
        try:
            print(f"[{rec['t']}] {msg}", flush=True)
        except Exception:  # noqa: BLE001 - 控制台不可用时忽略
            pass

    def boot_log(self) -> None:
        info = runtime_info()
        self._log("S03 调试台已启动：只监听本机 127.0.0.1，不上传任何图片，不切换 Wi-Fi。")
        mb = float(info.get("model_total_bytes") or 0) / 1048576.0
        self._log(f"OCR：RapidOCR {info.get('rapidocr')} + onnxruntime {info.get('onnxruntime')}"
                  f"（CPU 本地推理），模型文件合计 {mb:.1f} MB")
        self._log(f"摄像头地址：{self.base_url}（/still 高清原图 1600×1200；/capture 预览 800×600）。"
                  f"只有点“获取摄像头图片”才会访问开发板。")
        self._log("后台正在预热 OCR 模型（只做一次，约 2 秒），预热完成后的第一次识别会快一些…")

    # ----- 任务提交 / 取消 -----
    def _job_busy_locked(self) -> bool:
        j = self.job
        return bool(j is not None and j.get("status") in ("queued", "running"))

    def submit(self, kind: str) -> dict:
        with self._lock:
            if self._job_busy_locked():
                return {"accepted": False, "error": "已有任务正在进行中，请等它结束，或先点“停止任务”。"}
            if kind == "recognize" and self.image is None:
                return {"accepted": False, "error": "还没有图片：请先“选择本地图片”或“获取摄像头图片”。"}
            self._job_seq += 1
            job = {"id": self._job_seq, "kind": kind, "status": "queued", "message": "排队中…",
                   "error": "", "queued_at": time.time(), "started_at": None, "finished_at": None,
                   "_cancel": threading.Event()}
            self.job = job
            self.version += 1
        self._queue.put(job)
        return {"accepted": True, "job_id": job["id"]}

    def cancel(self) -> dict:
        with self._lock:
            job = self.job
            if job is None or job.get("status") not in ("queued", "running"):
                return {"ok": False, "message": "当前没有正在进行的任务。"}
            job["_cancel"].set()
            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["message"] = "已取消（尚未开始）"
                job["finished_at"] = time.time()
                self.version += 1
                self._log("已取消排队中的任务（未开始）。", "warn")
                return {"ok": True, "message": "已取消排队中的任务。"}
            job["message"] = "正在停止：当前这一张无法中途打断，完成后结果会被丢弃…"
            self.version += 1
            self._log("收到“停止任务”：当前这一张识别无法中途打断，完成后结果会丢弃。", "warn")
            return {"ok": True, "message": "已请求停止：当前这一张会在处理完后丢弃结果（模型推理无法中途打断）。"}

    # ----- 载入本地图片 / 摄像头取图 -----
    def load_local(self, data: bytes, filename: str) -> dict:
        with self._lock:
            if self._job_busy_locked():
                return {"ok": False, "error": "正在处理上一次任务，请等它结束，或先点“停止任务”。"}
        t0 = time.perf_counter()
        img = decode_image_bytes(data)
        load_ms = (time.perf_counter() - t0) * 1000.0
        if img is None:
            return {"ok": False, "error": "无法解码这张图片（请用 JPG / PNG 实拍照片）。"}
        name = _safe_stem(filename) + (Path(filename).suffix.lower() or ".jpg")
        h, w = img.shape[:2]
        with self._lock:
            self.image = img
            self.image_meta = {"name": name, "source": "本地图片", "width": int(w), "height": int(h),
                               "bytes": int(len(data)), "load_ms": round(load_ms, 2), "received_at": time.time()}
            self.result = None
            self.target = None
            self.query = ""
            self._overlays = {}
            self._data_urls = {}
            self.version += 1
            self.images_version += 1
        self._log(f"已载入本地图片：{name}（{w}×{h}，{len(data) / 1024.0:.0f} KB，只读入内存，不覆盖原文件）")
        res = self.submit("recognize")
        return {"ok": True, "image": self.image_meta, "autorun": bool(res.get("accepted")),
                "autorun_error": res.get("error", "")}

    def request_camera(self, endpoint: str) -> dict:
        endpoint = (endpoint or "still").lower()
        if endpoint not in ("still", "preview"):
            return {"accepted": False, "error": f"未知的取图接口：{endpoint}（只支持 still / preview）"}
        return self.submit("camera_still" if endpoint == "still" else "camera_preview")

    # ----- 搜索 / 清除 / 保存 -----
    def search(self, query: str) -> dict:
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "请输入要寻找的文字（例如：蓝牙）"}
        with self._lock:
            res = self.result
        if res is None:
            return {"ok": False, "error": "还没有识别结果：请先点“开始识别”。"}
        tr = search_target(res, q, self.match_cfg)
        with self._lock:
            self.target = tr
            self.query = q
            self._recompute_overlays_locked()
            self.version += 1
            self._log_target(tr)
        return {"ok": True, "target": tr.to_json()}

    def _log_target(self, tr: TargetResult) -> None:
        q = tr.query
        st = tr.status
        if st == "ok" and tr.click_point is not None:
            sel = tr.selected
            tname = TYPE_CN.get(tr.target_type, tr.target_type)
            cp = tr.click_point
            self._log(f"已定位“{sel.text if sel else q}”：{tname}，点击置信度 {tr.click_confidence:.2f}；"
                      f"摄像头坐标 {_pts(cp.camera_px)}，屏幕归一化 {_pts(cp.screen_norm, 4)}")
        elif st == "needs_choice":
            n = sum(1 for c in tr.candidates if c.eligible_top_tier)
            self._log(f"“{q}”找到 {n} 个同名候选：未自动选择，也未输出点击坐标，请人工确认。", "warn")
        elif st == "pending_confirmation":
            txt = tr.selected.text if tr.selected is not None else q
            self._log(f"已识别到“{txt}”，但无法可靠确定可点击区域：状态=待人工确认，未输出点击坐标。", "warn")
        elif st == "low_confidence_rejected":
            self._log(f"“{q}”的 OCR 置信度不足：已拒绝输出点击坐标。", "warn")
        elif st == "not_found":
            self._log(f"未在画面中找到“{q}”。")
        else:
            self._log(f"搜索“{q}”：{tr.status} {tr.reason_text}".strip(), "warn")

    def clear_target(self) -> dict:
        with self._lock:
            if self.target is None and not self.query:
                return {"ok": True, "message": "当前没有目标标记可清除。"}
            self.target = None
            self.query = ""
            if self.result is not None:
                self._recompute_overlays_locked()
            self.version += 1
        self._log("已清除目标标记（OCR 结果仍保留）。")
        return {"ok": True, "message": "已清除目标标记。"}

    def save(self) -> dict:
        with self._lock:
            res = self.result
            if res is None or self.image is None:
                return {"ok": False, "error": "还没有识别结果，无法保存。"}
            meta = dict(self.image_meta or {})
            overlays = dict(self._overlays)
            target_json = self.target.to_json() if self.target is not None else None
            query = self.query
            result_json = self._result_json_locked()
            cam_state = self.camera.state.to_json()
            warm = self.warm_ms
        stamp = time.strftime("%Y%m%d_%H%M%S")
        stem = _safe_stem(meta.get("name", "image"))
        SAVE_ROOT.mkdir(parents=True, exist_ok=True)
        out = SAVE_ROOT / f"save_{stamp}_{stem}"
        n = 2
        while out.exists():
            out = SAVE_ROOT / f"save_{stamp}_{stem}_{n}"
            n += 1
        out.mkdir(parents=True, exist_ok=False)
        files = []

        def _w(name, img):
            if img is None:
                return
            if cv2.imwrite(str(out / name), img, [int(cv2.IMWRITE_JPEG_QUALITY), 90]):
                files.append(name)

        _w("01_raw_overlay.jpg", overlays.get("raw_overlay"))
        _w("02_raw_plain.jpg", overlays.get("raw"))
        _w("03_readable_overlay.jpg", overlays.get("readable_overlay"))
        _w("04_readable_plain.jpg", overlays.get("readable"))
        _w("05_edge.jpg", overlays.get("edge"))
        payload = {
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "image": meta,
            "query": query,
            "target": target_json,
            "result": result_json,
            "camera_state": cam_state,
            "warmup_ms": warm,
            "pipeline_config": self.pipeline_cfg.to_dict(),
            "match_config": self.match_cfg.to_dict(),
            "runtime": runtime_info(),
            "note": "本地调试存档；包含实拍画面，请勿上传到 GitHub。",
        }
        (out / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        files.append("result.json")
        self._log(f"已保存调试结果到：{out}（{len(files)} 个文件，仅本地保存，请勿上传）")
        self.version += 1
        return {"ok": True, "dir": str(out), "files": files}

    # ----- 后台处理 -----
    def _worker_loop(self) -> None:
        try:
            t0 = time.perf_counter()
            warmup_inference(self.pipeline_cfg.ocr)
            self.warm_ms = (time.perf_counter() - t0) * 1000.0
            with self._lock:
                self.version += 1
            self._log(f"OCR 模型预热完成（{self.warm_ms:.0f} ms，这次推理结果已丢弃）")
        except Exception as exc:  # noqa: BLE001
            self._log(f"OCR 模型预热失败（不影响使用，第一次识别会慢一些）：{type(exc).__name__}: {exc}", "warn")
        while True:
            job = self._queue.get()
            if job is None:
                return
            with self._lock:
                if job.get("status") == "cancelled":
                    continue
                job["status"] = "running"
                job["started_at"] = time.time()
                self.version += 1
            try:
                self._run_job(job)
                with self._lock:
                    if job["_cancel"].is_set():
                        raise _Cancelled()
                    if job["status"] != "failed":
                        job["status"] = "done"
                        job["message"] = job.get("message") or "完成"
            except _Cancelled:
                with self._lock:
                    job["status"] = "cancelled"
                    job["message"] = "已停止（本次结果已丢弃）"
                    self.version += 1
                self._log("任务已停止：本次结果已丢弃（如果识别刚完成，也不会显示出来）。", "warn")
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    job["status"] = "failed"
                    job["error"] = f"{type(exc).__name__}: {exc}"
                    job["message"] = "处理出错"
                    self.version += 1
                self._log(f"处理出错：{type(exc).__name__}: {exc}", "err")
                traceback.print_exc()
            finally:
                with self._lock:
                    job["finished_at"] = time.time()
                    self.version += 1

    def _run_job(self, job: dict) -> None:
        kind = job["kind"]
        if kind in ("camera_still", "camera_preview"):
            endpoint = "still" if kind == "camera_still" else "preview"
            label = "高清原图 /still（1600×1200）" if endpoint == "still" else "预览 /capture（800×600）"
            with self._lock:
                job["message"] = "正在从开发板取图…"
                self.version += 1
            self._log(f"正在从开发板获取{label} …")
            cap = self.camera.fetch(endpoint)
            if job["_cancel"].is_set():
                raise _Cancelled()
            if not cap.ok:
                msg = f"取图失败：{cap.error_code} — {cap.error_text}"
                self._log(msg, "err")
                with self._lock:
                    job["status"] = "failed"
                    job["error"] = msg
                    job["message"] = "取图失败"
                    self.version += 1
                return
            img = cap.image
            h, w = img.shape[:2]
            with self._lock:
                cam_base = getattr(self.camera, "base_url", "") or ""
                if cam_base:
                    self.base_url = cam_base
                self.image = img
                self.image_meta = {"name": f"{endpoint}_{time.strftime('%H%M%S')}.jpg",
                                   "source": f"开发板 {label}", "width": int(w), "height": int(h),
                                   "bytes": int(cap.bytes), "fetch_ms": round(float(cap.elapsed_ms), 1),
                                   "load_ms": 0.0, "warning": cap.warning, "received_at": time.time(),
                                   "is_preview": (endpoint == "preview")}
                self.result = None
                self.target = None
                self.query = ""
                self._overlays = {}
                self._data_urls = {}
                self.version += 1
                self.images_version += 1
            extra = f"（提示：{cap.warning}）" if cap.warning else ""
            self._log(f"取图成功：{w}×{h}，{cap.bytes / 1024.0:.0f} KB，耗时 {cap.elapsed_ms:.0f} ms{extra}")
            if endpoint == "preview":
                # 低分辨率预览只用于看画面；OCR 和精确定位应使用 1600x1200 高清原图。
                with self._lock:
                    job["message"] = "预览已取得（仅用于看画面；OCR 请获取高清原图 /still）"
                    self.version += 1
                self._log("当前为 800×600 预览图：仅用于观察取景，不自动识别文字；"
                          "请点“获取摄像头图片（高清原图 /still）”。", "warn")
                return
            with self._lock:
                job["message"] = "正在检测手机屏幕并识别文字…"
                self.version += 1
            self._do_recognize(job)
            return
        if kind == "recognize":
            self._do_recognize(job)

    def _do_recognize(self, job: dict) -> None:
        with self._lock:
            img = self.image
            meta = dict(self.image_meta or {})
            if img is None:
                job["status"] = "failed"
                job["error"] = "没有图片"
                job["message"] = "没有图片"
                return
            job["message"] = "正在检测手机屏幕并识别文字…"
            self.version += 1
        if meta.get("is_preview"):
            self._log("提示：正在对 800×600 预览图做 OCR；小字可能识别不准，精确定位请使用高清原图 /still。",
                      "warn")
        result = process_image(img, cfg=self.pipeline_cfg, source=meta.get("name", ""), load_ms=0.0)
        if meta.get("is_preview"):
            try:
                result.warnings.insert(0, "当前使用 800×600 预览图，精确 OCR 建议使用 /still 高清原图")
            except Exception:  # noqa: BLE001
                pass
        if job["_cancel"].is_set():
            raise _Cancelled()
        with self._lock:
            self.result = result
            self.target = None
            self.query = ""
            self._recompute_overlays_locked()
            job["result_ok"] = bool(result.ok)
            job["message"] = ("识别完成" if result.ok else f"识别未完成：{result.reason_text or result.reason_code}")
            self.version += 1
        tt = result.timings or {}
        if result.ok:
            self._log(f"识别完成：{len(result.lines)} 行文字；屏幕检测 {tt.get('detect_ms', 0):.0f} ms + "
                      f"预处理 {tt.get('preprocess_ms', 0):.0f} ms + OCR {tt.get('ocr_ms', 0):.0f} ms = "
                      f"流程合计 {tt.get('total_ms', 0):.0f} ms")
        else:
            self._log(f"识别未完成：{result.reason_code} {result.reason_text}".strip(), "warn")
        for wmsg in result.warnings or []:
            self._log("提示：" + wmsg, "warn")

    def _recompute_overlays_locked(self) -> None:
        res = self.result
        if res is None or self.image is None:
            self._overlays = {}
            self._data_urls = {}
            self.images_version += 1
            return
        raw_overlay = draw_raw_overlay(self.image, res, self.target, max_width=1280)
        raw_plain = _fit_long_edge(self.image, 1280)
        readable_overlay = draw_readable_overlay(res, self.target)
        readable_plain = None if res.readable_image is None else _fit_long_edge(res.readable_image, 1000)
        edge = draw_edge_overlay(res)
        self._overlays = {"raw": raw_plain, "raw_overlay": raw_overlay, "readable": readable_plain,
                          "readable_overlay": readable_overlay, "edge": edge}
        self._data_urls = {k: _jpeg_data_url(v) for k, v in self._overlays.items() if v is not None}
        self.images_version += 1

    # ----- 给网页的状态快照 -----
    def _job_public_locked(self) -> Optional[dict]:
        j = self.job
        if j is None:
            return None
        return {k: v for k, v in j.items() if not k.startswith("_")}

    def _result_json_locked(self) -> Optional[dict]:
        res = self.result
        if res is None:
            return None
        lines = []
        for i, ln in enumerate(res.lines or []):
            lines.append({
                "i": i,
                "text": ln.text,
                "score": round(float(ln.score), 4),
                "center_rect": [round(float(ln.center_rect[0]), 1), round(float(ln.center_rect[1]), 1)],
                "camera_px": [round(float(ln.point.camera_px[0]), 1), round(float(ln.point.camera_px[1]), 1)],
                "screen_norm": [round(float(ln.point.screen_norm[0]), 4), round(float(ln.point.screen_norm[1]), 4)],
            })
        mapping = None
        if res.mapping is not None:
            try:
                mapping = res.mapping.info()
            except Exception:  # noqa: BLE001
                mapping = None
        tt = {}
        for k, v in (res.timings or {}).items():
            if isinstance(v, (int, float)):
                tt[k] = round(float(v), 2)
        return {
            "ok": bool(res.ok),
            "reason_code": res.reason_code or "",
            "reason_text": res.reason_text or "",
            "rotation_deg": int(res.rotation_deg or 0),
            "warnings": list(res.warnings or []),
            "timings": tt,
            "screen": res.screen_summary(),
            "mapping": mapping,
            "line_count": len(lines),
            "lines": lines,
            "engine_warm": bool(res.engine_warm),
        }

    def snapshot(self, iv: Optional[str] = None) -> dict:
        with self._lock:
            snap = {
                "version": self.version,
                "images_version": self.images_version,
                "job": self._job_public_locked(),
                "image": self.image_meta,
                "result": self._result_json_locked(),
                "target": self.target.to_json() if self.target is not None else None,
                "query": self.query,
                "log": list(self.log)[-150:],
                "camera_state": self.camera.state.to_json(),
                "camera_base_url": self.base_url,
                "memory_mb": process_memory_mb(),
                "server_uptime_s": round(time.time() - self.started_at, 1),
                "warmup_ms": None if self.warm_ms is None else round(float(self.warm_ms), 1),
                "config": {"match": self.match_cfg.to_dict(), "pipeline": self.pipeline_cfg.to_dict()},
            }
            if iv is None or str(iv) != str(self.images_version):
                snap["images"] = dict(self._data_urls)
            return snap

    def shutdown(self) -> None:
        self._queue.put(None)


# --------------------------------------------------------------------------- #
# HTTP 服务（只监听 127.0.0.1）
# --------------------------------------------------------------------------- #
class DebugServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, state: DebugState):
        super().__init__(addr, handler)
        self.state = state


class Handler(BaseHTTPRequestHandler):
    server_version = "PhoneBotS03Debug/1.0"
    protocol_version = "HTTP/1.1"

    # 默认的请求日志太吵，且会混入中文；统一走 DebugState 的日志面板。
    def log_message(self, fmt, *args):  # noqa: A003
        return

    @property
    def state(self) -> DebugState:
        return self.server.state  # type: ignore[attr-defined]

    # ----- 响应 -----
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _read_body(self, limit: int = MAX_UPLOAD_BYTES) -> bytes:
        try:
            n = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            n = 0
        if n < 0 or n > limit:
            raise ValueError("请求体过大或长度非法")
        return self.rfile.read(n) if n else b""

    # ----- GET -----
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            try:
                html = PAGE_FILE.read_bytes()
            except OSError as exc:
                return self._send(500, f"页面文件缺失：{exc}".encode("utf-8"), "text/plain; charset=utf-8")
            return self._send(200, html, "text/html; charset=utf-8")
        if u.path == "/api/state":
            iv = parse_qs(u.query).get("iv", [None])[0]
            try:
                return self._json(self.state.snapshot(iv))
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
        if u.path == "/api/ping":
            return self._json({"ok": True, "name": "phonebot-s03-debug"})
        return self._json({"ok": False, "error": "not found"}, 404)

    # ----- POST -----
    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        try:
            if u.path == "/api/load":
                data = self._read_body()
                raw_name = self.headers.get("X-PhoneBot-File-Name", "") or "local_image.jpg"
                name = unquote(raw_name)
                return self._json(self.state.load_local(data, name))
            if u.path == "/api/camera":
                endpoint = (qs.get("endpoint", ["still"])[0] or "still").lower()
                self._read_body()
                return self._json(self.state.request_camera(endpoint))
            if u.path == "/api/recognize":
                self._read_body()
                return self._json(self.state.submit("recognize"))
            if u.path == "/api/search":
                body = self._read_body(64 * 1024)
                try:
                    payload = json.loads(body.decode("utf-8") or "{}")
                except Exception:  # noqa: BLE001
                    payload = {}
                return self._json(self.state.search(str(payload.get("query", ""))))
            if u.path == "/api/clear_target":
                self._read_body()
                return self._json(self.state.clear_target())
            if u.path == "/api/save":
                self._read_body()
                return self._json(self.state.save())
            if u.path == "/api/stop":
                self._read_body()
                return self._json(self.state.cancel())
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def bind_server(host: str, port: int, state: DebugState, tries: int = PORT_TRIES) -> tuple:
    """从 port 开始尝试绑定，被占用就往后找；返回 (server, 实际端口)。"""
    last_exc = None
    for p in range(port, port + tries):
        try:
            return DebugServer((host, p), Handler, state), p
        except OSError as exc:
            last_exc = exc
            continue
    raise OSError(f"端口 {port}–{port + tries - 1} 都被占用：{last_exc}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PhoneBot S03 本地可视化调试台（127.0.0.1）")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--open", action="store_true", help="启动后自动打开默认浏览器")
    ap.add_argument("--camera-url", default="", help="开发板地址；留空自动发现（mDNS / 上次成功地址）")
    ap.add_argument("--timeout", type=float, default=6.0, help="取图超时秒数")
    args = ap.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    if args.host not in ("127.0.0.1", "localhost"):
        print("为了安全，本调试台只允许监听 127.0.0.1（本机）。", flush=True)
        return 2

    pipeline_cfg = PipelineConfig()
    match_cfg = MatchConfig()
    camera_base = args.camera_url.strip()
    camera = CameraClient(base_url=camera_base or None, timeout=args.timeout, failover=True)
    state = DebugState(pipeline_cfg, match_cfg, camera, camera_base or "自动发现（mDNS / 上次地址）")
    state.boot_log()

    server, port = bind_server(args.host, args.port, state)
    url = f"http://{args.host}:{port}/"
    print("=" * 62, flush=True)
    print(f"  PhoneBot S03 调试台已就绪：{url}", flush=True)
    print("  用浏览器打开上面的地址；关闭本窗口或按 Ctrl+C 结束。", flush=True)
    print("=" * 62, flush=True)
    if args.open:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在停止调试台…", flush=True)
    finally:
        state.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
