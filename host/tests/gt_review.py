# -*- coding: utf-8 -*-
"""S02-B：四角参考真值人工读数辅助图（仅本机调试用，不上传）。

为每张已检测成功的照片生成一张 2x2 放大图：分别围绕检测到的 TL/TR/BR/BL
四个角点裁 180x180 的原始像素块并放大 3 倍，叠加 10px 网格（50px 加粗）和坐标刻度，
再画出检测角点（红色十字），供人工目视读出“实际显示区域”的真实角点坐标。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from host.vision.imageio import imread_any
from host.vision.screen_detector import detect_screen, quad_diag

ROOT = Path(__file__).resolve().parents[2]
HALF = 90      # 裁块半径（原图像素）
ZOOM = 3       # 放大倍数
SIZE = HALF * 2 * ZOOM  # 540
NAMES = ["TL", "TR", "BR", "BL"]


def _crop(img, cx, cy):
    h, w = img.shape[:2]
    x0 = int(round(cx)) - HALF
    y0 = int(round(cy)) - HALF
    pad = 200
    big = np.zeros((h + 2 * pad, w + 2 * pad, 3), np.uint8)
    big[pad:pad + h, pad:pad + w] = img
    c = big[y0 + pad:y0 + pad + HALF * 2, x0 + pad:x0 + pad + HALF * 2]
    return c.copy(), x0, y0


def _panel(crop, x0, y0, cx, cy, name):
    p = cv2.resize(crop, (SIZE, SIZE), interpolation=cv2.INTER_NEAREST)
    # 网格
    for gx in range((x0 // 10) * 10, x0 + HALF * 2 + 1, 10):
        if gx < x0:
            continue
        X = (gx - x0) * ZOOM
        if 0 <= X < SIZE:
            col = (0, 170, 0) if gx % 50 == 0 else (0, 90, 0)
            cv2.line(p, (X, 0), (X, SIZE - 1), col, 1)
            if gx % 50 == 0:
                cv2.putText(p, str(gx), (X + 2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
    for gy in range((y0 // 10) * 10, y0 + HALF * 2 + 1, 10):
        if gy < y0:
            continue
        Y = (gy - y0) * ZOOM
        if 0 <= Y < SIZE:
            col = (0, 170, 0) if gy % 50 == 0 else (0, 90, 0)
            cv2.line(p, (0, Y), (SIZE - 1, Y), col, 1)
            if gy % 50 == 0:
                cv2.putText(p, str(gy), (2, Y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
    # 检测角点（红）
    px = int(round((cx - x0) * ZOOM))
    py = int(round((cy - y0) * ZOOM))
    cv2.drawMarker(p, (px, py), (0, 0, 255), cv2.MARKER_CROSS, 26, 1, cv2.LINE_AA)
    cv2.putText(p, f"{name} det=({cx:.1f},{cy:.1f})", (6, SIZE - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1, cv2.LINE_AA)
    return p


def build(img_path: Path, corners, out_path: Path):
    img = imread_any(str(img_path))
    panels = []
    for name, (cx, cy) in zip(NAMES, corners):
        crop, x0, y0 = _crop(img, cx, cy)
        panels.append(_panel(crop, x0, y0, cx, cy, name))
    top = np.hstack([panels[0], panels[1]])
    bot = np.hstack([panels[2], panels[3]])
    m = np.vstack([top, bot])
    head = np.zeros((26, m.shape[1], 3), np.uint8)
    cv2.putText(head, f"{img_path.name}   (green grid 10px, bright 50px; red cross = detector corner)",
                (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    out = np.vstack([head, m])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), out, [cv2.IMWRITE_PNG_COMPRESSION, 4])
    return out_path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "data" / "s02b" / "real"))
    ap.add_argument("--out", default=str(ROOT / "logs" / "s02b_gt_review"))
    ap.add_argument("--only", default="", help="逗号分隔文件名，留空=目录内所有检测成功的图")
    args = ap.parse_args(argv)
    d = Path(args.dir)
    outd = Path(args.out)
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    info = {}
    for p in sorted(d.glob("*.jpg")):
        if only and p.name not in only:
            continue
        img = imread_any(str(p))
        det = detect_screen(img, want_rectified=False)
        if not det.ok or det.corners is None:
            print("skip(no det):", p.name)
            continue
        outp = outd / (p.stem + "_review.png")
        build(p, det.corners, outp)
        info[p.name] = {"corners": [[float(x), float(y)] for x, y in det.corners],
                        "quality": round(float(det.quality), 2)}
        print("ok:", outp.name)
    (outd / "_det_corners.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
