# -*- coding: utf-8 -*-
"""PhoneBot S02-B：可视化调试报告生成器（本地离线，不上传图片）。

对单张照片或一个目录执行普通手机屏幕检测，生成可直接用浏览器打开的
自包含 HTML 调试页面，展示：
  1. 摄像头原始图像
  2. 边缘检测结果
  3. 候选区域 / 屏幕轮廓 / 四个角点 / 屏幕中心叠加图
  4. 透视矫正后的屏幕图像
  5. 检测质量、耗时、成功状态、失败原因和坐标映射信息

只读取原始照片，不修改或覆盖原始文件。输出默认保存在 logs/s02b_debug/。

用法（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m host.ui.debug_report --input data\\s02b\\synthetic
  .venv\\Scripts\\python.exe -m host.ui.debug_report --input data\\s02b\\real --open
"""

from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import os
from pathlib import Path
from typing import Iterable, Optional

import cv2
import numpy as np

from ..vision.coordinates import ScreenMapping
from ..vision.imageio import imread_any
from ..vision.screen_detector import DetectConfig, ScreenDetection, detect_screen
from .overlay import (
    annotate_rectified,
    draw_detection_overlay,
    draw_edges_image,
    encode_image_data_url,
)

ROOT = Path(__file__).resolve().parents[2]

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp"}


def _fit_width(img: np.ndarray, max_width: int) -> np.ndarray:
    h, w = img.shape[:2]
    if w <= max_width:
        return img.copy()
    s = max_width / float(w)
    return cv2.resize(img, (max(1, int(round(w * s))), max(1, int(round(h * s)))),
                      interpolation=cv2.INTER_AREA)


