# -*- coding: utf-8 -*-
"""S02 九点校准离线复核工具（本地，不上传）

把 eye_wifi/main/index.html 浏览器端九点算法（colorType / autoPoints /
mapFor / measure）按原有阈值与判定忠实移植到 Python，用于对手机下载的
1600x1200 原图做离线、可重复的误差复核。

用法:
  python tools/verify_calibration.py 图片1.jpg 图片2.jpg ...
  python tools/verify_calibration.py --json logs/out.json 图片1.jpg 图片2.jpg

只读取本机图片，不修改任何图片，不联网，不上传任何数据。
"""
import json
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

MARKERS = [(110, 115), (970, 115), (970, 1805), (110, 1805)]
NAMES = ["红", "绿", "蓝", "黄"]
TARGETS = [(214 + 326 * (i % 3), 390 + 570 * (i // 3)) for i in range(9)]


def js_round(x):
    """Math.round 语义（0.5 向上取整），与浏览器一致。"""
    return math.floor(x + 0.5) if x >= 0 else -math.floor(-x + 0.5)


def color_type_array(rgb):
    """index.html colorType() 的向量化版本，判定顺序与 JS 一致。"""
    r = rgb[..., 0].astype(np.float64)
    g = rgb[..., 1].astype(np.float64)
    b = rgb[..., 2].astype(np.float64)
    out = np.zeros(r.shape, dtype=np.uint8)
    mn = np.minimum(r, g)
    t_red = (r - g > 37) & (r - b > 32) & (r > 1.25 * g) & (r > 1.24 * b)
    t_green = (g - r > 23) & (g - b > 15) & (g > 1.18 * r) & (g > 1.1 * b)
    t_blue = (b - r > 36) & (b - g > 22) & (b > 1.23 * r) & (b > 1.14 * g)
    t_yellow = (mn - b > 37) & (r >= g * 0.86) & (mn > 1.22 * b)
    # 后赋值覆盖前赋值 -> 红 > 绿 > 蓝 > 黄 的优先级与 JS 的 if 链一致
    out[t_yellow] = 4
    out[t_blue] = 3
    out[t_green] = 2
    out[t_red] = 1
    # JS 第一行: 若 r,g,b 都 < 68 直接返回 0（黑色优先于彩色）
    out[(r < 68) & (g < 68) & (b < 68)] = 0
    return out


def dist(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def map_for(pts):
    """index.html mapFor() 的单应性映射，输入 4 个图像坐标 -> 返回投影函数。"""
    if pts is None or len(pts) != 4:
        return None
    turns = []
    for i in range(4):
        x, y = pts[i]
        u, v = pts[(i + 1) % 4]
        a, b = pts[(i + 2) % 4]
        turns.append((u - x) * (b - y) - (v - y) * (a - x))
    s0 = (turns[0] > 0) - (turns[0] < 0)
    for t in turns:
        if ((t > 0) - (t < 0)) != s0 or abs(t) <= 150:
            return None
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts
    a = x1 - x2
    b = x3 - x2
    c = x0 - x1 + x2 - x3
    d = y1 - y2
    e = y3 - y2
    f = y0 - y1 + y2 - y3
    det = a * e - b * d
    if abs(det) < 1e-8:
        return None
    g = (c * e - b * f) / det
    h = (a * f - c * d) / det

    def proj(xx, yy):
        u = (xx - 110) / 860.0
        v = (yy - 115) / 1690.0
        z = 1 + g * u + h * v
        return (
            (x0 + u * (x1 - x0 + g * x1) + v * (x3 - x0 + h * x3)) / z,
            (y0 + u * (y1 - y0 + g * y1) + v * (y3 - y0 + h * y3)) / z,
        )

    return proj


def auto_points(rgb):
    """index.html autoPoints() 的忠实移植。返回 (pts, detail)。"""
    h, w = rgb.shape[:2]
    n = w * h
    labels = color_type_array(rgb)
    best = [[], [], [], []]
    for t in (1, 2, 3, 4):
        mask = labels == t
        if not mask.any():
            continue
        # 与原 scipy.ndimage.label(structure=4 连通) 等价：OpenCV 4 连通域 + 包围盒 + 质心
        num, lab, stats, centro = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=4)
        for idx in range(1, num):
            lo = int(stats[idx, cv2.CC_STAT_LEFT])
            top = int(stats[idx, cv2.CC_STAT_TOP])
            a = int(stats[idx, cv2.CC_STAT_WIDTH])
            b = int(stats[idx, cv2.CC_STAT_HEIGHT])
            hi = lo + a - 1
            bot = top + b - 1
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if area == 0:
                continue
            cx = float(centro[idx][0])
            cy = float(centro[idx][1])
            fill = area / float(a * b)
            if (
                area >= max(10, n / 50000.0)
                and area < n * 0.05
                and fill > 0.30
                and a / b > 0.33
                and a / b < 3.0
                and lo > 0
                and hi < w - 1
                and top > 0
                and bot < h - 1
            ):
                score = area * fill * min(a / b, b / a)
                best[t - 1].append({"xy": (cx, cy), "area": area, "score": score, "fill": fill, "bbox": (lo, top, hi, bot)})
    for v in best:
        v.sort(key=lambda it: -it["score"])
        del v[5:]
    if any(len(v) == 0 for v in best):
        miss = "、".join(NAMES[i] for i, v in enumerate(best) if not v)
        return None, {"miss": miss, "candidates": best}
    found = None
    top_score = -1e10
    for A in best[0]:
        for B in best[1]:
            for C in best[2]:
                for D in best[3]:
                    items = [A, B, C, D]
                    pts = [it["xy"] for it in items]
                    if map_for(pts) is None:
                        continue
                    widths = [dist(pts[i], pts[(i + 1) % 4]) for i in range(4)]
                    ratio = (widths[0] + widths[2]) / (widths[1] + widths[3])
                    areas = [it["area"] for it in items]
                    area = sum(areas) / 4.0
                    expected = widths[0] * widths[1] * 0.01128
                    if ratio < 0.22 or ratio > 1.12:
                        continue
                    if max(areas) / min(areas) > 8:
                        continue
                    if area / expected < 0.19 or area / expected > 4.4:
                        continue
                    s = (
                        math.log(area) * 0.28
                        - 2 * abs(math.log(ratio / 0.509))
                        - 0.7 * abs(math.log(area / expected))
                        - 0.3 * math.log(max(areas) / min(areas))
                    )
                    if s > top_score:
                        top_score = s
                        found = pts
    if found is None:
        return None, {"miss": "四角排列异常", "candidates": best}
    return found, {"miss": None, "score": top_score, "candidates": best}


def measure(rgb, pts):
    """index.html measure() 的忠实移植。返回 9 个点的测量结果。"""
    h, w = rgb.shape[:2]
    proj = map_for(pts)
    if proj is None:
        return None
    gray = (
        rgb[..., 0].astype(np.float64)
        + 2.0 * rgb[..., 1].astype(np.float64)
        + rgb[..., 2].astype(np.float64)
    ) / 4.0
    out = []
    for (x, y) in TARGETS:
        px, py = proj(x, y)
        ax, ay = proj(x - 112, y)
        bx, by = proj(x + 112, y)
        a = math.hypot(bx - ax, by - ay) / 2.0
        cx_, cy_ = proj(x, y - 112)
        dx_, dy_ = proj(x, y + 112)
        b = math.hypot(dx_ - cx_, dy_ - cy_) / 2.0
        r = min(a, b)
        fail = {
            "p": (px, py), "a": a, "b": b, "r": r,
            "center": None, "error": None, "hit": False, "reason": "",
        }
        limit = math.ceil(1.48 * max(a, b))
        X = js_round(px)
        Y = js_round(py)
        if (not math.isfinite(r)) or r < 4 or limit > min(w, h) * 0.35 or X < r or Y < r or X >= w - r or Y >= h - r:
            fail["reason"] = "半径/边界检查失败"
            out.append(fail)
            continue
        L = max(0, X - limit)
        R = min(w - 1, X + limit)
        T = max(0, Y - limit)
        B = min(h - 1, Y + limit)
        win = gray[T:B + 1, L:R + 1]
        mn = float(win.min())
        mx = float(win.max())
        if mx - mn < 50:
            fail["reason"] = "灰度对比不足"
            out.append(fail)
            continue
        thresh = mn + 0.49 * (mx - mn)
        dark = win < thresh
        total = 0.0
        sx = 0.0
        sy = 0.0
        for vi in range(dark.shape[0]):
            row = dark[vi]
            if not row.any():
                continue
            idx = np.nonzero(row)[0]
            left = int(idx[0]) + L
            right = int(idx[-1]) + L
            if right - left > r * 0.23 and right - left < max(a, b) * 2.6:
                count = right - left + 1
                total += count
                sx += count * (left + right) / 2.0
                sy += count * (T + vi)
        fraction = total / (math.pi * a * b)
        if total == 0 or fraction < 0.5 or fraction > 1.58:
            fail["reason"] = "黑圆面积比例异常"
            fail["fraction"] = fraction
            out.append(fail)
            continue
        c = (sx / total, sy / total)
        error = math.hypot(px - c[0], py - c[1])
        out.append({
            "p": (px, py), "a": a, "b": b, "r": r,
            "center": c, "error": error, "hit": bool(error <= 0.5 * r),
            "fraction": fraction, "reason": "",
        })
    return out


def analyze(path):
    started = time.perf_counter()
    with Image.open(path) as im:
        fmt = im.format
        size = im.size
        rgb = np.asarray(im.convert("RGB"))
    decode_s = time.perf_counter() - started
    t0 = time.perf_counter()
    pts, detail = auto_points(rgb)
    checks = measure(rgb, pts) if pts else None
    algo_s = time.perf_counter() - t0
    res = {
        "file": Path(path).name,
        "format": fmt,
        "width": size[0],
        "height": size[1],
        "decode_seconds": decode_s,
        "port_algorithm_seconds": algo_s,
        "found": pts is not None,
        "miss": detail.get("miss"),
        "markers": [list(p) for p in pts] if pts else None,
        "checks": [],
    }
    if checks:
        for i, c in enumerate(checks, start=1):
            res["checks"].append({
                "index": i,
                "target": list(TARGETS[i - 1]),
                "pred": list(c["p"]),
                "center": list(c["center"]) if c["center"] else None,
                "a": c["a"], "b": c["b"], "r": c["r"],
                "error": c["error"],
                "hit": c["hit"],
                "fraction": c.get("fraction"),
                "reason": c["reason"],
            })
    return res


def main(argv):
    json_path = None
    files = []
    it = iter(argv)
    for a in it:
        if a == "--json":
            json_path = next(it)
        else:
            files.append(a)
    results = []
    for f in files:
        r = analyze(f)
        results.append(r)
        print("=" * 64)
        print(f"文件: {r['file']}  {r['format']}  {r['width']}x{r['height']}")
        if not r["found"]:
            print(f"  未找到四角色块: {r['miss']}")
            continue
        mk = r["markers"]
        print("  四角色块中心(红/绿/蓝/黄): " + "  ".join(f"({x:.1f},{y:.1f})" for x, y in mk))
        print("  编号  预测点(px)           实测圆心(px)        误差px   半径r   0.5r    命中")
        for c in r["checks"]:
            cen = c["center"]
            cen_s = f"({cen[0]:7.1f},{cen[1]:7.1f})" if cen else "(  未测到   )"
            err_s = f"{c['error']:6.2f}" if c["error"] is not None else "  --  "
            print(
                f"   {c['index']}   ({c['pred'][0]:6.1f},{c['pred'][1]:6.1f})   {cen_s}   {err_s}   {c['r']:5.1f}   {0.5*c['r']:5.1f}   {'命中' if c['hit'] else '未命中'}"
                + (f"  [{c['reason']}]" if c["reason"] else "")
            )
        errs = [c["error"] for c in r["checks"] if c["error"] is not None]
        hits = sum(1 for c in r["checks"] if c["hit"])
        if errs:
            print(f"  命中 {hits}/9；误差 平均 {sum(errs)/len(errs):.2f}px，最大 {max(errs):.2f}px，最小 {min(errs):.2f}px")
        print(f"  本机 Python 移植耗时: {r['port_algorithm_seconds']*1000:.1f} ms (仅参考，浏览器未显示耗时)")
    if json_path:
        p = Path(json_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写入 {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
