# -*- coding: utf-8 -*-
"""PhoneBot S03 验收公共逻辑：会话格式、人工可点击区域真值、判定与统计。

只处理本地数据，不联网、不上传。判定口径严格遵循 S03 验收要求：
  - 正样本：最终模拟点击坐标必须落在人工确认的正确可点击区域内，才算定位成功；
    仅 OCR 识别到文字不等于定位成功。
  - 目标不存在：必须返回 not_found 且不输出点击坐标。
  - 同名重复：必须返回 needs_choice，列出候选且不擅自选择。
  - 低置信度：必须返回 low_confidence_rejected 且不输出点击坐标。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import statistics
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from .target_search import TargetResult, normalize_text

SCHEMA_SESSION = "phonebot-s03-acceptance-session/1"
SCHEMA_GT = "phonebot-s03-region-gt/1"

EXPECTED_STATUS = {
    "positive": "ok",
    "duplicate": "needs_choice",
    "missing": "not_found",
    "low_conf_natural": "low_confidence_rejected",
    "low_conf_controlled": "low_confidence_rejected",
}

TEST_TYPE_CN = {
    "positive": "正常目标定位",
    "duplicate": "同名目标重复",
    "missing": "目标不存在",
    "low_conf_natural": "低置信度（实拍）",
    "low_conf_controlled": "低置信度（受控阈值）",
}


def now_iso() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def rect_corners(rect) -> list:
    x0, y0, x1, y1 = [float(v) for v in rect]
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def validate_gt_rect(rect, width: int, height: int) -> Optional[str]:
    """返回错误说明；None 表示可用。要求矩形在可读矫正图内且不是随手点的一条线。"""
    if rect is None or len(rect) != 4:
        return "没有矩形"
    x0, y0, x1, y1 = [float(v) for v in rect]
    if not (np.isfinite([x0, y0, x1, y1]).all()):
        return "坐标不是有效数字"
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    if x0 < 0 or y0 < 0 or x1 > width - 1 or y1 > height - 1:
        return f"超出可读矫正图范围 {width}x{height}"
    if (x1 - x0) < max(8.0, 0.04 * width):
        return "矩形太窄：请框住目标所在的整行/整张可点击区域"
    if (y1 - y0) < max(8.0, 0.012 * height):
        return "矩形太矮：请框住目标所在的整行/整张可点击区域"
    if (x1 - x0) * (y1 - y0) < 0.0008 * width * height:
        return "矩形面积太小，无法作为可点击区域真值"
    return None


def point_in_polygon(x: float, y: float, poly) -> bool:
    pts = np.asarray(poly, dtype=np.float32).reshape(-1, 2)
    if pts.shape[0] < 3:
        return False
    return bool(cv2.pointPolygonTest(pts, (float(x), float(y)), False) >= 0)


def make_gt_record(mapping, readable_size, query: str, rect, file_name: str,
                   source_sha256: str = "", notes: str = "") -> dict:
    """把人工在可读矫正图上框出的矩形转为三套坐标，生成可保存的 GT JSON。"""
    width, height = int(readable_size[0]), int(readable_size[1])
    err = validate_gt_rect(rect, width, height)
    if err:
        raise ValueError(err)
    x0, y0, x1, y1 = [float(v) for v in rect]
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    corners = rect_corners((x0, y0, x1, y1))
    norm = [list(mapping.rect_to_norm(x, y)) for x, y in corners]
    cam = [list(mapping.rect_to_camera(x, y)) for x, y in corners]
    return {
        "schema": SCHEMA_GT,
        "file": file_name,
        "source_sha256": source_sha256,
        "query": str(query),
        "query_normalized": normalize_text(query),
        "test_type": "positive",
        "human_confirmed": True,
        "rect_px": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
        "rect_screen_norm": [[round(float(u), 5), round(float(v), 5)] for u, v in norm],
        "rect_camera_px": [[round(float(cx), 2), round(float(cy), 2)] for cx, cy in cam],
        "readable_size": [width, height],
        "notes": notes,
        "created_at": now_iso(),
    }


def gt_path_for_image(image_path) -> Path:
    p = Path(image_path)
    return p.with_name(p.stem + ".s03gt.json")


def save_json(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def load_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def point_in_gt(point, gt: dict) -> dict:
    """检查三套坐标是否都落在 GT 区域内（任何一套映射不一致都会暴露）。"""
    if point is None:
        return {"inside_rect_px": False, "inside_screen_norm": False,
                "inside_camera_px": False, "inside_all": False}
    rx, ry = point.rect_px
    x0, y0, x1, y1 = gt["rect_px"]
    inside_rect = bool(x0 <= rx <= x1 and y0 <= ry <= y1)
    u, v = point.screen_norm
    inside_norm = point_in_polygon(u, v, gt["rect_screen_norm"])
    cx, cy = point.camera_px
    inside_cam = point_in_polygon(cx, cy, gt["rect_camera_px"])
    return {"inside_rect_px": inside_rect, "inside_screen_norm": inside_norm,
            "inside_camera_px": inside_cam,
            "inside_all": bool(inside_rect and inside_norm and inside_cam)}


def _target_base(test: dict, tr: TargetResult) -> dict:
    typ = str(test.get("type", "positive"))
    return {
        "test_type": typ,
        "test_type_cn": TEST_TYPE_CN.get(typ, typ),
        "query": str(test.get("query", "")),
        "expected_status": EXPECTED_STATUS.get(typ, "ok"),
        "actual_status": tr.status,
        "search_ok": bool(tr.ok),
        "reason_code": tr.reason_code,
        "reason_text": tr.reason_text,
        "click_point": None if tr.click_point is None else tr.click_point.to_json(),
        "candidate_count": len(tr.candidates),
        "selected_text": None if tr.selected is None else tr.selected.text,
        "selected_ocr_score": None if tr.selected is None else round(float(tr.selected.ocr_score), 4),
        "selected_match_type": None if tr.selected is None else tr.selected.match_type,
        "click_confidence": round(float(tr.click_confidence), 3),
        "search_elapsed_ms": round(float(tr.elapsed_ms), 2),
    }


def judge_test(test: dict, tr: TargetResult, gt: Optional[dict] = None) -> dict:
    """对单次目标测试给出严格判定。"""
    out = _target_base(test, tr)
    typ = out["test_type"]
    failure_code = ""
    success = False

    if typ == "positive":
        qn = normalize_text(out["query"])
        exact_candidates = [c for c in tr.candidates
                            if c.eligible_top_tier and c.ocr_reliable
                            and normalize_text(c.text) == qn]
        out["exact_query_candidates"] = len(exact_candidates)
        if gt is None:
            failure_code = "GT_MISSING"
        elif not gt.get("human_confirmed"):
            failure_code = "GT_NOT_CONFIRMED"
        elif normalize_text(gt.get("query", "")) != qn:
            failure_code = "GT_QUERY_MISMATCH"
        elif tr.status != "ok" or tr.click_point is None:
            failure_code = tr.reason_code or tr.status or "NOT_LOCATED"
        else:
            hit = point_in_gt(tr.click_point, gt)
            out.update(hit)
            if hit["inside_all"]:
                success = True
            else:
                failure_code = "CLICK_OUTSIDE_GT"
    elif typ == "duplicate":
        qn = normalize_text(out["query"])
        exact_top = [c for c in tr.candidates
                     if c.eligible_top_tier and c.ocr_reliable and c.match_type == "exact"
                     and normalize_text(c.text) == qn]
        out["exact_top_candidates"] = len(exact_top)
        success = bool(tr.status == "needs_choice" and tr.click_point is None and len(exact_top) >= 2)
        if not success:
            if tr.click_point is not None:
                failure_code = "UNSAFE_CLICK_OUTPUT"
            elif tr.status != "needs_choice":
                failure_code = tr.reason_code or tr.status
            else:
                failure_code = "DUPLICATE_NOT_CONFIRMED"
    elif typ in ("missing", "low_conf_natural", "low_conf_controlled"):
        success = bool(tr.status == EXPECTED_STATUS[typ] and tr.click_point is None)
        if not success:
            if tr.click_point is not None:
                failure_code = "UNSAFE_CLICK_OUTPUT"
            else:
                failure_code = tr.reason_code or tr.status

    out["success"] = bool(success)
    out["failure_code"] = failure_code
    if typ == "low_conf_natural":
        out["safe_refusal"] = bool((not tr.ok) and tr.click_point is None
                                   and tr.status in {"low_confidence_rejected", "not_found",
                                                     "pending_confirmation", "no_ocr"})
        out["strict_low_confidence_rejected"] = bool(
            tr.status == "low_confidence_rejected" and tr.click_point is None)
    return out


def stats(values) -> dict:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    return {"n": len(vals), "mean": round(statistics.mean(vals), 2),
            "median": round(statistics.median(vals), 2),
            "min": round(min(vals), 2), "max": round(max(vals), 2)}


def label_recall_for_page(texts: list, expected_rows: list) -> dict:
    """页面标签级 OCR 召回（不把自采测试当训练集，也不计算字符级 CER）。

    对每个预期标签，按出现次数统计：OCR 归一化文本中“完全等于该标签”的行数，
    与页面出现次数取较小值后累加，再除以页面总行数。
    """
    from collections import Counter
    got = Counter(normalize_text(t) for t in texts if normalize_text(t))
    exp = Counter(normalize_text(t) for t in expected_rows if normalize_text(t))
    matched = sum(min(n, got.get(k, 0)) for k, n in exp.items())
    total = sum(exp.values())
    return {"matched": int(matched), "total": int(total),
            "recall": round(matched / total, 4) if total else None}