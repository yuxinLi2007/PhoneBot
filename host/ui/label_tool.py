# -*- coding: utf-8 -*-
"""PhoneBot S02-B：普通手机屏幕四角人工标注小工具（仅本机 127.0.0.1）。

用途：为真实实拍照片人工标注“实际显示区域”的四个角点，生成
`<照片名>.gt.json`，供 `host.tests.eval_detection` 计算定位误差。

安全边界：
  - 只监听本机 127.0.0.1，不对局域网/公网开放；
  - 只读取指定目录里的照片，绝不修改或覆盖原图；
  - 只写入 `<照片名>.gt.json`，不联网、不上传。

用法（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m host.ui.label_tool --dir data\\s02b\\real --port 8765
然后在电脑浏览器打开：http://127.0.0.1:8765/

标注顺序固定为：左上（TL）→ 右上（TR）→ 右下（BR）→ 左下（BL）。
请沿“实际发光的显示区域”四角点击，不要点手机外壳或保护壳的四角。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp"}


def list_images(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir()
                  if p.is_file() and p.suffix.lower() in IMG_EXTS and not p.name.startswith("_"))


def gt_path_for(root: Path, name: str) -> Path:
    return root / (Path(name).stem + ".gt.json")


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return int(im.width), int(im.height)


def read_gt(root: Path, name: str) -> Optional[dict]:
    p = gt_path_for(root, name)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def save_gt(root: Path, name: str, corners) -> dict:
    path = root / name
    if not path.is_file() or path.suffix.lower() not in IMG_EXTS or Path(name).name != name:
        raise ValueError("图片名称无效")
    if not isinstance(corners, (list, tuple)) or len(corners) != 4:
        raise ValueError("必须正好标注 4 个角点")
    w, h = image_size(path)
    pts = []
    for i, pt in enumerate(corners):
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError(f"第 {i + 1} 个角点格式错误")
        x, y = float(pt[0]), float(pt[1])
        if not (0.0 <= x <= float(w) and 0.0 <= y <= float(h)):
            raise ValueError(f"第 {i + 1} 个角点超出图片范围")
        pts.append([round(x, 2), round(y, 2)])
    data = {
        "image": name,
        "size": [w, h],
        "corners": pts,
        "order": ["TL", "TR", "BR", "BL"],
        "origin": "manual",
        "saved_at": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    gt_path_for(root, name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhoneBot S02-B 四角人工标注</title>
<style>
:root { --bg:#0f1115; --panel:#171a21; --panel2:#202530; --text:#e8ecf3;
        --muted:#98a3b3; --line:#2c3443; --green:#45d66b; --red:#ff5c5c;
        --blue:#57a8ff; --yellow:#ffd34d; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text);
       font-family:"Microsoft YaHei","Segoe UI",Arial,sans-serif; }
.app { display:grid; grid-template-columns:270px minmax(0,1fr); min-height:100vh; }
.side { background:var(--panel); border-right:1px solid var(--line); padding:16px;
        overflow:auto; max-height:100vh; position:sticky; top:0; }
.side h1 { font-size:18px; margin:0 0 6px; }
.side .sub { color:var(--muted); font-size:12px; line-height:1.6; margin-bottom:12px; }
.list { display:flex; flex-direction:column; gap:7px; }
.item { border:1px solid var(--line); border-radius:8px; padding:9px 10px;
        cursor:pointer; background:var(--panel2); font-size:13px; word-break:break-all; }
.item:hover { border-color:var(--blue); }
.item.active { border-color:var(--blue); background:#1c2940; }
.badge { float:right; font-size:11px; padding:2px 7px; border-radius:999px;
         background:#333b49; color:#cbd5e1; margin-left:6px; }
.badge.done { background:rgba(69,214,107,.18); color:var(--green); }
.main { padding:18px 20px 28px; min-width:0; }
.top { display:flex; gap:14px; align-items:flex-start; justify-content:space-between;
       flex-wrap:wrap; margin-bottom:10px; }
.top h2 { margin:0; font-size:20px; }
.tip { color:var(--muted); font-size:13px; line-height:1.65; margin:5px 0 0; }
.toolbar { display:flex; gap:8px; flex-wrap:wrap; margin:12px 0; }
button { border:1px solid var(--line); background:var(--panel2); color:var(--text);
         padding:8px 13px; border-radius:8px; cursor:pointer; font-size:13px; }
button:hover { border-color:var(--blue); }
button.primary { background:#1d4f86; border-color:#2e74bd; }
button.danger { border-color:#744; }
button:disabled { opacity:.45; cursor:not-allowed; }
.workspace { display:grid; grid-template-columns:minmax(0,1fr) 290px; gap:14px; align-items:start; }
@media(max-width:1100px){ .workspace { grid-template-columns:1fr; } }
.canvas-box { background:#080a0e; border:1px solid var(--line); border-radius:12px;
              padding:8px; overflow:auto; }
#mainCanvas { display:block; max-width:100%; height:auto; cursor:crosshair; border-radius:7px;
              touch-action:none; }
.sidepanel { background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:13px; }
.sidepanel h3 { margin:0 0 8px; font-size:14px; }
#mag { width:260px; height:260px; max-width:100%; background:#050608; border:1px solid var(--line);
       border-radius:8px; display:block; margin:0 auto 8px; }
.coords { width:100%; border-collapse:collapse; font-size:12px; margin:10px 0; }
.coords td { padding:5px 4px; border-bottom:1px solid var(--line); }
.coords td:first-child { color:var(--muted); width:70px; }
.msg { min-height:36px; font-size:13px; line-height:1.5; color:var(--muted); margin-top:8px; }
.msg.ok { color:var(--green); }
.msg.err { color:var(--red); }
.legend { display:flex; flex-wrap:wrap; gap:10px; color:var(--muted); font-size:12px; margin-top:8px; }
.dot { display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:4px; }
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <h1>S02-B 四角人工标注</h1>
    <div class="sub">仅本机使用；只写 &lt;照片名&gt;.gt.json，<b>不会修改原始照片</b>。<br>
    照片目录：<code id="dirLabel"></code></div>
    <div id="list" class="list"></div>
  </aside>
  <main class="main">
    <div class="top">
      <div>
        <h2 id="fileName">请选择左侧照片</h2>
        <div class="tip">请沿<b>手机实际发光显示区域</b>的四角标注，不要点外壳/保护壳。<br>
        顺序：<b>左上 TL → 右上 TR → 右下 BR → 左下 BL</b>。可拖动角点，也可用方向键微调（Shift+方向键每次 5px）。</div>
      </div>
    </div>
    <div class="toolbar">
      <button id="undoBtn" onclick="undoPoint()">撤销上一点</button>
      <button id="clearBtn" class="danger" onclick="clearPoints()">清空重标</button>
      <button id="saveBtn" class="primary" onclick="saveLabel(false)">保存标注</button>
      <button id="saveNextBtn" onclick="saveLabel(true)">保存并下一张</button>
    </div>
    <div class="workspace">
      <div class="canvas-box"><canvas id="mainCanvas" tabindex="0"></canvas></div>
      <div class="sidepanel">
        <h3>放大镜（每次移动鼠标自动更新）</h3>
        <canvas id="mag" width="260" height="260"></canvas>
        <div class="sub" id="hoverInfo">把鼠标移到照片上可放大观察边角</div>
        <table class="coords" id="coordsTable">
          <tr><td>TL 左上</td><td id="c0">—</td></tr>
          <tr><td>TR 右上</td><td id="c1">—</td></tr>
          <tr><td>BR 右下</td><td id="c2">—</td></tr>
          <tr><td>BL 左下</td><td id="c3">—</td></tr>
        </table>
        <div class="legend">
          <span><span class="dot" style="background:#ff5c5c"></span>已标注角点</span>
          <span><span class="dot" style="background:#ffd34d"></span>当前选中角点</span>
        </div>
        <div id="msg" class="msg">等待选择照片。</div>
      </div>
    </div>
  </main>
</div>

<script>
let images = [];
let current = null;
let img = null;
let points = [];
let selected = -1;
let dragging = -1;
let hover = null;
const canvas = document.getElementById('mainCanvas');
const ctx = canvas.getContext('2d');
const mag = document.getElementById('mag');
const mctx = mag.getContext('2d');
const labels = ['TL 左上', 'TR 右上', 'BR 右下', 'BL 左下'];
const colors = ['#ff5c5c', '#ff8a4d', '#ff5c5c', '#ff8a4d'];

function setMsg(text, cls='') {
  const el = document.getElementById('msg');
  el.textContent = text;
  el.className = 'msg ' + cls;
}

async function loadImageList(keepName) {
  const r = await fetch('/api/images', {cache:'no-store'});
  const data = await r.json();
  images = data.images || [];
  document.getElementById('dirLabel').textContent = data.dir || '';
  const list = document.getElementById('list');
  list.innerHTML = '';
  images.forEach((it, idx) => {
    const div = document.createElement('div');
    div.className = 'item' + (keepName === it.name ? ' active' : '');
    div.dataset.name = it.name;
    div.innerHTML = `<span class="badge ${it.has_gt ? 'done' : ''}">${it.has_gt ? '已标注' : '未标注'}</span>${escapeHtml(it.name)}`;
    div.onclick = () => selectImage(it.name);
    list.appendChild(div);
  });
  if (keepName) markActive(keepName);
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function markActive(name) {
  document.querySelectorAll('.item').forEach(el => el.classList.toggle('active', el.dataset.name === name));
}

function selectImage(name) {
  const meta = images.find(x => x.name === name);
  if (!meta) return;
  current = meta;
  markActive(name);
  document.getElementById('fileName').textContent = meta.name;
  const im = new Image();
  im.onload = () => {
    img = im;
    canvas.width = im.naturalWidth;
    canvas.height = im.naturalHeight;
    points = (meta.gt_corners || []).map(p => [Number(p[0]), Number(p[1])]);
    selected = points.length ? points.length - 1 : -1;
    dragging = -1;
    updateCoords();
    draw();
    clearMag();
    setMsg(points.length === 4 ? '已加载既有标注，可继续拖动微调后保存。' : '请依次点击左上、右上、右下、左下四个角点。');
    canvas.focus();
  };
  im.onerror = () => setMsg('图片加载失败：' + meta.name, 'err');
  im.src = '/image?name=' + encodeURIComponent(meta.name) + '&t=' + Date.now();
}

function eventToImage(e) {
  const r = canvas.getBoundingClientRect();
  let x = (e.clientX - r.left) * canvas.width / r.width;
  let y = (e.clientY - r.top) * canvas.height / r.height;
  x = Math.max(0, Math.min(canvas.width, x));
  y = Math.max(0, Math.min(canvas.height, y));
  return {x, y, cssScale: canvas.width / r.width};
}

function nearestPoint(x, y, thresholdImgPx) {
  let best = -1, bd = Infinity;
  points.forEach((p, i) => {
    const d = Math.hypot(p[0] - x, p[1] - y);
    if (d < bd) { bd = d; best = i; }
  });
  return bd <= thresholdImgPx ? best : -1;
}

function draw() {
  if (!img) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  if (points.length >= 2) {
    ctx.save();
    ctx.beginPath();
    points.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
    ctx.closePath();
    ctx.fillStyle = 'rgba(69,214,107,0.13)';
    if (points.length === 4) ctx.fill();
    ctx.strokeStyle = '#45d66b';
    ctx.lineWidth = Math.max(2, canvas.width / 400);
    ctx.stroke();
    ctx.restore();
  }
  const r = Math.max(7, canvas.width / 110);
  const lw = Math.max(2, canvas.width / 500);
  ctx.font = `bold ${Math.max(18, canvas.width / 45)}px Microsoft YaHei, Arial`;
  ctx.textBaseline = 'bottom';
  points.forEach((p, i) => {
    const active = i === selected;
    ctx.beginPath();
    ctx.arc(p[0], p[1], r, 0, Math.PI * 2);
    ctx.fillStyle = active ? 'rgba(255,211,77,.25)' : 'rgba(255,92,92,.15)';
    ctx.fill();
    ctx.strokeStyle = active ? '#ffd34d' : '#ff5c5c';
    ctx.lineWidth = lw * (active ? 1.7 : 1.2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(p[0] - r * 1.6, p[1]); ctx.lineTo(p[0] + r * 1.6, p[1]);
    ctx.moveTo(p[0], p[1] - r * 1.6); ctx.lineTo(p[0], p[1] + r * 1.6);
    ctx.stroke();
    const tx = p[0] + r * 1.25;
    const ty = p[1] - r * 1.05;
    ctx.fillStyle = '#111';
    ctx.fillText(labels[i], tx + 2, ty + 2);
    ctx.fillStyle = active ? '#ffd34d' : '#ff6b6b';
    ctx.fillText(labels[i], tx, ty);
  });
}

function drawMagnifier(x, y) {
  if (!img) return;
  const size = 260;
  const halfSrc = 34;
  const sx = x - halfSrc, sy = y - halfSrc, sw = halfSrc * 2, sh = halfSrc * 2;
  mctx.fillStyle = '#050608';
  mctx.fillRect(0, 0, size, size);
  mctx.imageSmoothingEnabled = false;
  mctx.drawImage(img, sx, sy, sw, sh, 0, 0, size, size);
  mctx.strokeStyle = 'rgba(87,168,255,.55)';
  mctx.lineWidth = 1;
  mctx.beginPath();
  mctx.moveTo(size/2, 0); mctx.lineTo(size/2, size);
  mctx.moveTo(0, size/2); mctx.lineTo(size, size/2);
  mctx.stroke();
  mctx.strokeStyle = '#57a8ff';
  mctx.strokeRect(0.5, 0.5, size-1, size-1);
  document.getElementById('hoverInfo').textContent =
    `鼠标位置：(${x.toFixed(1)}, ${y.toFixed(1)})　放大镜显示约 ${sw}×${sh} px`;
}

function clearMag() {
  mctx.fillStyle = '#050608';
  mctx.fillRect(0, 0, mag.width, mag.height);
  mctx.fillStyle = '#637083';
  mctx.font = '14px Microsoft YaHei, Arial';
  mctx.textAlign = 'center';
  mctx.fillText('把鼠标移到照片上', mag.width/2, mag.height/2 - 8);
  mctx.fillText('查看放大细节', mag.width/2, mag.height/2 + 16);
  mctx.textAlign = 'start';
  document.getElementById('hoverInfo').textContent = '把鼠标移到照片上可放大观察边角';
}

canvas.addEventListener('pointerdown', e => {
  if (!img) return;
  canvas.setPointerCapture(e.pointerId);
  const p = eventToImage(e);
  const hit = nearestPoint(p.x, p.y, 20 * p.cssScale);
  if (hit >= 0) {
    selected = hit;
    dragging = hit;
  } else if (points.length < 4) {
    points.push([p.x, p.y]);
    selected = points.length - 1;
    dragging = selected;
  } else {
    setMsg('四个角点已标完；请拖动已有角点或先“撤销/清空”。', 'err');
  }
  hover = {x:p.x, y:p.y};
  updateCoords();
  draw();
  drawMagnifier(p.x, p.y);
  canvas.focus();
});

canvas.addEventListener('pointermove', e => {
  if (!img) return;
  const p = eventToImage(e);
  hover = {x:p.x, y:p.y};
  if (dragging >= 0) {
    points[dragging] = [p.x, p.y];
    selected = dragging;
    updateCoords();
    draw();
  }
  drawMagnifier(p.x, p.y);
});

canvas.addEventListener('pointerup', e => {
  dragging = -1;
  try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
});

canvas.addEventListener('pointerleave', () => { hover = null; clearMag(); });

document.addEventListener('keydown', e => {
  if (!img || selected < 0) return;
  if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)) return;
  e.preventDefault();
  const step = e.shiftKey ? 5 : 1;
  const p = points[selected];
  if (e.key === 'ArrowLeft') p[0] -= step;
  if (e.key === 'ArrowRight') p[0] += step;
  if (e.key === 'ArrowUp') p[1] -= step;
  if (e.key === 'ArrowDown') p[1] += step;
  p[0] = Math.max(0, Math.min(canvas.width, p[0]));
  p[1] = Math.max(0, Math.min(canvas.height, p[1]));
  updateCoords(); draw();
  if (hover) drawMagnifier(hover.x, hover.y);
});

function updateCoords() {
  for (let i = 0; i < 4; i++) {
    const el = document.getElementById('c' + i);
    el.textContent = i < points.length ? `(${points[i][0].toFixed(1)}, ${points[i][1].toFixed(1)})` : '—';
  }
}

function undoPoint() {
  if (!points.length) return;
  points.pop();
  selected = points.length ? points.length - 1 : -1;
  dragging = -1;
  updateCoords(); draw();
  setMsg('已撤销一个角点。');
}

function clearPoints() {
  points = []; selected = -1; dragging = -1;
  updateCoords(); draw();
  setMsg('已清空，请重新按 TL → TR → BR → BL 顺序点击。');
}

async function saveLabel(goNext) {
  if (!current) { setMsg('请先选择左侧照片。', 'err'); return; }
  if (points.length !== 4) {
    setMsg(`当前只标了 ${points.length}/4 个角点，四个角都标完才能保存。`, 'err'); return;
  }
  const r = await fetch('/api/save', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({name: current.name, corners: points})
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { setMsg('保存失败：' + (data.error || r.status), 'err'); return; }
  current.gt_corners = data.corners;
  current.has_gt = true;
  const idx = images.findIndex(x => x.name === current.name);
  if (idx >= 0) {
    images[idx].has_gt = true;
    images[idx].gt_corners = data.corners;
  }
  await loadImageList(current.name);
  setMsg('标注已保存到 ' + (data.gt_file || (current.name.replace(/\.[^.]+$/, '') + '.gt.json')), 'ok');
  if (goNext) {
    const ni = images.findIndex(x => x.name === current.name) + 1;
    if (ni < images.length) selectImage(images[ni].name);
    else setMsg('已保存，已经是最后一张照片。', 'ok');
  }
}

loadImageList().then(() => {
  if (images.length) selectImage(images[0].name);
  else setMsg('目录里没有找到照片。请把实拍原图放进指定目录后刷新页面。', 'err');
});
clearMag();
</script>
</body>
</html>
"""


