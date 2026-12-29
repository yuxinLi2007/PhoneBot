# -*- coding: utf-8 -*-
"""PhoneBot S03-B：OCR 目标文字搜索、置信度过滤与可点击区域估计。

设计原则（宁可不点，也不乱点）：
  - 完全匹配 > 包含匹配 > 可控模糊匹配；只在高等级匹配内部判断重复，避免“设置”把
    “完成 iPhone 设置”也当成同级重复，同时保留所有匹配供界面展示。
  - OCR 置信度低于 min_ocr_score 时返回 low_confidence_rejected，不输出点击坐标。
  - 多个同级可靠候选返回 needs_choice，列出全部候选，不擅自选一个。
  - 不把所有文字中心都当按钮中心：列表行、桌面图标标签、顶部标题分别判断；
    无法可靠判断时返回 pending_confirmation，不给出最终点击坐标。
  - 任何最终点击坐标都同时给出 camera_px / rect_px(可读矫正图) / screen_norm 三套坐标。
"""
from __future__ import annotations

import difflib
import math
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from .mapping import TargetPoint
from .pipeline import ScreenOcrResult, ScreenTextLine


@dataclass
class MatchConfig:
    min_ocr_score: float = 0.55          # 低于该值不输出点击坐标（低置信度拒绝）
    fuzzy_threshold: float = 0.72        # 模糊匹配门槛（0~1，越大越严格）
    fuzzy_min_len: int = 2               # 单字查询只做完全/包含匹配
    allow_plain_text_center: bool = False  # 默认不把普通文字中心当成按钮中心
    heading_y_ratio: float = 0.20        # 顶部该比例范围内的大字视为导航标题
    min_list_rows: int = 3               # 推断列表行至少需要的同列文字行数
    row_gap_min_ratio: float = 0.60      # 相邻行距至少是中位行距的多少倍才并入同一段列表
    row_gap_max_ratio: float = 1.60      # 相邻行距至多是中位行距的多少倍才并入同一段列表
    icon_ready_confidence: float = 0.72  # 图标区域视觉检测达到该分数才视为可自动点击
    icon_candidate_confidence: float = 0.55

    def to_dict(self) -> dict:
        return dict(self.__dict__)


