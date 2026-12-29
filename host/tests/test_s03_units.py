# -*- coding: utf-8 -*-
"""S03 单元/集成测试（本地、不联网、不需要开发板）。

运行（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m unittest host.tests.test_s03_units -v
"""
from __future__ import annotations

import json
import math
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

from host.ocr.camera_client import CameraClient
from host.ocr.mapping import ReadableScreenMapping, roundtrip_report
from host.ocr.ocr_engine import OcrConfig, order_box, rotate_image, process_memory_mb, runtime_info, unrotate_point, warmup
from host.ocr.pipeline import PipelineConfig, ScreenOcrResult, ScreenTextLine, process_path
from host.ocr.preprocess import PreprocessConfig, prepare_for_ocr
from host.ocr.target_search import MatchConfig, normalize_text, search_target
from host.vision.screen_detector import ScreenDetection, compute_rectification, quad_aspect

ROOT = Path(__file__).resolve().parents[2]
# 私人实拍调试集：仅本机 data/ 下存在时，相关冒烟测试才会运行（skipUnless），不入库。
EVAL_DIR = ROOT / "data" / "s02b" / "eval12"


def _synthetic_detection(size=(720, 1594)):
    quad = np.array([[700, 150], [1180, 170], [1160, 1030], [690, 1010]], dtype=np.float32)
    img = np.zeros((1200, 1600, 3), dtype=np.uint8)
    H, rsize, _ = compute_rectification(img, quad, quad_aspect(quad), 720)
    return ScreenDetection(ok=True, reason_code="OK", reason_text="检测成功", quality=90.0,
                           corners=quad, rectified_size=rsize, homography=H)


def _make_line(mapping: ReadableScreenMapping, index: int, text: str, score: float,
               cx_f: float, cy_f: float, w_f: float, h_f: float) -> ScreenTextLine:
    W, H = mapping.width, mapping.height
    cx, cy = cx_f * W, cy_f * H
    bw, bh = w_f * W, h_f * H
    x0, y0 = cx - bw / 2, cy - bh / 2
    box = [[x0, y0], [x0 + bw, y0], [x0 + bw, y0 + bh], [x0, y0 + bh]]
    box_cam, box_norm = [], []
    for x, y in box:
        box_cam.append(mapping.rect_to_camera(x, y))
        box_norm.append(mapping.rect_to_norm(x, y))
    return ScreenTextLine(text=text, score=score, box_rect=box, center_rect=(cx, cy),
                          box_camera=box_cam, box_screen_norm=box_norm,
                          point=mapping.make_point(cx, cy))


def _make_result(specs, readable_image=None):
    det = _synthetic_detection()
    mapping = ReadableScreenMapping.from_detection(det, flip_horizontal=True)
    if readable_image is None:
        readable_image = np.full((mapping.height, mapping.width, 3), 235, dtype=np.uint8)
    lines = [_make_line(mapping, i, *sp) for i, sp in enumerate(specs)]
    return ScreenOcrResult(ok=True, reason_code="", reason_text="", source="synthetic",
                           image_size=(1600, 1200), detection=det, mapping=mapping,
                           readable_image=readable_image, lines=lines)