def _collect_images(inputs: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    seen: set[str] = set()
    for p in inputs:
        p = Path(p)
        if p.is_dir():
            cand = sorted(q for q in p.iterdir()
                          if q.is_file() and q.suffix.lower() in IMG_EXTS
                          and not q.name.startswith("_"))
        else:
            cand = [p]
        for q in cand:
            if q.suffix.lower() not in IMG_EXTS:
                continue
            rp = str(q.resolve())
            if rp not in seen:
                seen.add(rp)
                files.append(q)
    return files


def _badge_ok(ok: bool) -> str:
    return "ok" if ok else "fail"


def _status_text(det: ScreenDetection) -> str:
    return "检测成功" if det.ok else f"检测失败（{det.reason_code}）"


def _fmt(value, nd: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{nd}f}"
    except (TypeError, ValueError):
        return str(value)


def analyze_image(path: Path, cfg: Optional[DetectConfig] = None,
                  max_width: int = 960) -> dict:
    """分析单张图片，返回结构化记录与可视化 data URL（不写文件）。"""
    cfg = cfg or DetectConfig()
    img = imread_any(path)
    if img is None:
        det = detect_screen(None, cfg=cfg, want_rectified=True, keep_candidates=True,
                            want_debug=True)
        rec = {
            "file": path.name,
            "path": str(path),
            "width": None,
            "height": None,
            "detection": det.to_json(),
            "mapping": None,
            "images": {},
        }
        return rec

    det = detect_screen(img, cfg=cfg, want_rectified=True, keep_candidates=True,
                        want_debug=True)
    original = _fit_width(img, max_width)
    edges = draw_edges_image(det, max_width=max_width)
    overlay = draw_detection_overlay(img, det, max_width=max_width)
    rect = None
    if det.ok and det.rectified is not None:
        rect = annotate_rectified(det.rectified, max_edge=min(max_width, 960))

    mapping_info = None
    mapping = None
    if det.ok:
        mapping = ScreenMapping.from_detection(det)
        mapping_info = mapping.info()

    images = {
        "original": encode_image_data_url(original, ".jpg", 86),
        "edges": encode_image_data_url(edges, ".png"),
        "overlay": encode_image_data_url(overlay, ".jpg", 86),
        "rectified": encode_image_data_url(rect, ".jpg", 88) if rect is not None else "",
    }
    thumb = _fit_width(overlay, 480)
    thumb_url = encode_image_data_url(thumb, ".jpg", 76)

    rec = {
        "file": path.name,
        "path": str(path.resolve()),
        "width": int(img.shape[1]),
        "height": int(img.shape[0]),
        "detection": det.to_json(),
        "mapping": mapping_info,
        "images": images,
        "thumb": thumb_url,
    }
    return rec


_CSS = """
:root { --bg:#0f1115; --panel:#171a21; --panel2:#1e222b; --text:#e8ecf3;
        --muted:#9aa4b2; --line:#2b3240; --green:#45d66b; --red:#ff5c5c;
        --yellow:#ffd34d; --blue:#57a8ff; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--text);
       font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif; }
a { color: var(--blue); text-decoration: none; }
a:hover { text-decoration: underline; }
.wrap { max-width: 1500px; margin: 0 auto; padding: 22px; }
h1 { margin: 0 0 6px; font-size: 26px; }
h2 { margin: 0 0 12px; font-size: 17px; }
.sub { color: var(--muted); font-size: 13px; line-height: 1.7; }
.topbar { display:flex; justify-content:space-between; align-items:flex-start;
          gap:16px; margin-bottom:18px; flex-wrap:wrap; }
.btn { display:inline-block; border:1px solid var(--line); background:var(--panel2);
       color:var(--text); padding:8px 14px; border-radius:8px; font-size:14px; }
.btn:hover { border-color:var(--blue); text-decoration:none; }
.pill { display:inline-block; padding:6px 12px; border-radius:999px;
        font-weight:700; font-size:14px; }
.pill.ok { background:rgba(69,214,107,.16); color:var(--green);
           border:1px solid rgba(69,214,107,.5); }
.pill.fail { background:rgba(255,92,92,.15); color:var(--red);
             border:1px solid rgba(255,92,92,.5); }
.grid { display:grid; gap:14px; }
.stats { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); margin-bottom:18px; }
.card { background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:14px; }
.stat .label { color:var(--muted); font-size:12px; margin-bottom:5px; }
.stat .value { font-size:21px; font-weight:700; }
.stat .value.small { font-size:15px; line-height:1.45; }
.panels { grid-template-columns: repeat(2, minmax(0, 1fr)); }
@media (max-width: 980px) { .panels { grid-template-columns: 1fr; } }
.panel { background:var(--panel); border:1px solid var(--line); border-radius:12px;
         padding:12px; overflow:hidden; }
.panel h2 .tag { font-size:12px; color:var(--muted); font-weight:400; margin-left:8px; }
.panel img { width:100%; height:auto; display:block; border-radius:8px;
             background:#050608; border:1px solid #262c38; }
.empty { padding:80px 10px; text-align:center; color:var(--muted); border-radius:8px;
         background:#0a0c10; border:1px dashed #333c4d; }
.legend { display:flex; flex-wrap:wrap; gap:14px; margin:10px 0 16px;
          font-size:13px; color:var(--muted); }
.dot { display:inline-block; width:11px; height:11px; border-radius:50%;
       margin-right:5px; vertical-align:middle; }
table { width:100%; border-collapse:collapse; font-size:13px; }
th, td { border-bottom:1px solid var(--line); padding:8px 7px; text-align:left; }
th { color:var(--muted); font-weight:500; }
code { background:#0c0e12; padding:2px 5px; border-radius:4px; }
details { margin-top:14px; }
summary { cursor:pointer; color:var(--blue); }
pre { white-space:pre-wrap; word-break:break-word; background:#0c0e12;
      padding:12px; border-radius:8px; border:1px solid var(--line);
      font-size:12px; line-height:1.5; color:#cbd5e1; }
.gallery { grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); }
.shot { background:var(--panel); border:1px solid var(--line); border-radius:12px;
        overflow:hidden; display:flex; flex-direction:column; }
.shot img { width:100%; height:auto; display:block; background:#050608; }
.shot .body { padding:12px 13px 14px; }
.shot .name { font-weight:700; word-break:break-all; margin-bottom:8px; }
.shot .meta { color:var(--muted); font-size:12px; line-height:1.7; margin:7px 0 10px; }
.shot .reason { color:var(--red); font-size:12px; margin-bottom:8px; word-break:break-word; }
.row { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-top:8px; }
"""


def _side_by_side_links(out_dir: Path, name: str) -> str:
    return ""


def render_detail_html(rec: dict, back_href: str = "index.html") -> str:
    det = rec["detection"]
    ok = bool(det.get("ok"))
    cls = _badge_ok(ok)
    reasons = det.get("reason_text") or ""
    center = det.get("center")
    center_txt = "—" if not center else f"({center[0]:.1f}, {center[1]:.1f})"
    norm = det.get("center_normalized") or [None, None]
    norm_txt = "—" if norm[0] is None else f"({norm[0]:.3f}, {norm[1]:.3f})"
    qlevel = det.get("quality_level") or "无"
    size_txt = "—"
    if rec.get("width") and rec.get("height"):
        size_txt = f"{rec['width']} × {rec['height']}"

    imgs = rec.get("images", {})
    panels = []
    for key, title, tag in [
        ("original", "1. 摄像头原始图像", "不修改原文件"),
        ("edges", "2. 边缘检测结果", "Canny（工作分辨率）"),
        ("overlay", "3. 轮廓、角点与中心", "黄=候选 绿=屏幕 红=四角 蓝=中心"),
    ]:
        url = imgs.get(key, "")
        if url:
            body = f'<img src="{url}" alt="{html.escape(title)}">'
        else:
            body = '<div class="empty">无图像</div>'
        panels.append(
            f'<section class="panel"><h2>{html.escape(title)} <span class="tag">{html.escape(tag)}</span></h2>{body}</section>'
        )
    rect_url = imgs.get("rectified", "")
    if rect_url:
        rect_body = f'<img src="{rect_url}" alt="透视矫正图">'
    elif ok:
        rect_body = '<div class="empty">矫正图未生成</div>'
    else:
        rect_body = '<div class="empty">检测失败，未生成透视矫正图</div>'
    panels.append(
        f'<section class="panel"><h2>4. 透视矫正后的屏幕画面 <span class="tag">独立裁剪，不覆盖原图</span></h2>{rect_body}</section>'
    )

    corners_rows = ""
    if ok and det.get("corners"):
        labels = ["TL（左上）", "TR（右上）", "BR（右下）", "BL（左下）"]
        norms = [(0, 0), (1, 0), (1, 1), (0, 1)]
        for lab, c, n in zip(labels, det["corners"], norms):
            corners_rows += (f"<tr><td>{lab}</td><td>({c[0]:.2f}, {c[1]:.2f})</td>"
                             f"<td>({n[0]}, {n[1]})</td></tr>")
    else:
        corners_rows = '<tr><td colspan="3">检测失败，没有输出角点坐标</td></tr>'

    diag_txt = html.escape(json.dumps({
        "detection": {k: v for k, v in det.items() if k not in ("config",)},
        "mapping": rec.get("mapping"),
    }, ensure_ascii=False, indent=2))
    reason_block = ""
    if not ok:
        reason_block = (f'<div class="card" style="border-color:rgba(255,92,92,.55); margin-bottom:16px;">'
                        f'<h2 style="color:var(--red);">失败原因</h2>'
                        f'<div><code>{html.escape(str(det.get("reason_code", "")))}</code> '
                        f'{html.escape(reasons)}</div></div>')

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>S02-B 调试 · {html.escape(rec['file'])}</title>
<style>{_CSS}</style></head>
<body><div class="wrap">
<div class="topbar">
  <div>
    <h1>S02-B 普通手机屏幕检测 · 调试详情</h1>
    <div class="sub">文件：<b>{html.escape(rec['file'])}</b>　|　原图尺寸：{size_txt}　|　只读分析，原始照片未被修改</div>
  </div>
  <div class="row"><a class="btn" href="{html.escape(back_href)}">← 返回总览</a></div>
</div>

<div class="grid stats">
  <div class="card stat"><div class="label">当前检测是否成功</div>
    <div class="value"><span class="pill {cls}">{html.escape(_status_text_from(det))}</span></div></div>
  <div class="card stat"><div class="label">检测质量评分</div>
    <div class="value">{_fmt(det.get('quality'), 1)} <span class="sub">/ 100（{html.escape(qlevel)}）</span></div></div>
  <div class="card stat"><div class="label">算法处理耗时</div>
    <div class="value">{_fmt(det.get('elapsed_ms'), 1)} ms</div></div>
  <div class="card stat"><div class="label">屏幕中心（摄像头 px）</div>
    <div class="value small">{center_txt}</div></div>
  <div class="card stat"><div class="label">屏幕中心（归一化）</div>
    <div class="value small">{norm_txt}</div></div>
  <div class="card stat"><div class="label">倾角 / 宽高比</div>
    <div class="value small">{_fmt(det.get('tilt_deg'), 2)}° / {_fmt(det.get('aspect'), 3)}</div></div>
</div>

{reason_block}

<div class="legend">
  <span><span class="dot" style="background:#ffd34d"></span>黄色：候选区域</span>
  <span><span class="dot" style="background:#45d66b"></span>绿色：识别成功的屏幕轮廓</span>
  <span><span class="dot" style="background:#ff3c3c"></span>红色：屏幕四个角点</span>
  <span><span class="dot" style="background:#57a8ff"></span>蓝色：屏幕中心</span>
</div>

<div class="grid panels">{''.join(panels)}</div>

<div class="card" style="margin-top:16px;">
  <h2>结果与坐标映射</h2>
  <table>
    <tr><th>项目</th><th>值</th></tr>
    <tr><td>检测状态</td><td>{html.escape(_status_text_from(det))}</td></tr>
    <tr><td>失败原因（成功时为空）</td><td>{html.escape(det.get('reason_code', ''))} {html.escape(reasons)}</td></tr>
    <tr><td>处理耗时</td><td>{_fmt(det.get('elapsed_ms'), 2)} ms</td></tr>
    <tr><td>屏幕倾角</td><td>{_fmt(det.get('tilt_deg'), 2)}°（顺时针为正，仅表示摄像头画面中的旋转）</td></tr>
    <tr><td>屏幕宽高比</td><td>{_fmt(det.get('aspect'), 4)}（长边 / 短边）</td></tr>
    <tr><td>屏幕面积占全图</td><td>{_fmt((det.get('area_ratio') or 0) * 100.0, 2)}%</td></tr>
    <tr><td>矫正图尺寸</td><td>{html.escape(str(det.get('rectified_size') or '—'))}</td></tr>
    <tr><td>屏幕中心（摄像头 px）</td><td>{center_txt}</td></tr>
    <tr><td>屏幕中心（归一化 0–1）</td><td>{norm_txt}</td></tr>
  </table>
</div>

<div class="card" style="margin-top:16px;">
  <h2>屏幕四角坐标</h2>
  <table><tr><th>角点</th><th>摄像头像素坐标 (x, y)</th><th>屏幕归一化坐标 (u, v)</th></tr>{corners_rows}</table>
  <div class="sub" style="margin-top:8px;">归一化坐标约定：左上 (0,0)、右上 (1,0)、右下 (1,1)、左下 (0,1)，中心 (0.5,0.5)。</div>
</div>

<details class="card" style="margin-top:16px;">
  <summary>展开诊断信息（算法内部数据）</summary>
  <pre>{diag_txt}</pre>
</details>

<div class="sub" style="margin-top:18px;">
  提示：此页面只用于本地调试；请勿把原始照片、调试截图或包含隐私的页面内容上传到 GitHub。
</div>
</div></body></html>
"""


def _status_text_from(det: dict) -> str:
    if det.get("ok"):
        return "检测成功"
    return f"检测失败（{det.get('reason_code', '')}）"


def render_index_html(records: list, out_dir: Path) -> str:
    ok_n = sum(1 for r in records if r["detection"].get("ok"))
    fail_n = len(records) - ok_n
    cards = []
    for i, r in enumerate(records):
        det = r["detection"]
        ok = bool(det.get("ok"))
        cls = _badge_ok(ok)
        detail_href = f"detail_{i:04d}.html"
        center = det.get("center")
        center_txt = "—" if not center else f"({center[0]:.1f}, {center[1]:.1f})"
        reason = "" if ok else f'<div class="reason">{html.escape(det.get("reason_code", ""))} · {html.escape(det.get("reason_text", ""))}</div>'
        thumb = r.get("thumb") or r.get("images", {}).get("overlay", "")
        thumb_html = (f'<img src="{thumb}" alt="叠加图">' if thumb else
                      '<div class="empty" style="margin:10px;">无法预览</div>')
        cards.append(f"""
<a class="shot" href="{detail_href}" style="color:inherit;text-decoration:none;">
  {thumb_html}
  <div class="body">
    <div class="name">{html.escape(r['file'])}</div>
    <div class="row"><span class="pill {cls}">{html.escape(_status_text_from(det))}</span>
      <span class="sub">Q={_fmt(det.get('quality'), 1)} · {_fmt(det.get('elapsed_ms'), 1)} ms</span></div>
    {reason}
    <div class="meta">中心：{center_txt}<br>倾角：{_fmt(det.get('tilt_deg'), 2)}°　宽高比：{_fmt(det.get('aspect'), 3)}</div>
  </div>
</a>""")
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhoneBot S02-B 可视化调试总览</title>
<style>{_CSS}</style></head>
<body><div class="wrap">
<div class="topbar">
  <div>
    <h1>PhoneBot S02-B 普通手机屏幕检测 · 可视化调试总览</h1>
    <div class="sub">生成时间：{now}　|　图片数：{len(records)}　|　成功：{ok_n}　|　失败：{fail_n}<br>
    点击任意卡片查看：原图、边缘图、屏幕轮廓/四角/中心、透视矫正图、质量评分、耗时与失败原因。</div>
  </div>
</div>
<div class="legend">
  <span><span class="dot" style="background:#ffd34d"></span>黄色：候选区域</span>
  <span><span class="dot" style="background:#45d66b"></span>绿色：识别成功的屏幕轮廓</span>
  <span><span class="dot" style="background:#ff3c3c"></span>红色：四个角点</span>
  <span><span class="dot" style="background:#57a8ff"></span>蓝色：屏幕中心</span>
</div>
<div class="grid gallery">{''.join(cards)}</div>
<div class="sub" style="margin-top:18px;">注意：本页仅用于本地调试与人工检查，不要上传原始照片、调试页面或包含隐私的截图。</div>
</div></body></html>
"""


def generate_debug_report(inputs: Iterable[Path], out_dir: Path,
                          cfg: Optional[DetectConfig] = None,
                          max_width: int = 960) -> dict:
    cfg = cfg or DetectConfig()
    files = _collect_images(inputs)
    if not files:
        raise ValueError("没有找到可处理的图片文件")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    records = []
    for p in files:
        rec = analyze_image(p, cfg=cfg, max_width=max_width)
        records.append(rec)

    for i, rec in enumerate(records):
        detail = render_detail_html(rec, back_href="index.html")
        (out_dir / f"detail_{i:04d}.html").write_text(detail, encoding="utf-8")

    index_html = render_index_html(records, out_dir)
    index_path = out_dir / "index.html"
    index_path.write_text(index_html, encoding="utf-8")

    manifest = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "out_dir": str(out_dir.resolve()),
        "n": len(records),
        "n_ok": sum(1 for r in records if r["detection"].get("ok")),
        "n_failed": sum(1 for r in records if not r["detection"].get("ok")),
        "items": [{k: v for k, v in r.items() if k not in ("images", "thumb")} for r in records],
    }
    (out_dir / "debug_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "index": str(index_path.resolve()),
        "out_dir": str(out_dir.resolve()),
        "n": len(records),
        "n_ok": manifest["n_ok"],
        "n_failed": manifest["n_failed"],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 S02-B 普通手机屏幕检测可视化调试页面")
    ap.add_argument("--input", required=True, nargs="+",
                    help="图片路径或图片目录，可一次给多个")
    ap.add_argument("--out", default=str(ROOT / "logs" / "s02b_debug"),
                    help="输出目录（默认 logs\\s02b_debug）")
    ap.add_argument("--max-width", type=int, default=960, help="页面中图像最大宽度")
    ap.add_argument("--open", action="store_true", help="生成后用默认浏览器打开总览页")
    args = ap.parse_args(argv)

    inputs = [Path(x) for x in args.input]
    res = generate_debug_report(inputs, Path(args.out), max_width=args.max_width)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if args.open:
        try:
            os.startfile(res["index"])  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            print("自动打开浏览器失败，请手动打开:", res["index"], "|", e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
