# -*- coding: utf-8 -*-
"""S03 可视化调试台：接口与工作流集成测试（只监听 127.0.0.1，不访问开发板）。

运行（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m unittest host.tests.test_s03_debug -v
"""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

from host.ocr.camera_client import CameraCapture, CameraClient, CameraState
from host.ocr.ocr_engine import warmup_inference
from host.ocr.pipeline import PipelineConfig
from host.ocr.target_search import MatchConfig
from host.ui import s03_debug
from host.ui.s03_debug import DebugState, bind_server

ROOT = Path(__file__).resolve().parents[2]
# 私人实拍调试样本：只留在本机 data/ 下，不入库；没有该文件的电脑自动跳过完整工作流测试。
SAMPLE = ROOT / "data" / "s02b" / "eval12" / "B03_settings_1_3.jpg"


class _FakeCamera:
    def __init__(self, image):
        self.image = image
        self.state = CameraState()

    def fetch(self, endpoint="still", timeout=None):
        h, w = self.image.shape[:2]
        return CameraCapture(True, f"http://127.0.0.1/{endpoint}", image=self.image,
                             width=w, height=h, bytes=1234, elapsed_ms=12.5,
                             fetched_at=time.time(), state=self.state.to_json())


def _http_json(url, method="GET", body=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def _start(state):
    server, requested = bind_server("127.0.0.1", 0, state, tries=1)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    t.start()
    return server, port, t


def _stop(server, state, thread):
    server.shutdown()
    server.server_close()
    state.shutdown()
    thread.join(timeout=2.0)


class DebugConsoleWorkflowTests(unittest.TestCase):
    @unittest.skipUnless(SAMPLE.is_file(),
                         "需要本机私人实拍调试样本 data/s02b/eval12/B03_settings_1_3.jpg（不入库）")
    def test_full_local_workflow(self):
        self.assertTrue(SAMPLE.exists(), "缺少调试样本 B03_settings_1_3.jpg")
        state = DebugState(PipelineConfig(), MatchConfig(), CameraClient("http://127.0.0.1:9", 0.2),
                           "http://127.0.0.1:9")
        server, port, th = _start(state)
        base = f"http://127.0.0.1:{port}"
        tmp = tempfile.TemporaryDirectory(prefix="phonebot_s03_debug_")
        old_save_root = s03_debug.SAVE_ROOT
        s03_debug.SAVE_ROOT = Path(tmp.name)
        try:
            # 页面与健康检查
            with urllib.request.urlopen(base + "/", timeout=10) as r:
                html = r.read().decode("utf-8")
            self.assertIn("PhoneBot S03 调试台", html)
            self.assertIn("selected_index", html)
            code, ping = _http_json(base + "/api/ping")
            self.assertEqual(code, 200)
            self.assertTrue(ping["ok"])

            # 非法请求
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(base + "/api/none", timeout=5)
            self.assertEqual(cm.exception.code, 404)
            _, bad_load = _http_json(base + "/api/load", "POST", b"not-an-image",
                                     {"X-PhoneBot-File-Name": "bad.jpg"})
            self.assertFalse(bad_load["ok"])
            _, bad_search = _http_json(base + "/api/search", "POST", b"{}",
                                       {"Content-Type": "application/json"})
            self.assertFalse(bad_search["ok"])

            # 载入本地图片并自动提交识别
            data = SAMPLE.read_bytes()
            fname = urllib.parse.quote(SAMPLE.name)
            _, loaded = _http_json(base + "/api/load?autorun=1", "POST", data,
                                   {"X-PhoneBot-File-Name": fname})
            self.assertTrue(loaded["ok"])
            self.assertTrue(loaded["autorun"])
            self.assertEqual(loaded["image"]["width"], 1600)
            self.assertEqual(loaded["image"]["height"], 1200)

            # 轮询任务完成（包含首次模型预热，给足时间）
            deadline = time.time() + 45
            snap = None
            while time.time() < deadline:
                _, snap = _http_json(base + "/api/state")
                job = snap.get("job") or {}
                if job.get("status") in ("done", "failed", "cancelled"):
                    break
                time.sleep(0.25)
            self.assertIsNotNone(snap)
            self.assertEqual(snap["job"]["status"], "done", snap["job"].get("error", ""))
            self.assertTrue(snap["result"]["ok"])
            self.assertGreater(snap["result"]["line_count"], 0)
            self.assertIn("images", snap)
            for key in ("raw", "raw_overlay", "readable", "readable_overlay", "edge"):
                self.assertIn(key, snap["images"])
                self.assertTrue(snap["images"][key].startswith("data:image/jpeg;base64,"))

            # 目标搜索：应能定位“蓝牙”并输出三套坐标
            body = json.dumps({"query": "蓝牙"}, ensure_ascii=False).encode("utf-8")
            _, sr = _http_json(base + "/api/search", "POST", body,
                               {"Content-Type": "application/json; charset=utf-8"})
            self.assertTrue(sr["ok"])
            t = sr["target"]
            self.assertEqual(t["status"], "ok")
            self.assertTrue(t["ok"])
            self.assertIsNotNone(t["click_point"])
            for k in ("camera_px", "rect_px", "screen_norm"):
                self.assertEqual(len(t["click_point"][k]), 2)
            self.assertIsNotNone(t["selected_index"])

            # 状态快照包含目标与叠加图刷新；目标不存在时不输出点击坐标
            _, snap2 = _http_json(base + "/api/state")
            self.assertEqual(snap2["target"]["query"], "蓝牙")
            body = json.dumps({"query": "绝对不存在的目标XYZ"}, ensure_ascii=False).encode("utf-8")
            _, nf = _http_json(base + "/api/search", "POST", body,
                               {"Content-Type": "application/json; charset=utf-8"})
            self.assertEqual(nf["target"]["status"], "not_found")
            self.assertIsNone(nf["target"]["click_point"])

            # 保存调试结果（临时目录，测试后自动清理）
            _, saved = _http_json(base + "/api/save", "POST", b"")
            self.assertTrue(saved["ok"])
            outdir = Path(saved["dir"])
            self.assertTrue((outdir / "result.json").exists())
            self.assertTrue((outdir / "01_raw_overlay.jpg").exists())
            payload = json.loads((outdir / "result.json").read_text(encoding="utf-8"))
            self.assertIn("result", payload)
            self.assertIn("target", payload)

            # 清除目标
            _, cleared = _http_json(base + "/api/clear_target", "POST", b"")
            self.assertTrue(cleared["ok"])
            _, snap3 = _http_json(base + "/api/state")
            self.assertIsNone(snap3["target"])
            self.assertIsNotNone(snap3["result"])

            # 没有任务时点“停止”应明确返回未停止，而不是假成功
            _, stopped = _http_json(base + "/api/stop", "POST", b"")
            self.assertFalse(stopped["ok"])
        finally:
            s03_debug.SAVE_ROOT = old_save_root
            _stop(server, state, th)
            tmp.cleanup()

    def test_preview_fetch_does_not_autorun_ocr(self):
        img = np.full((600, 800, 3), 128, dtype=np.uint8)
        fake = _FakeCamera(img)
        cfg = PipelineConfig()
        # 调试台后台线程启动时会先做一次性的 OCR 模型预热（加载 3 个 ONNX 模型 + 一次丢弃的推理）。
        # 干净克隆 / 冷启动时首次加载明显更慢：曾出现预览任务排队 20 秒仍未开始而误报失败。
        # 这里先在测试线程完成预热（引擎进程内缓存，后台线程随后直接复用），
        # 让本用例只验证“取预览图不自动跑 OCR”，不把模型加载耗时算进等待时间。
        warmup_inference(cfg.ocr)
        state = DebugState(cfg, MatchConfig(), fake, "http://127.0.0.1:9")
        server, port, th = _start(state)
        base = f"http://127.0.0.1:{port}"
        try:
            _, r = _http_json(base + "/api/camera?endpoint=preview", "POST", b"")
            self.assertTrue(r["accepted"])
            deadline = time.time() + 60
            snap = None
            while time.time() < deadline:
                _, snap = _http_json(base + "/api/state")
                if (snap.get("job") or {}).get("status") in ("done", "failed", "cancelled"):
                    break
                time.sleep(0.15)
            self.assertEqual(snap["job"]["status"], "done", snap["job"].get("error", ""))
            self.assertTrue(snap["image"]["is_preview"])
            self.assertEqual((snap["image"]["width"], snap["image"]["height"]), (800, 600))
            self.assertIsNone(snap["result"], "800×600 预览不应自动进入 OCR")
            self.assertIn("仅用于看画面", snap["job"]["message"])
            self.assertFalse(any("识别完成" in e["msg"] for e in snap["log"]))
        finally:
            _stop(server, state, th)

    def test_bind_server_falls_back_when_port_is_busy(self):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        busy_port = holder.getsockname()[1]
        state = DebugState(PipelineConfig(), MatchConfig(), CameraClient("http://127.0.0.1:9", 0.2),
                           "http://127.0.0.1:9")
        server = None
        try:
            server, got_port = bind_server("127.0.0.1", busy_port, state, tries=15)
            self.assertNotEqual(got_port, busy_port)
            self.assertGreater(got_port, busy_port)
        finally:
            if server is not None:
                server.server_close()
            holder.close()
            state.shutdown()

    def test_page_js_has_no_stale_selected_field_dependency(self):
        html = s03_debug.PAGE_FILE.read_text(encoding="utf-8")
        # 后端 TargetResult.to_json() 提供 selected_index，页面必须据此找到候选。
        self.assertIn("t.selected_index", html)
        self.assertNotIn("t.selected && c.line_index === t.selected.line_index", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
