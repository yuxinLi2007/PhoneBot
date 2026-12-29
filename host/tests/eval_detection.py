# -*- coding: utf-8 -*-
"""S02-B 批量评测脚本（本地运行，不上传任何图片）。

对目录中的照片逐张执行 host.vision.screen_detector.detect_screen，
并与人工标注（或合成集真值）的四角参考对比，输出逐张与汇总结果。

用法（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m host.tests.eval_detection --dir data\\s02b\\synthetic
  .venv\\Scripts\\python.exe -m host.tests.eval_detection --dir data\\s02b\\real ^
        --json logs\\s02b_real_eval.json

标注文件约定：
  - 目录内 `_gt.json`：{文件名: {"corners": [[x,y]x4] | null, "positive": true|false}}
  - 或与图片同名的 `<stem>.gt.json`：{"corners": [[x,y]x4]}   （人工标注工具 origin: manual）
  四角顺序以图片中所见 TL, TR, BR, BL 为准。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import statistics
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from host.vision.imageio import imread_any
from host.vision.screen_detector import DetectConfig, detect_screen, quad_diag

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp"}


def load_ground_truth(img_dir: Path) -> dict:
    gt = {}
    merged = img_dir / "_gt.json"
    if merged.exists():
        try:
            raw = json.loads(merged.read_text(encoding="utf-8"))
            for k, v in raw.items():
                if isinstance(v, dict):
                    gt[k] = {"corners": v.get("corners"), "positive": bool(v.get("positive", v.get("corners") is not None))}
                elif v is None:
                    gt[k] = {"corners": None, "positive": False}
        except Exception as e:  # noqa: BLE001
            print("[warn] _gt.json 读取失败:", e)
    for p in sorted(img_dir.glob("*.gt.json")):
        stem = p.name[: -len(".gt.json")]
        for ext in IMG_EXTS:
            cand = img_dir / (stem + ext)
            if cand.exists():
                try:
                    v = json.loads(p.read_text(encoding="utf-8"))
                    corners = v.get("corners")
                    gt[cand.name] = {"corners": corners, "positive": corners is not None}
                except Exception as e:  # noqa: BLE001
                    print("[warn] 标注读取失败", p.name, e)
                break
    return gt


def corner_error(det_corners: np.ndarray, gt_corners, diag: Optional[float] = None) -> dict:
    gc = np.asarray(gt_corners, dtype=np.float32).reshape(4, 2)
    dc = np.asarray(det_corners, dtype=np.float32).reshape(4, 2)
    best = None
    for k in range(4):
        shifted = np.roll(dc, -k, axis=0)
        e = np.linalg.norm(shifted - gc, axis=1)
        if best is None or float(e.mean()) < float(best.mean()):
            best = e
    if diag is None:
        diag = float(np.linalg.norm(gc[2] - gc[0]))
    return {
        "mean_px": float(best.mean()),
        "max_px": float(best.max()),
        "min_px": float(best.min()),
        "per_corner_px": [float(x) for x in best],
        "diag_px": float(diag),
        "mean_pct_diag": float(best.mean() / max(diag, 1e-6) * 100.0),
        "max_pct_diag": float(best.max() / max(diag, 1e-6) * 100.0),
    }


def quad_iou(det_corners, gt_corners, shape) -> float:
    """检测四边形与人工标注四边形的 IoU（按图像像素栅格化）。"""
    h, w = shape[:2]
    m1 = np.zeros((h, w), np.uint8)
    m2 = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m1, [np.round(np.asarray(det_corners, np.float32)).astype(np.int32)], 1)
    cv2.fillPoly(m2, [np.round(np.asarray(gt_corners, np.float32)).astype(np.int32)], 1)
    inter = int((m1 & m2).sum())
    uni = int((m1 | m2).sum())
    return inter / max(1, uni)


def run_eval(img_dir: Path, json_out: Optional[Path] = None,
             cfg: Optional[DetectConfig] = None, quiet: bool = False) -> dict:
    cfg = cfg or DetectConfig()
    gt = load_ground_truth(img_dir)
    files = sorted(p for p in img_dir.iterdir()
                   if p.is_file() and p.suffix.lower() in IMG_EXTS and not p.name.startswith("_"))
    results = []
    for p in files:
        img = imread_any(p)
        t_wall = time.perf_counter()
        det = detect_screen(img, cfg=cfg, want_rectified=False)
        wall_ms = (time.perf_counter() - t_wall) * 1000.0
        g = gt.get(p.name)
        entry = {
            "file": p.name,
            "size": [int(img.shape[1]), int(img.shape[0])] if img is not None else None,
            "ok": bool(det.ok),
            "reason_code": det.reason_code,
            "reason_text": det.reason_text,
            "quality": round(float(det.quality), 2),
            "elapsed_ms": round(float(det.elapsed_ms), 1),
            "wall_ms": round(float(wall_ms), 1),
            "aspect": round(float(det.aspect), 3),
            "tilt_deg": round(float(det.tilt_deg), 2),
            "area_ratio": round(float(det.area_ratio), 4),
            "center": None if det.center is None else [round(float(det.center[0]), 1), round(float(det.center[1]), 1)],
            "corners": None if det.corners is None else [[round(float(x), 1), round(float(y), 1)] for x, y in det.corners],
            "rectified_size": list(det.rectified_size) if det.rectified_size else None,
            "display_refine_applied": bool((det.diagnostics.get("display_refine") or {}).get("applied", False)),
            "strategy": det.diagnostics.get("best_strategy"),
            "refine_skipped": det.diagnostics.get("refine_skipped"),
            "gt_kind": None if g is None else ("positive" if g.get("positive") else "negative"),
        }
        if g is not None:
            if g.get("positive") and g.get("corners") is not None:
                if det.ok and det.corners is not None:
                    err = corner_error(det.corners, g["corners"])
                    entry["error"] = {k: (round(v, 2) if isinstance(v, float) else
                                          [round(x, 2) for x in v] if isinstance(v, list) else v)
                                      for k, v in err.items()}
                    entry["iou"] = round(quad_iou(det.corners, g["corners"], img.shape), 4)
                entry["outcome"] = "命中" if det.ok else "漏检"
            else:
                entry["outcome"] = "正确拒绝" if not det.ok else "误检"
        results.append(entry)
        if not quiet:
            e = entry.get("error")
            etxt = f"{e['mean_px']:6.1f}px ({e['mean_pct_diag']:.2f}%)" if e else "   -   "
            iout = f"IoU={entry['iou']:.3f}" if "iou" in entry else "IoU=  -  "
            print(f"{p.name:34s} ok={int(det.ok)} {det.reason_code:16s} Q={det.quality:5.1f} "
                  f"{det.elapsed_ms:5.1f}ms  err={etxt}  {iout}  {entry.get('outcome','')}")

    pos = [r for r in results if r.get("gt_kind") == "positive"]
    neg = [r for r in results if r.get("gt_kind") == "negative"]
    hit = [r for r in pos if r.get("outcome") == "命中"]
    fa = [r for r in neg if r.get("outcome") == "误检"]
    errs = [r["error"] for r in hit if "error" in r]
    times = [r["elapsed_ms"] for r in results]

    def stats(vals):
        if not vals:
            return None
        return {"min": round(float(min(vals)), 2), "median": round(float(statistics.median(vals)), 2),
                "mean": round(float(sum(vals) / len(vals)), 2), "max": round(float(max(vals)), 2)}

    summary = {
        "n_total": len(results),
        "n_positive": len(pos),
        "n_negative": len(neg),
        "detected_ok": len(hit),
        "missed": len(pos) - len(hit),
        "false_accept": len(fa),
        "detection_rate": (round(len(hit) / len(pos), 4) if pos else None),
        "elapsed_ms": stats(times),
        "mean_err_px": stats([e["mean_px"] for e in errs]),
        "max_err_px_overall": round(max((e["max_px"] for e in errs), default=0.0), 2) if errs else None,
        "mean_err_pct_diag": stats([e["mean_pct_diag"] for e in errs]),
        "max_err_pct_diag_overall": round(max((e["max_pct_diag"] for e in errs), default=0.0), 2) if errs else None,
        "iou": stats([r["iou"] for r in hit if "iou" in r]),
        "iou_ge_090": int(sum(1 for r in hit if r.get("iou", 0.0) >= 0.90)),
        "failure_reasons": {},
    }
    for r in results:
        if r.get("gt_kind") == "positive" and r.get("outcome") != "命中":
            summary["failure_reasons"][r["reason_code"]] = summary["failure_reasons"].get(r["reason_code"], 0) + 1
        if r.get("outcome") == "误检":
            summary["failure_reasons"]["FALSE_PERMIT"] = summary["failure_reasons"].get("FALSE_PERMIT", 0) + 1

    out = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "dir": str(img_dir),
        "config": cfg.to_dict(),
        "summary": summary,
        "results": results,
    }
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        print("-" * 100)
        print("汇总:", json.dumps(summary, ensure_ascii=False))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="S02-B 屏幕检测批量评测")
    ap.add_argument("--dir", required=True, help="图片目录")
    ap.add_argument("--json", default=None, help="结果 JSON 输出路径")
    ap.add_argument("--min-score", type=float, default=None)
    args = ap.parse_args(argv)
    cfg = DetectConfig()
    if args.min_score is not None:
        cfg.min_score = args.min_score
    d = Path(args.dir).resolve()
    out = run_eval(d, Path(args.json) if args.json else None, cfg=cfg)
    return 0 if out["summary"]["n_total"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