class MappingAndGeometryTests(unittest.TestCase):
    def setUp(self):
        self.det = _synthetic_detection()
        self.m = ReadableScreenMapping.from_detection(self.det, flip_horizontal=True)

    def test_readable_mapping_roundtrip_and_flip(self):
        rep = roundtrip_report(self.m)
        self.assertEqual(rep["n"], 7)
        self.assertLess(rep["rect_to_camera_to_rect_max_px"], 1e-3)
        self.assertLess(rep["norm_to_camera_to_norm_max_px"], 1e-3)
        x, y = 123.4, 567.8
        raw = self.m.readable_to_raw(x, y)
        self.assertAlmostEqual(raw[0], self.m.width - 1 - x, places=6)
        self.assertAlmostEqual(raw[1], y, places=6)
        # 与底层 ScreenMapping 的关系：先把 x 翻回去
        got = self.m.rect_to_camera(x, y)
        exp = self.m.base.rect_to_camera(self.m.width - 1 - x, y)
        self.assertLess(math.hypot(got[0] - exp[0], got[1] - exp[1]), 1e-6)

    def test_normalized_coordinates_and_camera_roundtrip(self):
        W, H = self.m.width, self.m.height
        cx, cy = self.m.norm_to_camera(0.25, 0.75)
        u, v = self.m.camera_to_norm(cx, cy)
        self.assertAlmostEqual(u, 0.25, places=4)
        self.assertAlmostEqual(v, 0.75, places=4)
        p = self.m.make_point(W * 0.25, H * 0.75)
        self.assertAlmostEqual(p.screen_norm[0], 0.25 * W / (W - 1), places=6)
        js = p.to_json()
        self.assertEqual(len(js["camera_px"]), 2)

    def test_no_flip_matches_base(self):
        m0 = ReadableScreenMapping.from_detection(self.det, flip_horizontal=False)
        a = m0.rect_to_camera(100, 200)
        b = m0.base.rect_to_camera(100, 200)
        self.assertLess(math.hypot(a[0] - b[0], a[1] - b[1]), 1e-9)

    def test_rotation_and_point_inverse(self):
        rng = np.random.default_rng(7)
        img = rng.integers(0, 255, (37, 53, 3), dtype=np.uint8)
        h, w = img.shape[:2]
        for deg in (0, 90, -90):
            rot = rotate_image(img, deg)
            if deg == 0:
                self.assertEqual(rot.shape, img.shape)
            else:
                self.assertEqual(rot.shape, (w, h, 3))
            # 随机原图像素经正向旋转得坐标，再用 unrotate_point 应还原
            xs, ys = 0, 0
            if deg == 90:
                rx, ry = ys, w - 1 - xs
            elif deg == -90:
                rx, ry = h - 1 - ys, xs
            else:
                rx, ry = xs, ys
            bx, by = unrotate_point(rx, ry, deg, w, h)
            self.assertAlmostEqual(bx, xs, places=6)
            self.assertAlmostEqual(by, ys, places=6)
            if deg != 0:
                self.assertTrue(np.array_equal(rot[ry, rx], img[ys, xs]))

    def test_order_box_clockwise_from_top_left(self):
        pts = [[10, 20], [100, 10], [110, 80], [5, 90]]
        ordered = order_box(pts)
        self.assertLessEqual(ordered[0][0], 20)
        # 顺时针（图像坐标 y 向下）叉积为正
        def cross(a, b, c):
            return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        self.assertGreaterEqual(cross(ordered[0], ordered[1], ordered[2]), 0)
        self.assertGreaterEqual(cross(ordered[1], ordered[2], ordered[3]), 0)


class PreprocessTests(unittest.TestCase):
    def test_size_guard_and_no_input_mutation(self):
        img = np.zeros((200, 150, 3), dtype=np.uint8)
        img[:, :, 0] = 20
        before = img.copy()
        out, info = prepare_for_ocr(img, PreprocessConfig(min_short_side=480, max_short_side=1280))
        self.assertEqual(info["input_size"], [150, 200])
        self.assertEqual(min(out.shape[:2]), 480)
        self.assertIn("upscale", info["ops"][0])
        self.assertTrue(np.array_equal(img, before))
        self.assertFalse(info["enhanced"])

    def test_downscale_and_enhancement_flags(self):
        # max_short_side 约束的是短边：1600x3000 的短边 1600 > 1280，按 0.80 缩小
        img = np.full((1600, 3000, 3), 120, dtype=np.uint8)
        out, info = prepare_for_ocr(img, PreprocessConfig(min_short_side=480, max_short_side=1280,
                                                          clahe=True, sharpen=True))
        self.assertEqual(min(out.shape[:2]), 1280)
        self.assertTrue(info["enhanced"])
        self.assertEqual(info["ops"], ["downscale_x0.80", "clahe", "unsharp"])

    def test_invalid_input(self):
        out, info = prepare_for_ocr(None)
        self.assertIsNone(out)
        self.assertIsNone(info["output_size"])


class OcrRuntimeTests(unittest.TestCase):
    def test_runtime_info_and_memory(self):
        info = runtime_info()
        self.assertEqual(info["onnxruntime"], "1.20.1")
        self.assertIn("CPUExecutionProvider", info["providers"])
        self.assertEqual(len(info["models"]), 3)
        self.assertGreater(info["model_total_bytes"], 15_000_000)
        mem = process_memory_mb()
        self.assertGreater(mem.get("working_set_mb", 0), 1.0)

    def test_recognize_synthetic_english_and_numbers(self):
        img = np.full((260, 520, 3), 255, dtype=np.uint8)
        cv2.putText(img, "PHONE 2026", (30, 160), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 0), 5, cv2.LINE_AA)
        warmup(OcrConfig())
        from host.ocr.ocr_engine import recognize
        res = recognize(img, OcrConfig(auto_orient_landscape=False, text_score=0.2))
        self.assertTrue(res.ok, res.reason_code)
        joined = " ".join(res.texts).upper()
        self.assertIn("2026", joined)
        self.assertGreater(len(res.lines), 0)