# ---------------------------------------------------------------------------
# 文本归一化与匹配
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    """全角转半角、转小写、去掉空白与标点，只保留字母/数字/汉字等。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).casefold()
    return "".join(ch for ch in s if ch.isalnum())


def match_text(query_norm: str, candidate_norm: str, cfg: MatchConfig) -> Optional[tuple]:
    """返回 (match_type, tier, match_score, fuzzy_ratio)，不匹配返回 None。

    tier: 0=完全匹配，1=包含匹配，2=模糊匹配。
    """
    q, c = query_norm, candidate_norm
    if not q or not c:
        return None
    if q == c:
        return ("exact", 0, 1.0, 1.0)
    if len(q) >= 2 and q in c:
        coverage = len(q) / float(len(c))
        return ("contains", 1, round(0.80 + 0.19 * coverage, 4), None)
    if len(c) >= 2 and c in q:
        coverage = len(c) / float(len(q))
        return ("contains", 1, round(0.72 + 0.17 * coverage, 4), None)
    if len(q) >= cfg.fuzzy_min_len and len(c) >= 2:
        ratio = difflib.SequenceMatcher(None, q, c).ratio()
        if ratio >= cfg.fuzzy_threshold:
            return ("fuzzy", 2, round(float(ratio), 4), round(float(ratio), 4))
    return None


# ---------------------------------------------------------------------------
# 目标结果数据结构
# ---------------------------------------------------------------------------

@dataclass
class TargetCandidate:
    line_index: int
    text: str
    ocr_score: float
    match_type: str
    match_score: float
    match_tier: int
    eligible_top_tier: bool
    ocr_reliable: bool
    text_center: TargetPoint
    text_box_rect: list
    text_box_camera: list
    text_box_screen_norm: list
    target_type: str                  # list_row_estimate / button_row_estimate / app_icon_estimate / heading / ocr_text_center
    click_status: str                 # ready / pending_confirmation
    click_point: Optional[TargetPoint]
    click_region_rect: Optional[list]  # [x0,y0,x1,y1] 可读矫正图像素
    click_region_screen_norm: Optional[list]
    click_region_camera: Optional[list]  # 四点
    click_confidence: float
    uncertainty_px: float
    reasons: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "line_index": int(self.line_index),
            "text": self.text,
            "ocr_score": round(float(self.ocr_score), 4),
            "match_type": self.match_type,
            "match_score": round(float(self.match_score), 4),
            "match_tier": int(self.match_tier),
            "eligible_top_tier": bool(self.eligible_top_tier),
            "ocr_reliable": bool(self.ocr_reliable),
            "text_center": self.text_center.to_json(),
            "text_box_rect": [[round(float(x), 2), round(float(y), 2)] for x, y in self.text_box_rect],
            "text_box_camera": [[round(float(x), 2), round(float(y), 2)] for x, y in self.text_box_camera],
            "text_box_screen_norm": [[round(float(u), 5), round(float(v), 5)] for u, v in self.text_box_screen_norm],
            "target_type": self.target_type,
            "click_status": self.click_status,
            "click_point": None if self.click_point is None else self.click_point.to_json(),
            "click_region_rect": None if self.click_region_rect is None else [round(float(v), 2) for v in self.click_region_rect],
            "click_region_screen_norm": None if self.click_region_screen_norm is None else [[round(float(u), 5), round(float(v), 5)] for u, v in self.click_region_screen_norm],
            "click_region_camera": None if self.click_region_camera is None else [[round(float(x), 2), round(float(y), 2)] for x, y in self.click_region_camera],
            "click_confidence": round(float(self.click_confidence), 3),
            "uncertainty_px": round(float(self.uncertainty_px), 2),
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }


@dataclass
class TargetResult:
    query: str
    query_normalized: str
    status: str
    ok: bool
    reason_code: str
    reason_text: str
    candidates: list = field(default_factory=list)   # list[TargetCandidate]，所有匹配（含低置信度）
    selected: Optional[TargetCandidate] = None
    click_point: Optional[TargetPoint] = None
    text_center: Optional[TargetPoint] = None
    target_type: str = ""
    click_confidence: float = 0.0
    warnings: list = field(default_factory=list)
    elapsed_ms: float = 0.0
    config: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {
            "query": self.query,
            "query_normalized": self.query_normalized,
            "status": self.status,
            "ok": bool(self.ok),
            "reason_code": self.reason_code,
            "reason_text": self.reason_text,
            "candidate_count": len(self.candidates),
            "candidates": [c.to_json() for c in self.candidates],
            "selected_index": None if self.selected is None else self.selected.line_index,
            "target_type": self.target_type,
            "text": None if self.selected is None else self.selected.text,
            "ocr_score": None if self.selected is None else round(float(self.selected.ocr_score), 4),
            "click_confidence": round(float(self.click_confidence), 3),
            "click_point": None if self.click_point is None else self.click_point.to_json(),
            "text_center": None if self.text_center is None else self.text_center.to_json(),
            "warnings": list(self.warnings),
            "elapsed_ms": round(float(self.elapsed_ms), 2),
            "config": self.config,
        }


# ---------------------------------------------------------------------------
# 可点击区域估计
# ---------------------------------------------------------------------------

def _line_bbox(line: ScreenTextLine) -> tuple:
    xs = [p[0] for p in line.box_rect]
    ys = [p[1] for p in line.box_rect]
    return min(xs), min(ys), max(xs), max(ys)


def _region_payload(mapping, bbox_rect):
    """把 [x0,y0,x1,y1] 转为屏幕归一化四点与摄像头四点（TL,TR,BR,BL）。"""
    if mapping is None or bbox_rect is None:
        return None, None
    x0, y0, x1, y1 = bbox_rect
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    norm = [list(mapping.rect_to_norm(x, y)) for x, y in corners]
    cam = [list(mapping.rect_to_camera(x, y)) for x, y in corners]
    return norm, cam


def _is_heading(line: ScreenTextLine, w: int, h: int, cfg: MatchConfig) -> bool:
    x0, y0, x1, y1 = _line_bbox(line)
    bh = max(1.0, y1 - y0)
    cy = float(line.center_rect[1])
    return (0.06 * h <= cy <= cfg.heading_y_ratio * h and
            bh >= 0.034 * h and len(normalize_text(line.text)) <= 10)


def _find_list_rows(line: ScreenTextLine, lines: list, w: int, h: int, cfg: MatchConfig) -> dict:
    """判断目标是否属于一个稳定左对齐文字列，并估计所在列表行的可点击区域。

    只做几何/版式推断，不假装理解页面语义：要求至少 3 行同列文字、左边缘对齐、
    行距与字高稳定。满足时认为“文字位于可点击列表行的范围内”，给出整行中心；
    否则返回 ok=False。顶部标题由调用方单独处理。
    """
    x0, y0, x1, y1 = _line_bbox(line)
    bh = max(1.0, y1 - y0)
    cy = float(line.center_rect[1])
    if cy < 0.17 * h or cy > 0.97 * h or bh < 0.014 * h or bh > 0.065 * h:
        return {"ok": False, "reason": "outside_list_body"}
    # 右侧开关文字（如“开/关”）不走左对齐列规则，后续用同行列表行判断
    if (x0 + x1) / 2.0 > 0.60 * w:
        return {"ok": False, "reason": "right_side_control"}

    rows = []
    for i, ln in enumerate(lines):
        lx0, ly0, lx1, ly1 = _line_bbox(ln)
        lbh = max(1.0, ly1 - ly0)
        lcy = float(ln.center_rect[1])
        if lcy < 0.17 * h or lcy > 0.97 * h:
            continue
        if lbh < 0.55 * bh or lbh > 1.8 * bh:
            continue
        if (lx0 + lx1) / 2.0 > 0.60 * w:
            continue
        if abs(lx0 - x0) <= max(0.035 * w, 0.8 * bh):
            rows.append({"index": i, "left": lx0, "cy": lcy, "h": lbh, "line": ln})
    if not any(r["index"] == lines.index(line) for r in rows):
        # 若相同文字对象未按 identity 匹配（极少），至少把目标加入
        rows.append({"index": -1, "left": x0, "cy": cy, "h": bh, "line": line})
    rows.sort(key=lambda r: r["cy"])
    target_pos = min(range(len(rows)), key=lambda i: abs(rows[i]["cy"] - cy))
    if abs(rows[target_pos]["cy"] - cy) > 1.0:
        return {"ok": False, "reason": "row_not_in_column"}

    # 以“中位行距”为基准，只把行距与中位行距接近的相邻行并入同一段：
    # 明显更大的空档（例如列表分组之间的间隔）不并入。这样一行离群值不会
    # 把整列判成“间距不一致”（2026-12-29 合成页诊断：底部一行距离 2.7 倍行距，
    # 旧逻辑把它并入后 gap_cv 0.49 > 0.42，导致同列 7 行全部退化为待确认）。
    gaps = [rows[i + 1]["cy"] - rows[i]["cy"] for i in range(len(rows) - 1)]
    valid_gaps = [g for g in gaps if 1.15 * bh <= g <= 6.2 * bh]
    med_gap = float(np.median(valid_gaps)) if valid_gaps else 0.0
    if med_gap <= 0:
        return {"ok": False, "reason": "column_too_short(0)"}
    gap_lo = max(1.15 * bh, cfg.row_gap_min_ratio * med_gap)
    gap_hi = min(6.2 * bh, cfg.row_gap_max_ratio * med_gap)

    def _linked(g: float) -> bool:
        return gap_lo <= g <= gap_hi

    lo = target_pos
    while lo > 0 and _linked(rows[lo]["cy"] - rows[lo - 1]["cy"]):
        lo -= 1
    hi = target_pos
    while hi + 1 < len(rows) and _linked(rows[hi + 1]["cy"] - rows[hi]["cy"]):
        hi += 1
    segment = rows[lo:hi + 1]
    if len(segment) < cfg.min_list_rows:
        return {"ok": False, "reason": f"column_too_short({len(segment)}<{cfg.min_list_rows})"}

    seg_lefts = [r["left"] for r in segment]
    aligned = float(np.std(seg_lefts)) <= max(0.028 * w, 0.55 * bh)
    seg_gaps = [segment[i + 1]["cy"] - segment[i]["cy"] for i in range(len(segment) - 1)]
    gap_cv = float(np.std(seg_gaps) / max(1e-6, np.mean(seg_gaps)))
    height_cv = float(np.std([r["h"] for r in segment]) / max(1e-6, np.mean([r["h"] for r in segment])))
    consistent = aligned and gap_cv <= 0.42 and height_cv <= 0.45
    if not consistent:
        return {"ok": False, "reason": "column_not_consistent",
                "aligned": aligned, "gap_cv": round(gap_cv, 3), "height_cv": round(height_cv, 3)}

    # 行上下边界取与同一段内相邻列表行的中线；段内不行距规则时退回中位行距
    tpos = target_pos - lo
    up = seg_gaps[tpos - 1] if tpos > 0 else med_gap
    down = seg_gaps[tpos] if tpos < len(seg_gaps) else med_gap
    top = max(0.0, cy - 0.5 * up)
    bottom = min(float(h - 1), cy + 0.5 * down)
    row_x0 = 0.04 * w
    row_x1 = 0.96 * w
    click_x, click_y = 0.5 * w, cy     # 行中心（纵向在行中部，横向取屏幕中线）
    confidence = 0.78 + 0.035 * min(3, len(segment) - 2) + 0.04 * max(0.0, 1.0 - gap_cv)
    confidence = float(np.clip(confidence, 0.0, 0.92))
    return {
        "ok": True,
        "target_type": "list_row_estimate",
        "click_rect": (click_x, click_y),
        "region_rect": [row_x0, top, row_x1, bottom],
        "confidence": confidence,
        "uncertainty_px": 0.18 * (bottom - top),
        "rows": len(segment),
        "gap_cv": round(gap_cv, 3),
        "alignment_px": round(float(np.std([r["left"] for r in segment])), 2),
        "reasons": [f"同列 {len(segment)} 行左边缘对齐，行距稳定", "点击点取列表行中心，而非文字中心"],
    }


def _find_right_control_row(line: ScreenTextLine, lines: list, w: int, h: int, cfg: MatchConfig) -> dict:
    """右侧文字（例如行尾“开/关”）若与一个可靠列表行同高，估计其按钮/行区域。"""
    x0, y0, x1, y1 = _line_bbox(line)
    cx, cy = float(line.center_rect[0]), float(line.center_rect[1])
    if cx <= 0.60 * w:
        return {"ok": False}
    # 找到一个同高、左侧的列表文字行，并验证那一行属于稳定列表列
    best = None
    for ln in lines:
        if ln is line:
            continue
        lx0, ly0, lx1, ly1 = _line_bbox(ln)
        lcx = (lx0 + lx1) / 2.0
        lh = max(1.0, ly1 - ly0)
        if lcx <= 0.60 * w and abs(ln.center_rect[1] - cy) <= max(0.9 * lh, 0.018 * h):
            best = ln
            break
    if best is None:
        return {"ok": False}
    row = _find_list_rows(best, lines, w, h, cfg)
    if not row.get("ok"):
        return {"ok": False}
    x0r, y0r, x1r, y1r = row["region_rect"]
    # 右侧控件所在列约在屏幕右侧 68%~98%，纵向沿用整行区域
    rx0, rx1 = 0.68 * w, 0.98 * w
    click_x = float(np.clip(cx, rx0 + 0.1 * (rx1 - rx0), rx1 - 0.1 * (rx1 - rx0)))
    return {
        "ok": True,
        "target_type": "button_row_estimate",
        "click_rect": (click_x, cy),
        "region_rect": [rx0, y0r, rx1, y1r],
        "confidence": min(0.82, row["confidence"] - 0.03),
        "uncertainty_px": 0.20 * (y1r - y0r),
        "reasons": ["右侧控件与稳定列表行同高；按同行右侧控件区域定位"],
    }


def _detect_icon_above(img_bgr, line: ScreenTextLine, w: int, h: int, cfg: MatchConfig) -> dict:
    """在短标签上方寻找近似方形的图标区域（传统视觉轮廓，不依赖深度学习）。"""
    if img_bgr is None:
        return {"ok": False, "reason": "no_image"}
    x0, y0, x1, y1 = _line_bbox(line)
    bh = max(1.0, y1 - y0)
    bw = max(1.0, x1 - x0)
    cx = float(line.center_rect[0])
    search_h = int(min(7.2 * bh, 0.18 * h))
    win_w = int(min(max(4.6 * bh, 2.8 * bw), 0.28 * w))
    ry1 = int(y1 - max(2.0, 0.15 * bh))
    ry0 = int(ry1 - search_h)
    rx0 = int(cx - win_w / 2.0)
    rx1 = int(rx0 + win_w)
    rx0 = max(0, min(w - win_w - 1, rx0)) if w > win_w + 2 else 0
    rx1 = min(w, rx0 + win_w)
    ry0 = max(0, ry0)
    ry1 = min(h, ry1)
    if ry1 - ry0 < int(2.2 * bh) or rx1 - rx0 < int(2.2 * bh):
        return {"ok": False, "reason": "search_window_too_small"}
    roi = img_bgr[ry0:ry1, rx0:rx1]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    # 背景颜色：取 ROI 四边细条的中位数，适应桌面壁纸/深色背景
    bwid = max(1, min(8, roi.shape[1] // 10))
    bhig = max(1, min(8, roi.shape[0] // 10))
    border = np.concatenate([
        roi[:bhig].reshape(-1, 3), roi[-bhig:].reshape(-1, 3),
        roi[:, :bwid].reshape(-1, 3), roi[:, -bwid:].reshape(-1, 3),
    ], axis=0)
    bg = np.median(border.astype(np.float32), axis=0)
    dist = np.linalg.norm(roi.astype(np.float32) - bg[None, None, :], axis=2)
    edges = cv2.Canny(gray, 35, 100)
    k = max(3, int(round(bh * 0.35)) | 1)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    mask = cv2.morphologyEx(cv2.bitwise_or(edges, (dist > 35).astype(np.uint8) * 255),
                            cv2.MORPH_CLOSE, ker, iterations=1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for cnt in contours:
        bx, by, bw_i, bh_i = cv2.boundingRect(cnt)
        if bw_i < 1.35 * bh or bh_i < 1.35 * bh or bw_i > 6.8 * bh or bh_i > 6.8 * bh:
            continue
        if bw_i > 0.90 * roi.shape[1] or bh_i > 0.92 * roi.shape[0]:
            continue
        aspect = bw_i / float(max(1, bh_i))
        if not (0.55 <= aspect <= 1.80):
            continue
        icx = rx0 + bx + bw_i / 2.0
        bottom = ry0 + by + bh_i
        gap = ry1 - bottom
        if gap < -0.2 * bh or gap > 3.0 * bh:
            continue
        if abs(icx - cx) > max(2.7 * bh, 0.55 * bw):
            continue
        square = 1.0 - min(1.0, abs(math.log(max(aspect, 1e-6))) / 0.65)
        align = 1.0 - min(1.0, abs(icx - cx) / max(1.0, 2.7 * bh))
        gap_sc = 1.0 - min(1.0, max(0.0, gap) / max(1.0, 3.0 * bh))
        contrast = float(np.clip(dist[by:by + bh_i, bx:bx + bw_i].mean() / 55.0, 0.0, 1.0))
        fill = float(cv2.contourArea(cnt) / max(1.0, bw_i * bh_i))
        fill = 1.0 - min(1.0, abs(fill - 0.72) / 0.5)
        score = float(0.30 * square + 0.25 * align + 0.13 * gap_sc + 0.17 * contrast + 0.15 * fill)
        if best is None or score > best["score"]:
            best = {"score": score, "bbox": [rx0 + bx, ry0 + by, rx0 + bx + bw_i, ry0 + by + bh_i],
                    "center": (icx, ry0 + by + bh_i / 2.0), "aspect": aspect}
    if best is None:
        return {"ok": False, "reason": "no_icon_candidate"}
    # 若低于最低候选门槛，不输出候选框
    if best["score"] < cfg.icon_candidate_confidence:
        return {"ok": False, "reason": f"icon_score_low({best['score']:.2f})", "score": best["score"]}
    return {"ok": True, "score": best["score"], "bbox": best["bbox"], "center": best["center"]}


@dataclass
class _Context:
    target_type: str
    click_status: str
    click_rect: Optional[tuple]
    region_rect: Optional[list]
    click_confidence: float
    uncertainty_px: float
    reasons: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def analyze_click_context(line: ScreenTextLine, result: ScreenOcrResult,
                          cfg: MatchConfig) -> _Context:
    """把 OCR 文字行分成列表行 / 右侧控件 / 顶部标题 / 桌面图标标签 / 普通文字。"""
    w, h = (result.mapping.width, result.mapping.height) if result.mapping is not None else (0, 0)
    lines = result.lines
    norm = normalize_text(line.text)

    if _is_heading(line, w, h, cfg):
        return _Context("heading", "pending_confirmation", None, None, 0.0, 0.0,
                        reasons=["位于屏幕顶部的大字，疑似页面导航标题"],
                        warnings=["疑似非可点击标题，未输出点击坐标"])

    row = _find_list_rows(line, lines, w, h, cfg)
    if row.get("ok"):
        return _Context("list_row_estimate", "ready", row["click_rect"], row["region_rect"],
                        row["confidence"], row["uncertainty_px"], reasons=row["reasons"])

    right = _find_right_control_row(line, lines, w, h, cfg)
    if right.get("ok"):
        return _Context("button_row_estimate", "ready", right["click_rect"], right["region_rect"],
                        right["confidence"], right["uncertainty_px"], reasons=right["reasons"])

    # 短标签 + 屏幕中下部：尝试桌面图标（图标在文字标签上方）
    _, by0, _, by1 = _line_bbox(line)
    bh = max(1.0, by1 - by0)
    cy = float(line.center_rect[1])
    if (len(norm) <= 8 and bh <= 0.042 * h and cy >= 0.25 * h):
        ic = _detect_icon_above(result.readable_image, line, w, h, cfg)
        if ic.get("ok"):
            score = float(ic["score"])
            status = "ready" if score >= cfg.icon_ready_confidence else "pending_confirmation"
            region = ic["bbox"]
            click = ic["center"] if status == "ready" else None
            warn = ["图标中心为视觉估算，不是文字中心"]
            if status != "ready":
                warn.append(f"图标检测置信度 {score:.2f} 低于自动点击阈值 {cfg.icon_ready_confidence:.2f}")
            return _Context("app_icon_estimate", status, click, region, score,
                            0.12 * max(region[2] - region[0], region[3] - region[1]),
                            reasons=["标签上方检测到近似方形图标区域"], warnings=warn)
        # 未检测到上方图标时，不能仅凭“短标签位于屏幕中下部”就断言它是桌面图标，
        # 继续按普通文字处理并等待人工确认，避免把普通按钮/说明文字误分类。

    if cfg.allow_plain_text_center:
        click = tuple(line.center_rect)
        return _Context("ocr_text_center", "ready", click, None, 0.6, 0.35 * bh,
                        reasons=["允许文本中心作为点击点（非默认配置）"],
                        warnings=["点击点为 OCR 文字中心，不保证是真实可点击区域"])

    return _Context("ocr_text_center", "pending_confirmation", None, None, 0.0, 0.35 * bh,
                    reasons=["未能判定属于稳定列表行或桌面图标"],
                    warnings=["无法可靠确定可点击区域，未输出点击坐标"])


def _build_candidate(line_index: int, line: ScreenTextLine, match: tuple,
                     eligible: bool, reliable: bool, result: ScreenOcrResult,
                     cfg: MatchConfig) -> TargetCandidate:
    mtype, tier, mscore, _ = match
    ctx = analyze_click_context(line, result, cfg)
    mapping = result.mapping
    click_point = None
    if ctx.click_status == "ready" and ctx.click_rect is not None and mapping is not None:
        click_point = mapping.make_point(*ctx.click_rect)
    reg_norm, reg_cam = _region_payload(mapping, ctx.region_rect)
    return TargetCandidate(
        line_index=line_index, text=line.text, ocr_score=line.score,
        match_type=mtype, match_score=mscore, match_tier=tier,
        eligible_top_tier=bool(eligible), ocr_reliable=bool(reliable),
        text_center=line.point, text_box_rect=list(line.box_rect),
        text_box_camera=list(line.box_camera), text_box_screen_norm=list(line.box_screen_norm),
        target_type=ctx.target_type, click_status=ctx.click_status, click_point=click_point,
        click_region_rect=ctx.region_rect, click_region_screen_norm=reg_norm,
        click_region_camera=reg_cam, click_confidence=ctx.click_confidence,
        uncertainty_px=ctx.uncertainty_px, reasons=ctx.reasons, warnings=ctx.warnings,
    )


def search_target(result: Optional[ScreenOcrResult], query: str,
                  cfg: Optional[MatchConfig] = None) -> TargetResult:
    """在 OCR 结果中搜索目标，并根据置信度/重复/可点击区域给出保守结论。"""
    cfg = cfg or MatchConfig()
    t0 = time.perf_counter()
    q = (query or "").strip()
    qn = normalize_text(q)
    if not qn:
        return TargetResult(q, qn, "invalid_query", False, "INVALID_QUERY", "请输入要查找的目标文字",
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())
    if result is None:
        return TargetResult(q, qn, "no_ocr", False, "NO_OCR_RESULT", "尚未执行 OCR 识别",
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())
    if result.mapping is None or not result.lines:
        reason = result.reason_text or "没有可用的 OCR 文字结果"
        return TargetResult(q, qn, "no_ocr", False, "NO_OCR_RESULT", reason,
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())

    raw_matches = []
    for idx, line in enumerate(result.lines):
        m = match_text(qn, normalize_text(line.text), cfg)
        if m is not None:
            raw_matches.append((idx, line, m))
    if not raw_matches:
        return TargetResult(q, qn, "not_found", False, "NOT_FOUND",
                            f"未找到与“{q}”匹配的 OCR 文字",
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())
    top_tier = min(m[1] for _, _, m in raw_matches)
    top_raw = [(i, l, m) for i, l, m in raw_matches if m[1] == top_tier]
    reliable_top = [(i, l, m) for i, l, m in top_raw if l.score >= cfg.min_ocr_score]

    candidates = []
    for i, l, m in sorted(raw_matches, key=lambda x: (x[2][1], -x[2][2], -x[1].score)):
        is_top = (m[1] == top_tier)
        candidates.append(_build_candidate(i, l, m, is_top,
                                           l.score >= cfg.min_ocr_score, result, cfg))

    if not reliable_top:
        best = candidates[0]
        max_score = max(l.score for _, l, _ in top_raw)
        warnings = ["最高等级匹配全部低于 OCR 置信度门槛，已拒绝输出点击坐标",
                    f"min_ocr_score={cfg.min_ocr_score:.2f}，最高匹配行置信度={max_score:.2f}"]
        return TargetResult(q, qn, "low_confidence_rejected", False, "LOW_CONFIDENCE_REJECTED",
                            "识别置信度不足，已拒绝定位（防止误点）", candidates=candidates,
                            text_center=best.text_center, target_type=best.target_type,
                            warnings=warnings, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                            config=cfg.to_dict())

    # 单字查询不做模糊；重复候选一律列出
    if len(reliable_top) > 1:
        warnings = [f"找到 {len(reliable_top)} 个同等级可靠候选，必须由用户选择，不自动点击"]
        return TargetResult(q, qn, "needs_choice", False, "MULTIPLE_CANDIDATES",
                            f"存在多个匹配目标（{len(reliable_top)} 个），请确认要点击哪一个",
                            candidates=candidates, warnings=warnings,
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())

    i, l, m = reliable_top[0]
    selected = next(c for c in candidates if c.line_index == i)
    warnings = list(selected.warnings)
    if selected.click_status != "ready" or selected.click_point is None:
        return TargetResult(q, qn, "pending_confirmation", False, "CLICK_AREA_UNCERTAIN",
                            f"已识别到“{selected.text}”，但无法可靠确定可点击区域，请人工确认",
                            candidates=candidates, selected=selected, text_center=selected.text_center,
                            target_type=selected.target_type, warnings=warnings,
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())

    if selected.ocr_score < cfg.min_ocr_score:
        return TargetResult(q, qn, "low_confidence_rejected", False, "LOW_CONFIDENCE_REJECTED",
                            "识别置信度不足，已拒绝定位（防止误点）", candidates=candidates,
                            selected=selected, text_center=selected.text_center,
                            target_type=selected.target_type, warnings=warnings,
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())

    return TargetResult(q, qn, "ok", True, "OK", f"已定位“{selected.text}”",
                        candidates=candidates, selected=selected, click_point=selected.click_point,
                        text_center=selected.text_center, target_type=selected.target_type,
                        click_confidence=selected.click_confidence, warnings=warnings,
                        elapsed_ms=(time.perf_counter() - t0) * 1000.0, config=cfg.to_dict())