class LabelHandler(BaseHTTPRequestHandler):
    root: Path = Path(".")

    def log_message(self, fmt, *args):  # noqa: A003
        # 保持终端简洁，不记录图片内容
        if fmt and str(fmt).startswith("GET /api") or str(fmt).startswith("POST /api"):
            super().log_message(fmt, *args)

    def _send_json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _read_request_body(self, max_bytes: int) -> bytes:
        """按 Content-Length 读取请求体；异常时要求关闭连接，避免半包。"""
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length)
        except (TypeError, ValueError) as exc:
            self.close_connection = True
            raise ValueError("无效的 Content-Length") from exc
        if length < 0:
            self.close_connection = True
            raise ValueError("无效的 Content-Length")
        if length > max_bytes:
            self.close_connection = True
            raise ValueError("请求体过大")
        if length == 0:
            return b""
        body = self.rfile.read(length)
        if len(body) != length:
            self.close_connection = True
            raise ValueError("请求体不完整")
        return body

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path == "/":
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/api/images":
            items = []
            for p in list_images(self.root):
                w, h = image_size(p)
                gt = read_gt(self.root, p.name)
                items.append({
                    "name": p.name,
                    "width": w,
                    "height": h,
                    "has_gt": bool(gt and isinstance(gt.get("corners"), list) and len(gt.get("corners")) == 4),
                    "gt_corners": gt.get("corners") if gt else None,
                })
            self._send_json(200, {"dir": str(self.root.resolve()), "images": items})
            return
        if u.path == "/image":
            qs = parse_qs(u.query)
            name = (qs.get("name") or [""])[0]
            p = self.root / name
            allowed = {x.name for x in list_images(self.root)}
            if Path(name).name != name or name not in allowed or not p.is_file():
                self._send_json(404, {"error": "image not found"})
                return
            data = p.read_bytes()
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path != "/api/save":
            try:
                self._read_request_body(1024 * 1024)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(404, {"error": "not found"})
            return
        try:
            raw = self._read_request_body(1024 * 1024)
            if not raw:
                raise ValueError("请求体为空")
            body = json.loads(raw.decode("utf-8"))
            name = body.get("name")
            corners = body.get("corners")
            if not isinstance(name, str):
                raise ValueError("缺少图片名称")
            info = save_gt(self.root, name, corners)
            gt_file = gt_path_for(self.root, name).name
            self._send_json(200, {"ok": True, "gt_file": gt_file, "corners": info["corners"]})
        except Exception as e:  # noqa: BLE001
            self._send_json(400, {"error": str(e)})


def make_server(root: Path, host: str = "127.0.0.1", port: int = 8765,
                quiet: bool = False) -> ThreadingHTTPServer:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"照片目录不存在: {root}")

    class Handler(LabelHandler):
        pass

    Handler.root = root

    class Server(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = Server((host, port), Handler)
    if quiet:
        orig_log = Handler.log_message
        Handler.log_message = lambda *a, **k: None  # type: ignore[assignment]
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="本机四角人工标注工具（只监听 127.0.0.1）")
    ap.add_argument("--dir", required=True, help="照片所在目录，例如 data\\s02b\\real")
    ap.add_argument("--port", type=int, default=8765, help="本机端口，默认 8765")
    ap.add_argument("--open", action="store_true", help="启动后自动打开电脑浏览器")
    args = ap.parse_args(argv)
    root = Path(args.dir)
    if not root.is_absolute():
        root = ROOT / root
    srv = make_server(root, "127.0.0.1", args.port)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print("S02-B 四角人工标注工具已启动：", url)
    print("照片目录：", root.resolve(), "（只读原图；只新增 .gt.json；浏览器打开后 Ctrl+C 结束）")
    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("已停止。")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