class TargetSearchTests(unittest.TestCase):
    def test_normalize_fullwidth_and_punctuation(self):
        self.assertEqual(normalize_text("  Ｗｉ－Ｆｉ  设置！ "), "wifi设置")
        self.assertEqual(normalize_text("个人热点"), "个人热点")

    def test_exact_over_contains_and_not_found(self):
        rect = _make_result([
            ("完成 iPhone 设置", 0.95, 0.25, 0.50, 0.35, 0.025),
            ("设置", 0.99, 0.25, 0.20, 0.12, 0.03),
        ])
        res = search_target(rect, "设置")
        # 精确匹配只有一条；包含匹配仍出现在候选列表，但标记为非最高等级
        top = [c for c in res.candidates if c.eligible_top_tier]
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0].text, "设置")
        self.assertEqual(res.status, "pending_confirmation")   # 顶部的“设置”是标题
        nf = search_target(rect, "计算器")
        self.assertEqual(nf.status, "not_found")
        self.assertFalse(nf.ok)

    def test_fuzzy_match_controllable(self):
        rect = _make_result([("无线局城网", 0.85, 0.2, 0.5, 0.2, 0.025)])
        loose = search_target(rect, "无线局域网", MatchConfig(fuzzy_threshold=0.70))
        self.assertEqual(loose.candidates[0].match_type, "fuzzy")
        strict = search_target(rect, "无线局域网", MatchConfig(fuzzy_threshold=0.95))
        self.assertEqual(strict.status, "not_found")

    def test_duplicate_candidates_require_choice(self):
        rect = _make_result([
            ("蓝牙", 0.96, 0.22, 0.35, 0.08, 0.025),
            ("蓝牙", 0.94, 0.22, 0.45, 0.08, 0.025),
            ("电池", 0.95, 0.22, 0.55, 0.08, 0.025),
        ])
        res = search_target(rect, "蓝牙")
        self.assertEqual(res.status, "needs_choice")
        self.assertIsNone(res.click_point)
        self.assertEqual(len([c for c in res.candidates if c.eligible_top_tier]), 2)

    def test_low_confidence_rejected(self):
        rect = _make_result([
            ("个人热点", 0.40, 0.22, 0.35, 0.12, 0.025),
            ("蓝牙", 0.95, 0.22, 0.45, 0.08, 0.025),
        ])
        res = search_target(rect, "个人热点", MatchConfig(min_ocr_score=0.55))
        self.assertEqual(res.status, "low_confidence_rejected")
        self.assertIsNone(res.click_point)
        self.assertEqual(res.candidates[0].text, "个人热点")
        self.assertFalse(res.candidates[0].ocr_reliable)

    def test_list_row_estimate_three_coordinates(self):
        # 形成稳定的左对齐列表列，每行高度一致、间距一致
        specs = []
        for i, txt in enumerate(["飞行模式", "无线局域网", "蓝牙", "蜂窝网络", "个人热点"]):
            specs.append((txt, 0.95, 0.24, 0.45 + i * 0.055, 0.16, 0.024))
        rect = _make_result(specs)
        res = search_target(rect, "蓝牙")
        self.assertEqual(res.status, "ok", res.reason_text)
        self.assertEqual(res.target_type, "list_row_estimate")
        self.assertIsNotNone(res.click_point)
        cp = res.click_point
        # 点击点是列表行中心 (0.5W, 文字行中线)，不是 OCR 文字中心 x
        self.assertAlmostEqual(cp.rect_px[0], rect.mapping.width * 0.5, places=2)
        self.assertGreater(cp.rect_px[0], rect.lines[2].center_rect[0] + 50)
        # 三套坐标互相一致
        cx, cy = cp.camera_px
        back = rect.mapping.camera_to_norm(cx, cy)
        self.assertLess(math.hypot((back[0] - cp.screen_norm[0]) * rect.mapping.width,
                                   (back[1] - cp.screen_norm[1]) * rect.mapping.height), 0.1)
        js = res.to_json()
        json.dumps(js, ensure_ascii=False)
        self.assertEqual(len(js["click_point"]), 3)

    def test_outlier_row_gap_does_not_break_list_column(self):
        # 同列 5 行等距 + 1 行远离（约 2.7 倍行距，仍小于 6.2*bh）：
        # 2026-12-29 合成页诊断发现旧逻辑会把远行并入同一段，gap_cv 超限后整列退化为待确认。
        # 现在只并入与中位行距接近的相邻行：5 行列表可定位，孤立远行保持待确认。
        specs = []
        labels = ["飞行模式", "无线局域网", "蓝牙", "蜂窝网络", "个人热点"]
        for i, txt in enumerate(labels):
            specs.append((txt, 0.95, 0.24, 0.30 + i * 0.055, 0.16, 0.024))
        specs.append(("计算器", 0.95, 0.24, 0.30 + 5 * 0.055 + 0.055 * 1.7, 0.16, 0.024))
        rect = _make_result(specs)
        H = rect.mapping.height
        res = search_target(rect, "蓝牙")
        self.assertEqual(res.status, "ok", res.reason_text)
        self.assertEqual(res.target_type, "list_row_estimate")
        self.assertIsNotNone(res.click_point)
        cand = res.candidates[0]
        top, bottom = cand.click_region_rect[1], cand.click_region_rect[3]
        cy = rect.lines[2].center_rect[1]
        self.assertLess(top, cy)
        self.assertGreater(bottom, cy)
        # 行高估计取相邻行中线：约 0.055H 的一个行距
        self.assertAlmostEqual(bottom - top, 0.055 * H, delta=0.02 * H)
        # 远离列表的那一行（与上一行间隔 2.7 倍行距）不能仅凭自身就给出点击坐标
        far = search_target(rect, "计算器")
        self.assertEqual(far.status, "pending_confirmation")
        self.assertEqual(far.target_type, "ocr_text_center")
        self.assertIsNone(far.click_point)

    def test_heading_pending_and_plain_text_not_clicked(self):
        rect = _make_result([
            ("设置", 1.0, 0.25, 0.15, 0.15, 0.045),
            ("说明文字", 0.95, 0.50, 0.55, 0.25, 0.025),
        ])
        res = search_target(rect, "设置")
        self.assertEqual(res.status, "pending_confirmation")
        self.assertEqual(res.target_type, "heading")
        self.assertIsNone(res.click_point)
        res2 = search_target(rect, "说明文字")
        self.assertEqual(res2.status, "pending_confirmation")
        self.assertEqual(res2.target_type, "ocr_text_center")
        self.assertIsNone(res2.click_point)
        # 明确允许时才用文字中心
        res3 = search_target(rect, "说明文字", MatchConfig(allow_plain_text_center=True))
        self.assertEqual(res3.status, "ok")
        self.assertEqual(res3.target_type, "ocr_text_center")

    def test_icon_label_uses_icon_above_not_text_center(self):
        det = _synthetic_detection()
        mapping = ReadableScreenMapping.from_detection(det, flip_horizontal=True)
        W, H = mapping.width, mapping.height
        img = np.full((H, W, 3), 45, dtype=np.uint8)
        # 标签位置：屏幕下部居中；上方画一个高对比方形图标
        cx_f, cy_f = 0.5, 0.78
        bh_f, bw_f = 0.022, 0.10
        cx, cy = int(cx_f * W), int(cy_f * H)
        bh = int(bh_f * H)
        x0, x1 = cx - 45, cx + 45
        y1 = cy - bh // 2 - 6
        y0 = y1 - 90
        cv2.rectangle(img, (x0, y0), (x1, y1), (240, 240, 240), -1)
        line = _make_line(mapping, 0, "设置", 0.98, cx_f, cy_f, bw_f, bh_f)
        rect = ScreenOcrResult(ok=True, mapping=mapping, readable_image=img,
                               detection=det, lines=[line], reason_code="")
        res = search_target(rect, "设置")
        self.assertEqual(res.target_type, "app_icon_estimate")
        self.assertIsNotNone(res.click_point, (res.status, res.reason_text, res.candidates[0].warnings))
        # 图标中心应在文字中心上方，不能直接用文字中心
        self.assertLess(res.click_point.rect_px[1], line.center_rect[1] - 40)
        self.assertAlmostEqual(res.click_point.rect_px[0], cx, delta=8)

    def test_right_side_control_uses_row_region(self):
        specs = []
        for i, txt in enumerate(["飞行模式", "无线局域网", "蓝牙", "蜂窝网络"]):
            specs.append((txt, 0.95, 0.24, 0.40 + i * 0.055, 0.16, 0.024))
        specs.append(("开", 0.95, 0.83, 0.455, 0.05, 0.020))
        rect = _make_result(specs)
        res = search_target(rect, "开")
        self.assertEqual(res.status, "ok", res.reason_text)
        self.assertEqual(res.target_type, "button_row_estimate")
        self.assertGreater(res.click_point.rect_px[0], 0.65 * rect.mapping.width)


class CameraClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mode = "ok"
        img = np.full((1200, 1600, 3), 180, dtype=np.uint8)
        cv2.putText(img, "STILL", (200, 600), cv2.FONT_HERSHEY_SIMPLEX, 5, (0, 0, 0), 12)
        ok, buf = cv2.imencode(".jpg", img)
        cls.jpeg = buf.tobytes()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path not in ("/still", "/capture"):
                    self.send_error(404)
                    return
                if cls.mode == "fail":
                    self.send_error(500, "simulated")
                    return
                if self.path == "/capture":
                    small = np.full((600, 800, 3), 180, dtype=np.uint8)
                    ok2, b2 = cv2.imencode(".jpg", small)
                    data = b2.tobytes()
                else:
                    data = cls.jpeg
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.srv.daemon_threads = True
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        type(self).mode = "ok"

    def test_preview_and_still(self):
        c = CameraClient(self.base, timeout=2)
        r = c.fetch_still()
        self.assertTrue(r.ok, r.error_text)
        self.assertEqual((r.width, r.height), (1600, 1200))
        self.assertGreater(r.bytes, 100)
        p = c.fetch_preview()
        self.assertTrue(p.ok)
        self.assertEqual((p.width, p.height), (800, 600))
        self.assertEqual(c.state.successes, 2)
        self.assertEqual(c.state.consecutive_failures, 0)

    def test_failure_and_suspected_reconnect(self):
        c = CameraClient(self.base, timeout=2)
        self.assertTrue(c.fetch_still().ok)
        type(self).mode = "fail"
        for _ in range(3):
            r = c.fetch_still()
            self.assertFalse(r.ok)
            self.assertEqual(r.error_code, "HTTP_ERROR")
        self.assertEqual(c.state.consecutive_failures, 3)
        type(self).mode = "ok"
        r = c.fetch_still()
        self.assertTrue(r.ok)
        self.assertEqual(c.state.reconnects, 1)
        self.assertEqual(c.state.possible_reboots, 1)   # 仅标记“疑似”，不声称确认重启

    def test_unreachable_port_is_reported(self):
        c = CameraClient("http://127.0.0.1:1", timeout=0.5)
        r = c.fetch_still()
        self.assertFalse(r.ok)
        self.assertIn(r.error_code, ("NETWORK_UNREACHABLE", "CONNECTION_REFUSED", "NETWORK_ERROR", "TIMEOUT"))
        self.assertEqual(c.state.possible_reboots, 0)   # 从未成功过，不能叫重启


