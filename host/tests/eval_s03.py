# -*- coding: utf-8 -*-
"""PhoneBot S03：对已有真实实拍照片运行完整 OCR 流水线的离线调试评测。

重要：data/s02b/eval12 的 12 张照片已经参与 S03 参数选择，只能作为“调试样本”；
本脚本统计的“OCR 非空产出率/耗时”不是正式验收准确率。正式验收必须使用独立新照片，
并由人工确认目标点击区域。原始照片只读、不覆盖；结果单独写入 --out 目录。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import statistics
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.ocr.ocr_engine import OcrConfig, process_memory_mb, runtime_info, warmup_inference  # noqa: E402
from host.ocr.pipeline import PipelineConfig, process_image  # noqa: E402
from host.ocr.target_search import MatchConfig, search_target  # noqa: E402
from host.ocr.visualize import draw_edge_overlay, draw_raw_overlay, draw_readable_overlay  # noqa: E402
from host.vision.imageio import imread_any  # noqa: E402

DEFAULT_DIR = ROOT / "data" / "s02b" / "eval12"
DEFAULT_QUERIES = ["设置", "蓝牙", "无线局域网", "个人热点", "电池", "计算器"]

# 仅用于测试场景归类的调试标签，不是准确率标注
CATEGORY = {
    "B01": "桌面", "B02": "桌面",
    "B03": "设置-浅色", "B04": "设置-浅色",
    "B05": "深色界面", "B06": "深色界面", "B07": "位置变化-向左", "B08": "位置变化-向右",
    "B09": "旋转", "B10": "倾斜透视", "B11": "其他应用", "B12": "其他应用",
}


def _stats(values):
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    return {"n": len(vals), "mean": round(statistics.mean(vals), 2),
            "median": round(statistics.median(vals), 2),
            "min": round(min(vals), 2), "max": round(max(vals), 2)}


def _write_jpg(path: Path, img) -> None:
    if img is None or not hasattr(img, "size") or img.size == 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 88])


def _make_contact_sheet(records, out_dir: Path, out_path: Path, cell_w=400, cell_h=300) -> None:
    """把每张原图叠加图拼成一张总览图。out_dir 是结果根目录，out_path 是输出文件。"""
    cells = []
    for rec in records:
        raw = cv2.imread(str(out_dir / rec["files"]["raw_overlay"]))
        if raw is None:
            continue
        raw = cv2.resize(raw, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
        ok = rec["ocr_nonempty"]
        color = (60, 220, 60) if ok else (40, 210, 240)
        cv2.rectangle(raw, (0, 0), (cell_w, 26), (0, 0, 0), -1)
        cv2.putText(raw, rec["file"][:28], (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.52,
                    color, 1, cv2.LINE_AA)
        cells.append(raw)
    if not cells:
        return
    cols = 4
    blanks = []
    while len(cells) % cols:
        cells.append(np.zeros((cell_h, cell_w, 3), dtype=np.uint8))
    for i in range(0, len(cells), cols):
        blanks.append(np.hstack(cells[i:i + cols]))
    _write_jpg(out_path, np.vstack(blanks))


def evaluate(image_dir: Path, out_dir: Path, queries=None, overlay_query: str = "",
             do_warmup: bool = True, limit: int | None = None,
             pipeline_cfg: PipelineConfig | None = None,
             match_cfg: MatchConfig | None = None) -> dict:
    image_dir = Path(image_dir)
    out_dir = Path(out_dir)
    if out_dir.exists():
        raise FileExistsError(f"输出目录已存在，拒绝覆盖: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=False)
    queries = list(queries or DEFAULT_QUERIES)
    pipeline_cfg = pipeline_cfg or PipelineConfig()
    match_cfg = match_cfg or MatchConfig()

    images = sorted(p for p in image_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    if limit:
        images = images[:limit]
    if not images:
        raise RuntimeError(f"没有找到图片: {image_dir}")

    warm_ms = None
    if do_warmup:
        # 丢弃一次推理，避免第一次 ONNX 推理初始化混入样本耗时；预热单独记录
        warm_ms = round(warmup_inference(pipeline_cfg.ocr), 2)

    started = time.time()
    records = []
    for idx, path in enumerate(images, 1):
        t_load = time.perf_counter()
        img = imread_any(path)
        load_ms = (time.perf_counter() - t_load) * 1000.0
        result = process_image(img, cfg=pipeline_cfg, source=path.name, load_ms=load_ms)
        searches = {}
        target_results = {}
        for q in queries:
            tr = search_target(result, q, match_cfg)
            target_results[q] = tr
            searches[q] = tr.to_json()

        stem = path.stem
        raw_src = img if img is not None else np.zeros((120, 160, 3), dtype=np.uint8)
        primary_target = target_results.get(overlay_query) if overlay_query else None
        raw_vis = draw_raw_overlay(raw_src, result, primary_target, max_width=1400)
        readable_vis = draw_readable_overlay(result, primary_target)
        edge_vis = draw_edge_overlay(result)
        raw_rel = f"overlays/{stem}_raw.jpg"
        readable_rel = f"overlays/{stem}_readable.jpg"
        edge_rel = f"overlays/{stem}_edge.jpg"
        _write_jpg(out_dir / raw_rel, raw_vis)
        _write_jpg(out_dir / readable_rel, readable_vis)
        _write_jpg(out_dir / edge_rel, edge_vis)

        rec = result.to_json(include_lines=True)
        rec.update({
            "index": idx,
            "file": path.name,
            "category": CATEGORY.get(stem.split("_")[0], "未分类"),
            "ocr_nonempty": bool(result.ok),
            "has_readable_image": result.readable_image is not None,
            "searches": searches,
            "overlay_query": overlay_query or None,
            "files": {"raw_overlay": raw_rel, "readable_overlay": readable_rel,
                      "edge_overlay": edge_rel},
        })
        records.append(rec)
        print(f"[{idx:02d}/{len(images):02d}] {path.name}: "
              f"detect={'OK' if (result.detection and result.detection.ok) else 'FAIL'} "
              f"ocr={'OK' if result.ok else result.reason_code} lines={len(result.lines)} "
              f"total={result.timings.get('total_ms', 0):.0f}ms")

    detect_ok = [r for r in records if (r.get("screen") or {}).get("ok")]
    ocr_ok = [r for r in records if r["ocr_nonempty"]]
    per_category = {}
    for cat in sorted(set(r["category"] for r in records)):
        subset = [r for r in records if r["category"] == cat]
        per_category[cat] = {
            "image_count": len(subset),
            "screen_detected": sum(1 for r in subset if (r.get("screen") or {}).get("ok")),
            "ocr_nonempty": sum(1 for r in subset if r["ocr_nonempty"]),
            "line_count": sum(r.get("text_count", 0) for r in subset),
            "total_ms": _stats([r.get("timings_ms", {}).get("total_ms") for r in subset]),
            "ocr_ms": _stats([r.get("timings_ms", {}).get("ocr_ms") for r in subset]),
        }

    query_summary = {}
    for q in queries:
        statuses = {}
        for r in records:
            s = (r["searches"].get(q) or {}).get("status", "missing")
            statuses[s] = statuses.get(s, 0) + 1
        query_summary[q] = statuses

    summary = {
        "note": "调试样本统计；OCR 非空产出率不是识别准确率，正式验收须用独立新实拍照片。",
        "sample_kind": "debug_existing_s02b_eval12",
        "image_dir": str(image_dir),
        "image_count": len(records),
        "screen_detected": len(detect_ok),
        "ocr_nonempty": len(ocr_ok),
        "screen_detect_rate": round(len(detect_ok) / len(records), 4),
        "ocr_nonempty_rate": round(len(ocr_ok) / len(records), 4),
        "timings_ms": {
            "detect": _stats([r.get("timings_ms", {}).get("detect_ms") for r in records]),
            "preprocess": _stats([r.get("timings_ms", {}).get("preprocess_ms") for r in records]),
            "ocr": _stats([r.get("timings_ms", {}).get("ocr_ms") for r in records]),
            "total": _stats([r.get("timings_ms", {}).get("total_ms") for r in records]),
            "final_detect": _stats([r.get("timings_ms", {}).get("detect_ms") for r in detect_ok]),
            "final_ocr": _stats([r.get("timings_ms", {}).get("ocr_ms") for r in detect_ok]),
            "final_total": _stats([r.get("timings_ms", {}).get("total_ms") for r in detect_ok]),
        },
        "per_category": per_category,
        "query_status_counts": query_summary,
        "overlay_query": overlay_query or None,
        "queries": queries,
        "warmup_inference_ms": warm_ms,
        "runtime": runtime_info(),
        "memory_after": process_memory_mb(),
        "config": pipeline_cfg.to_dict(),
        "match_config": match_cfg.to_dict(),
        "started_at": _dt.datetime.fromtimestamp(started).isoformat(timespec="seconds"),
        "finished_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "elapsed_s": round(time.time() - started, 1),
    }

    (out_dir / "eval.json").write_text(
        json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    _make_contact_sheet(records, out_dir, out_dir / "contact_sheet.jpg")

    lines = [
        "PhoneBot S03 离线 OCR 调试评测",
        f"样本目录: {image_dir}",
        f"样本数: {len(records)}（已参与参数选择的调试样本，非正式验收）",
        f"屏幕检出: {len(detect_ok)}/{len(records)}；OCR 非空产出: {len(ocr_ok)}/{len(records)}",
        f"预热推理耗时(丢弃): {warm_ms} ms" if warm_ms is not None else "未执行预热",
        f"总耗时 ms: {summary['timings_ms']['total']}",
        f"OCR 耗时 ms(检出样本): {summary['timings_ms']['final_ocr']}",
        f"端到端耗时 ms(检出样本): {summary['timings_ms']['final_total']}",
        "注意: 这是调试样本的产出率和耗时统计，不是正式 OCR 准确率。",
        "",
        "每张图片（screen_quality / lines / total_ms / ocr_ms）:",
    ]
    for r in records:
        scr = r.get("screen") or {}
        lines.append(
            f"  {r['file']}: detect={scr.get('ok')} quality={scr.get('quality')} "
            f"lines={r.get('text_count')} total={r.get('timings_ms', {}).get('total_ms')} "
            f"ocr={r.get('timings_ms', {}).get('ocr_ms')} reason={r.get('reason_code') or 'OK'}")
    (out_dir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:10]))
    print(f"\n输出目录: {out_dir}")
    return {"summary": summary, "records": records, "out_dir": str(out_dir)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="S03 离线 OCR 调试评测（不覆盖原图）")
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    ap.add_argument("--out", default="")
    ap.add_argument("--queries", default=",".join(DEFAULT_QUERIES),
                    help="用逗号分隔的调试搜索词")
    ap.add_argument("--overlay-query", default="",
                    help="只给这张调试结果生成目标准星叠加（可选）")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else (
        ROOT / "data" / "s03" / ("debug_eval12_" + _dt.datetime.now().strftime("%Y%m%d_%H%M%S")))
    queries = [q.strip() for q in args.queries.split(",") if q.strip()]
    evaluate(Path(args.dir), out, queries=queries, overlay_query=args.overlay_query,
             do_warmup=not args.no_warmup, limit=args.limit or None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
