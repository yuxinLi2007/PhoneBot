# -*- coding: utf-8 -*-
"""PhoneBot S03 正式验收：人工确认“正确可点击区域”真值的本机标注工具。

安全边界：
  - 只监听本机 127.0.0.1，不对局域网或公网开放；
  - 只读取 S03 新实拍会话目录，原图只读、绝不覆盖；
  - 只新增/更新 `<照片名>.s03gt.json`，不联网、不上传；
  - 不把算法预测框预填为真值，矩形必须由用户亲自框选并勾选人工确认。

用法（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m host.ui.s03_region_label
  .venv\\Scripts\\python.exe -m host.ui.s03_region_label --session data\\s03\\acceptance_...
然后在电脑浏览器打开终端打印的 http://127.0.0.1:8766/ 。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from ..ocr.acceptance import (
    SCHEMA_GT,
    SCHEMA_SESSION,
    gt_path_for_image,
    load_json,
    make_gt_record,
    save_json,
    sha256_file,
    validate_gt_rect,
)
from ..ocr.mapping import ReadableScreenMapping
from ..ocr.pipeline import PipelineConfig
from ..vision.imageio import imread_any
from ..vision.screen_detector import detect_screen

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PARENT = ROOT / "data" / "s03"
DEFAULT_PORT = 8766
IMG_EXTS = {".jpg", ".jpeg", ".png"}


def latest_session_dir(parent: Path = DEFAULT_PARENT) -> Optional[Path]:
    """返回 data/s03 下最新的、包含 _capture_session.json 的验收会话目录。"""
    parent = Path(parent)
    if not parent.is_dir():
        return None
    found = [p for p in parent.iterdir()
             if p.is_dir() and p.name.startswith("acceptance_")
             and (p / "_capture_session.json").is_file()]
    if not found:
        return None
    found.sort(key=lambda p: ((p / "_capture_session.json").stat().st_mtime, p.name), reverse=True)
    return found[0]


def _scene_hints() -> dict:
    try:
        from ..tools.s03_capture import SCENES
        return {str(s.get("shot_id")): str(s.get("hint", "")) for s in SCENES}
    except Exception:  # noqa: BLE001 - 提示信息缺失不影响标注
        return {}


def _positive_tests(shot: dict) -> list:
    return [t for t in (shot.get("tests") or [])
            if str(t.get("type", "")) == "positive"]


class LabelStore:
    """会话目录、只读照片与 GT 保存逻辑（可独立单元测试）。"""

    def __init__(self, session_dir, pipeline_cfg: Optional[PipelineConfig] = None):
        self.session_dir = Path(session_dir)
        self.cfg = pipeline_cfg or PipelineConfig()
        self._cache = {}
        self._lock = threading.Lock()
        self._hints = _scene_hints()

    def load_session(self) -> dict:
        p = self.session_dir / "_capture_session.json"
        if not p.is_file():
            raise FileNotFoundError(f"找不到采集会话文件: {p}")
        session = load_json(p)
        if not isinstance(session, dict) or session.get("schema") != SCHEMA_SESSION:
            raise ValueError("采集会话格式不正确，无法用于 S03 人工标注")
        if not isinstance(session.get("shots"), list):
            raise ValueError("采集会话缺少 shots 列表")
        return session

    def shots(self) -> list:
        session = self.load_session()
        return sorted(session.get("shots") or [], key=lambda s: str(s.get("shot_id", "")))

    def find_shot(self, shot_id: str) -> dict:
        for shot in self.shots():
            if str(shot.get("shot_id")) == str(shot_id):
                return shot
        raise KeyError(f"会话中没有拍摄位 {shot_id}")

    def _image_path(self, shot: dict) -> Path:
        name = str(shot.get("file", ""))
        if not name or Path(name).name != name:
            # 允许普通文件名；显式禁止任何目录跳转
            raise ValueError("会话中的照片文件名无效，不能包含路径")
        p = self.session_dir / name
        if not p.is_file() or p.suffix.lower() not in IMG_EXTS:
            raise FileNotFoundError(f"找不到有效照片: {name}")
        return p

    def _prepare_uncached(self, shot: dict) -> dict:
        path = self._image_path(shot)
        actual_sha = sha256_file(path)
        recorded_sha = str(shot.get("sha256") or "")
        if recorded_sha and recorded_sha.lower() != actual_sha.lower():
            raise ValueError("照片内容与采集会话记录的 SHA-256 不一致，拒绝在该文件上标注")
        img = imread_any(path)
        if img is None or getattr(img, "size", 0) == 0:
            raise ValueError(f"无法读取照片: {path.name}")
        det = detect_screen(img, cfg=self.cfg.detector, want_rectified=True,
                            keep_candidates=False, want_debug=False)
        if not det.ok or det.rectified is None or det.corners is None or det.homography is None:
            reason = getattr(det, "reason_text", "") or "屏幕检测失败"
            raise RuntimeError(f"该照片屏幕检测未通过，无法生成可读矫正图：{reason}")
        mapping = ReadableScreenMapping.from_detection(det, flip_horizontal=self.cfg.flip_horizontal)
        readable = cv2.flip(det.rectified, 1) if self.cfg.flip_horizontal else det.rectified.copy()
        h, w = readable.shape[:2]
        if (int(mapping.width), int(mapping.height)) != (int(w), int(h)):
            raise RuntimeError(
                f"可读矫正图尺寸 {w}x{h} 与坐标映射 {mapping.width}x{mapping.height} 不一致")
        return {"path": path, "sha256": actual_sha, "image": img, "readable": readable,
                "mapping": mapping, "detection": det}

    def prepare(self, shot_id: str) -> dict:
        shot = self.find_shot(shot_id)
        path = self._image_path(shot)
        st = path.stat()
        key = (str(shot_id), path.name, int(st.st_size), int(st.st_mtime_ns))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        prepared = self._prepare_uncached(shot)
        with self._lock:
            self._cache[key] = prepared
        return prepared

    def item_for_shot(self, shot: dict) -> dict:
        sid = str(shot.get("shot_id", ""))
        positives = _positive_tests(shot)
        file_name = str(shot.get("file", ""))
        query = str(positives[0].get("query", "")) if len(positives) == 1 else ""
        gt_file = None
        gt_error = ""
        has_gt = False
        gt_rect = None
        if len(positives) > 1:
            gt_error = "当前标注工具要求每张照片最多一个 positive 测试"
        elif len(positives) == 1:
            try:
                p = self._image_path(shot)
                gp = gt_path_for_image(p)
                gt_file = gp.name
                if gp.is_file():
                    gt = load_json(gp)
                    ok_schema = isinstance(gt, dict) and gt.get("schema") == SCHEMA_GT
                    ok_conf = bool(gt.get("human_confirmed"))
                    ok_query = str(gt.get("query", "")) == query
                    if ok_schema and ok_conf and ok_query and isinstance(gt.get("rect_px"), list):
                        has_gt = True
                        gt_rect = gt.get("rect_px")
                    else:
                        gt_error = "已有 GT 与当前照片/查询词不一致或未人工确认，请重新标注"
            except Exception as exc:  # noqa: BLE001
                gt_error = str(exc)
        return {
            "shot_id": sid,
            "title": str(shot.get("title", sid)),
            "page": str(shot.get("page", "")),
            "file": file_name,
            "query": query,
            "needs_gt": len(positives) == 1,
            "positive_count": len(positives),
            "test_types": [str(t.get("type", "")) for t in (shot.get("tests") or [])],
            "hint": self._hints.get(sid, ""),
            "has_gt": bool(has_gt),
            "gt_rect": gt_rect,
            "gt_file": gt_file,
            "gt_error": gt_error,
        }

    def items(self) -> list:
        return [self.item_for_shot(s) for s in self.shots()]

    def preview_jpeg(self, shot_id: str, quality: int = 92) -> bytes:
        prepared = self.prepare(shot_id)
        ok, buf = cv2.imencode(".jpg", prepared["readable"],
                               [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        if not ok:
            raise RuntimeError("可读矫正图编码失败")
        return buf.tobytes()

    def raw_bytes(self, shot_id: str) -> tuple:
        path = self._image_path(self.find_shot(shot_id))
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return path.read_bytes(), ctype

    def save_gt(self, shot_id: str, rect, confirmed: bool = False, notes: str = "") -> dict:
        if not confirmed:
            raise ValueError("必须先勾选“我确认红框圈住的是正确可点击区域”")
        shot = self.find_shot(shot_id)
        positives = _positive_tests(shot)
        if len(positives) != 1:
            raise ValueError("该照片没有唯一的 positive 目标，不能保存区域真值")
        query = str(positives[0].get("query", ""))
        prepared = self.prepare(shot_id)
        h, w = prepared["readable"].shape[:2]
        err = validate_gt_rect(rect, w, h)
        if err:
            raise ValueError(err)
        record = make_gt_record(
            prepared["mapping"], (w, h), query, rect, prepared["path"].name,
            source_sha256=prepared["sha256"], notes=str(notes or ""),
        )
        gp = gt_path_for_image(prepared["path"])
        save_json(gp, record)
        return record


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhoneBot S03 可点击区域人工标注</title>
<style>
:root { --bg:#0f1115; --panel:#171a21; --panel2:#202530; --text:#e8ecf3;
        --muted:#98a3b3; --line:#2c3443; --green:#45d66b; --red:#ff5c5c;
        --blue:#57a8ff; --yellow:#ffd34d; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text);
       font-family:"Microsoft YaHei","Segoe UI",Arial,sans-serif; }
.app { display:grid; grid-template-columns:300px minmax(0,1fr); min-height:100vh; }
.side { background:var(--panel); border-right:1px solid var(--line); padding:16px;
        overflow:auto; max-height:100vh; position:sticky; top:0; }
.side h1 { font-size:18px; margin:0 0 6px; }
.side .sub { color:var(--muted); font-size:12px; line-height:1.65; margin-bottom:12px; }
.list { display:flex; flex-direction:column; gap:7px; margin-top:12px; }
.item { border:1px solid var(--line); border-radius:8px; padding:9px 10px;
        cursor:pointer; background:var(--panel2); font-size:13px; }
.item:hover { border-color:var(--blue); }
.item.active { border-color:var(--blue); background:#1c2940; }
.item .q { color:var(--yellow); font-weight:700; margin-top:3px; }
.badge { float:right; font-size:11px; padding:2px 7px; border-radius:999px;
         background:#333b49; color:#cbd5e1; margin-left:6px; }
.badge.done { background:rgba(69,214,107,.18); color:var(--green); }
.badge.skip { background:rgba(152,163,179,.16); color:var(--muted); }
.main { padding:18px 20px 30px; min-width:0; }
.top h2 { margin:0 0 4px; font-size:21px; }
.tip { color:var(--muted); font-size:13px; line-height:1.65; margin:5px 0; }
.querybar { margin:12px 0; padding:10px 12px; border:1px solid #6d5b21;
            border-radius:8px; background:#241f11; color:var(--yellow); font-size:15px; }
.warn { margin:10px 0; padding:10px 12px; border-radius:8px; background:#3b1717;
        border:1px solid #7d2d2d; color:#ffb4b4; font-size:13px; display:none; }
.stagewrap { overflow:auto; border:1px solid var(--line); border-radius:10px;
             background:#0b0d11; margin-top:12px; max-height:72vh; }
.stage { position:relative; width:max-content; min-width:240px; }
#preview { display:block; max-width:100%; height:auto; user-select:none; -webkit-user-drag:none; }
#canvas { position:absolute; left:0; top:0; width:100%; height:100%;
          cursor:crosshair; touch-action:none; }
.toolbar { display:flex; gap:9px; align-items:center; flex-wrap:wrap; margin:12px 0; }
button { border:1px solid var(--line); background:var(--panel2); color:var(--text);
         border-radius:7px; padding:8px 14px; cursor:pointer; font-size:14px; }
button:hover:not(:disabled) { border-color:var(--blue); }
button:disabled { opacity:.45; cursor:not-allowed; }
button.primary { background:#1f5f3a; border-color:#2d8a55; }
.confirm { display:flex; gap:8px; align-items:flex-start; font-size:13px;
           color:#dce4ef; margin:8px 0 12px; line-height:1.55; }
.confirm input { margin-top:3px; width:17px; height:17px; }
.rectinfo { font-family:Consolas,monospace; color:var(--muted); font-size:12px; }
.msg { margin-top:10px; padding:9px 11px; border-radius:8px; font-size:13px;
       background:#1d2737; color:#cfe0f7; white-space:pre-wrap; }
details { margin-top:14px; color:var(--muted); font-size:13px; }
details img { display:block; max-width:360px; height:auto; margin-top:8px;
              border:1px solid var(--line); border-radius:8px; }
.empty { color:var(--muted); padding:30px 0; }
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <h1>S03 可点击区域标注</h1>
    <div class="sub">在右侧“可读矫正图”上，用鼠标拖出一个矩形，框住该文字所在、用户真的可以点击的整行卡片区域。<br>只在本机运行；不会改原图。</div>
    <div id="list" class="list"></div>
  </aside>
  <main class="main">
    <div id="empty" class="empty">正在读取采集会话…</div>
    <div id="panel" style="display:none">
      <div class="top">
        <h2 id="title"></h2>
        <div class="tip" id="file"></div>
      </div>
      <div class="querybar">本次需要标注的目标词：<b id="query"></b></div>
      <div class="tip" id="hint"></div>
      <div id="warn" class="warn"></div>
      <div class="stagewrap">
        <div class="stage">
          <img id="preview" alt="可读矫正图">
          <canvas id="canvas"></canvas>
        </div>
      </div>
      <div class="toolbar">
        <button id="saveBtn" class="primary" disabled>保存人工标注</button>
        <button id="clearBtn" disabled>重画</button>
        <button id="nextBtn">跳过 / 下一张</button>
        <span id="rectInfo" class="rectinfo">尚未框选</span>
      </div>
      <label class="confirm">
        <input id="confirmBox" type="checkbox">
        <span>我确认红框圈住的是该文字所在的<b>正确可点击区域</b>（通常是整行卡片，而不是只看文字本身），并同意保存为人工真值。</span>
      </label>
      <div id="msg" class="msg" style="display:none"></div>
      <details>
        <summary>查看原始实拍照片（只读参考，不用于画框）</summary>
        <img id="rawImg" alt="原始照片">
      </details>
    </div>
  </main>
</div>
<script>
let items = [];
let activeIndex = -1;
let current = null;
let currentRect = null;
let existingRect = null;
let dragging = false;
let dragStart = null;

const $ = id => document.getElementById(id);
const listEl = $('list'), emptyEl = $('empty'), panelEl = $('panel');
const imgEl = $('preview'), rawEl = $('rawImg'), canvas = $('canvas');
const ctx = canvas.getContext('2d');
const saveBtn = $('saveBtn'), clearBtn = $('clearBtn'), nextBtn = $('nextBtn');
const confirmBox = $('confirmBox'), msgEl = $('msg'), warnEl = $('warn');
const rectInfo = $('rectInfo');

function showMsg(text, isError=false) {
  msgEl.style.display = text ? 'block' : 'none';
  msgEl.textContent = text || '';
  msgEl.style.background = isError ? '#3b1717' : '#1d2737';
  msgEl.style.color = isError ? '#ffb4b4' : '#cfe0f7';
}

function statusText(it) {
  if (!it.needs_gt) return '无需标注';
  if (it.has_gt) return '已标注';
  return '未标注';
}

function renderList() {
  listEl.innerHTML = '';
  items.forEach((it, idx) => {
    const div = document.createElement('div');
    div.className = 'item' + (idx === activeIndex ? ' active' : '');
    const badge = document.createElement('span');
    badge.className = 'badge' + (it.has_gt ? ' done' : (!it.needs_gt ? ' skip' : ''));
    badge.textContent = statusText(it);
    div.appendChild(badge);
    const title = document.createElement('div');
    title.textContent = it.shot_id + ' · ' + it.title;
    div.appendChild(title);
    const q = document.createElement('div');
    q.className = 'q';
    q.textContent = it.needs_gt ? ('目标：' + it.query) : '低置信度尝试（不需要矩形真值）';
    div.appendChild(q);
    div.onclick = () => selectItem(idx);
    listEl.appendChild(div);
  });
}

function drawOverlay() {
  if (!imgEl.naturalWidth || !imgEl.naturalHeight) return;
  canvas.width = imgEl.naturalWidth;
  canvas.height = imgEl.naturalHeight;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const rect = currentRect || existingRect;
  if (!rect) {
    rectInfo.textContent = '尚未框选';
    return;
  }
  const [x0, y0, x1, y1] = rect;
  const color = currentRect ? '#ff5c5c' : '#45d66b';
  ctx.fillStyle = currentRect ? 'rgba(255,92,92,.16)' : 'rgba(69,214,107,.12)';
  ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
  ctx.strokeStyle = color;
  ctx.lineWidth = Math.max(3, canvas.width / 360);
  ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
  ctx.font = `bold ${Math.max(18, Math.round(canvas.width / 34))}px sans-serif`;
  ctx.fillStyle = color;
  ctx.fillText(currentRect ? '本次人工框选' : '已保存人工真值', x0 + 8, Math.max(28, y0 + 30));
  rectInfo.textContent = `矩形像素: [${x0.toFixed(1)}, ${y0.toFixed(1)}, ${x1.toFixed(1)}, ${y1.toFixed(1)}]`;
}

function updateButtons() {
  saveBtn.disabled = !(current && current.needs_gt && currentRect && confirmBox.checked);
  clearBtn.disabled = !(current && current.needs_gt && (currentRect || existingRect));
}

function pointerPos(ev) {
  const r = imgEl.getBoundingClientRect();
  const x = (ev.clientX - r.left) / r.width * imgEl.naturalWidth;
  const y = (ev.clientY - r.top) / r.height * imgEl.naturalHeight;
  return [Math.max(0, Math.min(imgEl.naturalWidth - 1, x)),
          Math.max(0, Math.min(imgEl.naturalHeight - 1, y))];
}

function makeRect(a, b) {
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]),
          Math.max(a[0], b[0]), Math.max(a[1], b[1])];
}

canvas.addEventListener('pointerdown', ev => {
  if (!current || !current.needs_gt) return;
  ev.preventDefault();
  canvas.setPointerCapture(ev.pointerId);
  dragging = true;
  dragStart = pointerPos(ev);
  currentRect = null;
  existingRect = null;
  confirmBox.checked = false;
  updateButtons();
});
canvas.addEventListener('pointermove', ev => {
  if (!dragging) return;
  currentRect = makeRect(dragStart, pointerPos(ev));
  drawOverlay();
});
canvas.addEventListener('pointerup', ev => {
  if (!dragging) return;
  dragging = false;
  currentRect = makeRect(dragStart, pointerPos(ev));
  drawOverlay();
  updateButtons();
});
canvas.addEventListener('pointercancel', () => { dragging = false; });

confirmBox.addEventListener('change', updateButtons);

clearBtn.onclick = () => {
  currentRect = null;
  existingRect = null;
  confirmBox.checked = false;
  showMsg('');
  drawOverlay();
  updateButtons();
};

saveBtn.onclick = async () => {
  if (!current || !currentRect) return;
  saveBtn.disabled = true;
  showMsg('正在保存人工标注…');
  try {
    const res = await fetch('/api/save', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({shot_id: current.shot_id, rect: currentRect, confirmed: confirmBox.checked})
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || '保存失败');
    existingRect = currentRect;
    currentRect = null;
    await loadItems(false);
    showMsg(`已保存人工真值：${data.gt_file}\n三套坐标已由人工框选结果换算并写入本地 GT JSON。`);
    updateButtons();
    drawOverlay();
  } catch (err) {
    showMsg('保存失败：' + err.message, true);
    updateButtons();
  }
};

nextBtn.onclick = () => {
  if (!items.length) return;
  let next = activeIndex + 1;
  if (next >= items.length) next = 0;
  selectItem(next);
};

async function loadItems(reselect = true) {
  const res = await fetch('/api/items', {cache: 'no-store'});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || '读取失败');
  items = data.items || [];
  renderList();
  if (!items.length) {
    emptyEl.style.display = 'block';
    emptyEl.textContent = '这个采集会话里没有可标注的照片。';
    panelEl.style.display = 'none';
    return;
  }
  if (reselect && activeIndex < 0) {
    const first = items.findIndex(x => x.needs_gt && !x.has_gt);
    selectItem(first >= 0 ? first : 0);
  } else if (activeIndex >= 0) {
    renderList();
  }
}

async function selectItem(idx) {
  activeIndex = idx;
  current = items[idx];
  currentRect = null;
  existingRect = current.has_gt ? current.gt_rect : null;
  confirmBox.checked = false;
  dragging = false;
  showMsg('');
  warnEl.style.display = 'none';
  renderList();
  panelEl.style.display = 'block';
  emptyEl.style.display = 'none';
  $('title').textContent = current.shot_id + ' · ' + current.title;
  $('file').textContent = '照片文件：' + current.file + '（只读）';
  $('query').textContent = current.needs_gt ? current.query : '不需要矩形真值';
  $('hint').textContent = current.hint || (current.needs_gt ? '请按上方查询词框选可点击区域。' : '此拍摄位是低置信度实拍尝试，不需要矩形 GT。');
  canvas.style.pointerEvents = current.needs_gt ? 'auto' : 'none';
  updateButtons();
  rectInfo.textContent = current.has_gt ? '正在载入已保存真值…' : '尚未框选';
  msgEl.style.display = 'none';

  if (!current.needs_gt) {
    warnEl.textContent = current.gt_error || '该拍摄位没有 positive 测试，不需要人工框选区域真值。';
    warnEl.style.display = 'block';
  } else if (current.gt_error) {
    warnEl.textContent = current.gt_error;
    warnEl.style.display = 'block';
  }

  // 原图只读参考
  rawEl.src = '/raw?shot=' + encodeURIComponent(current.shot_id) + '&t=' + Date.now();

  // 可读矫正图
  imgEl.onload = () => { drawOverlay(); updateButtons(); };
  imgEl.onerror = () => {
    warnEl.textContent = '无法生成可读矫正图：这张照片可能未通过 S02-B 屏幕检测，或照片文件已变化。';
    warnEl.style.display = 'block';
    rectInfo.textContent = '无法加载图像';
  };
  imgEl.src = '/preview?shot=' + encodeURIComponent(current.shot_id) + '&t=' + Date.now();
}

window.addEventListener('resize', () => drawOverlay());
loadItems().catch(err => {
  emptyEl.style.display = 'block';
  emptyEl.textContent = '读取采集会话失败：' + err.message;
});
</script>
</body>
</html>
"""