@unittest.skipUnless((EVAL_DIR / "B03_settings_1_3.jpg").exists(), "需要本地 B03 实拍调试样本")
class RealPipelineSmokeTests(unittest.TestCase):
    def test_real_settings_pipeline_and_target_search(self):
        warmup(OcrConfig())
        cfg = PipelineConfig(keep_candidates=False, want_edges=False)
        res = process_path(EVAL_DIR / "B03_settings_1_3.jpg", cfg)
        self.assertTrue(res.ok, res.reason_code)
        self.assertGreaterEqual(len(res.lines), 8)
        joined = [normalize_text(t) for t in res.texts]
        self.assertTrue(any("蓝牙" in t for t in joined))
        self.assertIsNotNone(res.mapping)
        self.assertGreater(res.timings["detect_ms"], 0)
        self.assertGreater(res.timings["ocr_ms"], 0)
        self.assertGreater(res.timings["total_ms"], res.timings["ocr_ms"] * 0.8)
        js = res.to_json()
        json.dumps(js, ensure_ascii=False)
        self.assertEqual(js["image_size"], [1600, 1200])
        # 一个真实列表行目标
        s = search_target(res, "蓝牙")
        self.assertEqual(s.status, "ok", s.reason_text)
        self.assertEqual(s.target_type, "list_row_estimate")
        self.assertIsNotNone(s.click_point)
        cp = s.click_point
        self.assertTrue(0 <= cp.screen_norm[0] <= 1 and 0 <= cp.screen_norm[1] <= 1)
        # 映射回摄像头后，再映射回 rect 应一致
        rx, ry = res.mapping.camera_to_rect(*cp.camera_px)
        self.assertLess(math.hypot(rx - cp.rect_px[0], ry - cp.rect_px[1]), 1e-3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