class LabelHandler(BaseHTTPRequestHandler):
    server_version = "PhoneBotS03Label/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        if not getattr(self.server, "quiet", False):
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
        store: LabelStore = self.server.store  # type: ignore[attr-defined]
        try:
            if u.path == "/":
                body = HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/items":
                self._send_json(200, {"ok": True, "session": store.session_dir.name,
                                      "items": store.items()})
                return
            if u.path in ("/preview", "/raw"):
                qs = parse_qs(u.query)
                shot_id = (qs.get("shot") or [""])[0]
                if not shot_id:
                    raise ValueError("缺少 shot 参数")
                if u.path == "/preview":
                    data = store.preview_jpeg(shot_id)
                    ctype = "image/jpeg"
                else:
                    data, ctype = store.raw_bytes(shot_id)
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
            self._send_json(404, {"ok": False, "error": "not found"})
        except KeyError as exc:
            self._send_json(404, {"ok": False, "error": str(exc)})
        except (ValueError, RuntimeError, FileNotFoundError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": f"服务器内部错误: {exc}"})

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        store: LabelStore = self.server.store  # type: ignore[attr-defined]
        if u.path != "/api/save":
            try:
                self._read_request_body(2 * 1024 * 1024)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        try:
            raw = self._read_request_body(2 * 1024 * 1024)
            if not raw:
                raise ValueError("请求体为空")
            body = json.loads(raw.decode("utf-8"))
            shot_id = body.get("shot_id")
            if not isinstance(shot_id, str) or not shot_id:
                raise ValueError("缺少 shot_id")
            record = store.save_gt(shot_id, body.get("rect"), confirmed=bool(body.get("confirmed")))
            self._send_json(200, {"ok": True, "gt_file": gt_path_for_image(
                store._image_path(store.find_shot(shot_id))).name, "record": record})
        except KeyError as exc:
            self._send_json(404, {"ok": False, "error": str(exc)})
        except (ValueError, RuntimeError, FileNotFoundError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": f"服务器内部错误: {exc}"})


def make_server(session_dir, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                quiet: bool = False) -> ThreadingHTTPServer:
    session_dir = Path(session_dir)
    store = LabelStore(session_dir)

    class Server(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = Server((host, port), LabelHandler)
    srv.store = store  # type: ignore[attr-defined]
    srv.quiet = quiet  # type: ignore[attr-defined]
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="S03 正确可点击区域人工标注（只监听 127.0.0.1）")
    ap.add_argument("--session", default="",
                    help="S03 新实拍会话目录；留空默认选择 data/s03 下最新的 acceptance_*")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--open", action="store_true", help="启动后自动打开电脑浏览器")
    args = ap.parse_args(argv)
    try:
        import sys
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    if args.session:
        session = Path(args.session)
        if not session.is_absolute():
            session = ROOT / session
    else:
        session = latest_session_dir()
        if session is None:
            print("未找到 S03 真实验收采集会话（data\\s03\\acceptance_*）。")
            print("请先完成手机实拍采集，再回来运行本标注工具。")
            return 2
    if not session.is_dir():
        print("会话目录不存在：", session)
        return 2
    srv = make_server(session, "127.0.0.1", args.port)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print("S03 可点击区域人工标注工具已启动：", url)
    print("会话目录：", session.resolve())
    print("仅监听本机 127.0.0.1；原图只读；只写入本地 .s03gt.json，请勿上传。")
    print("标注完成后在网页关闭窗口或回到终端按 Ctrl+C 结束。")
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
