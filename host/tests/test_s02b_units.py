# -*- coding: utf-8 -*-
"""S02-B 单元/集成测试（仅使用本机文件，不联网）。

运行（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m unittest host.tests.test_s02b_units -v
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

import cv2
import numpy as np

from host.ui import label_tool
from host.ui.debug_report import generate_debug_report
from host.ui.overlay import (
    draw_detection_overlay,
    draw_edges_image,
    encode_image_data_url,
)
from host.vision.coordinates import ScreenMapping, ScreenTracker
from host.vision.imageio import imread_any
from host.vision.screen_detector import (
    DetectConfig,
    ScreenDetection,
    compute_rectification,
    detect_screen,
    quad_aspect,
)

ROOT = Path(__file__).resolve().parents[2]
from host.tests.synthetic_cache import ensure_synthetic  # noqa: E402
SYN_DIR = ensure_synthetic()   # 公开合成图，缺失时由 make_synthetic.py 现场生成到 .cache/


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _rotation(deg: float, center=(0.0, 0.0)) -> np.ndarray:
    a = np.deg2rad(deg)
    c, s = np.cos(a), np.sin(a)
    cx, cy = center
    return np.array([
        [c, -s, cx - c * cx + s * cy],
        [s, c, cy - s * cx - c * cy],
        [0, 0, 1],
    ], dtype=np.float64)


def _apply_h(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    hom = np.column_stack([p, np.ones(len(p))])
    q = (H @ hom.T).T
    return (q[:, :2] / q[:, 2:3]).astype(np.float32)


class CoordinateMappingTests(unittest.TestCase):
    def setUp(self):
        self.quad = np.array([[700, 150], [1180, 170], [1160, 1030], [690, 1010]],
                             dtype=np.float32)
        img = np.zeros((1200, 1600, 3), dtype=np.uint8)
        self.H, self.size, _ = compute_rectification(
            img, self.quad, quad_aspect(self.quad), 720)

    def _det(self, quad=None):
        q = self.quad if quad is None else np.asarray(quad, dtype=np.float32)
        H, size, _ = compute_rectification(
            np.zeros((1200, 1600, 3), dtype=np.uint8), q, quad_aspect(q), 720)
        return ScreenDetection(ok=True, reason_code="OK", reason_text="检测成功",
                               corners=q, rectified_size=size, homography=H)

    def test_corner_normalized_roundtrip(self):
        det = self._det()
        m = ScreenMapping.from_detection(det)
        norms = [(0, 0), (1, 0), (1, 1), (0, 1)]
        for (u, v), corner in zip(norms, self.quad):
            got = np.array(m.normalized_to_camera(u, v))
            self.assertLess(np.linalg.norm(got - corner), 0.05)
        # 归一化中心 (0.5, 0.5) 按单应性映射到摄像头后，再映射回应为 (0.5, 0.5)
        cx, cy = m.normalized_to_camera(0.5, 0.5)
        back = np.array(m.camera_to_normalized(cx, cy))
        self.assertLess(np.linalg.norm(back - 0.5), 1e-6)

    def test_random_normalized_roundtrip(self):
        m = ScreenMapping.from_detection(self._det())
        rng = np.random.default_rng(1234)
        for _ in range(50):
            u, v = rng.uniform(0.05, 0.95, size=2)
            x, y = m.normalized_to_camera(float(u), float(v))
            u2, v2 = m.camera_to_normalized(x, y)
            self.assertLess(abs(u - u2), 1e-6)
            self.assertLess(abs(v - v2), 1e-6)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.quad = np.array([[700, 150], [1180, 170], [1160, 1030], [690, 1010]],
                             dtype=np.float32)
        self.det = ScreenDetection(ok=True, reason_code="OK", reason_text="检测成功",
                                   corners=self.quad)

    def _quad_det(self, quad):
        return ScreenDetection(ok=True, reason_code="OK", reason_text="检测成功",
                               corners=np.asarray(quad, dtype=np.float32))

    def test_stable_same_quad(self):
        tr = ScreenTracker()
        tr.set_reference(self.det)
        rep = tr.update(self.det)
        self.assertEqual(rep.status, "稳定")
        self.assertFalse(rep.recalibrate_required)

    def test_shift_triggers_recalibration(self):
        tr = ScreenTracker()
        tr.set_reference(self.det)
        moved = self.quad + np.array([90, 0], dtype=np.float32)
        rep = tr.update(self._quad_det(moved))
        self.assertEqual(rep.status, "位置变化")
        self.assertTrue(rep.recalibrate_required)
        self.assertGreaterEqual(rep.corner_shift_px, 89.0)

    def test_rotation_triggers_recalibration(self):
        tr = ScreenTracker()
        tr.set_reference(self.det)
        c = self.quad.mean(axis=0)
        H = _rotation(5.0, (float(c[0]), float(c[1])))
        rot = _apply_h(H, self.quad)
        rep = tr.update(self._quad_det(rot))
        self.assertEqual(rep.status, "位置变化")
        self.assertTrue(rep.recalibrate_required)

    def test_failed_detection_reports_lost(self):
        tr = ScreenTracker()
        tr.set_reference(self.det)
        fail = ScreenDetection(ok=False, reason_code="NO_CANDIDATE", reason_text="未找到候选")
        rep = tr.update(fail)
        self.assertEqual(rep.status, "检测丢失")
        self.assertTrue(rep.recalibrate_required)

    def test_first_update_sets_reference(self):
        tr = ScreenTracker()
        rep = tr.update(self.det)
        self.assertEqual(rep.status, "已建立参考")
        self.assertFalse(rep.recalibrate_required)
        self.assertTrue(tr.has_reference)


class DetectorAndOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = DetectConfig()

    def test_ok_synthetic_light(self):
        p = SYN_DIR / "syn_02_settings_light.png"
        img = imread_any(p)
        # 该用例验证“外壳 -> 显示区”内缩细化路径仍然可用（S02-A 行为，默认已关闭）。
        # 关闭 linefit 候选（它是 S02-B 新增策略）以单独覆盖旧的 approxPolyDP 路径。
        det = detect_screen(img, cfg=DetectConfig(refine_display=True, use_linefit_candidates=False),
                            want_rectified=True, want_debug=True)
        self.assertTrue(det.ok, msg=det.reason_code)
        self.assertIsNotNone(det.rectified)
        self.assertGreater(det.quality, 75)
        self.assertIn("display_refine", det.diagnostics)
        self.assertTrue(det.diagnostics["display_refine"].get("applied", False))
        gt = json.loads((SYN_DIR / "_gt.json").read_text(encoding="utf-8"))[p.name]["corners"]
        err = np.linalg.norm(det.corners.astype(np.float32) - np.asarray(gt, dtype=np.float32), axis=1)
        self.assertLess(float(err.mean()), 6.0)
        self.assertLess(float(err.max()), 12.0)

    def test_linefit_display_region_light(self):
        # S02-B 默认路径：linefit 候选直接给出显示区四边形，不再需要内缩细化
        p = SYN_DIR / "syn_02_settings_light.png"
        img = imread_any(p)
        det = detect_screen(img, cfg=DetectConfig(), want_rectified=False)
        self.assertTrue(det.ok, msg=det.reason_code)
        self.assertTrue(det.diagnostics.get("best_strategy", "").endswith("_linefit"))
        self.assertFalse(det.diagnostics["display_refine"].get("applied", False))
        gt = json.loads((SYN_DIR / "_gt.json").read_text(encoding="utf-8"))[p.name]["corners"]
        err = np.linalg.norm(det.corners.astype(np.float32) - np.asarray(gt, dtype=np.float32), axis=1)
        self.assertLess(float(err.mean()), 6.0)
        self.assertLess(float(err.max()), 12.0)

    def test_ok_synthetic_dark(self):
        p = SYN_DIR / "syn_03_settings_dark.png"
        img = imread_any(p)
        det = detect_screen(img, cfg=self.cfg, want_rectified=True, want_debug=False)
        self.assertTrue(det.ok, msg=det.reason_code)
        self.assertGreater(det.quality, 75)

    def test_default_config_skips_display_refine(self):
        p = SYN_DIR / "syn_02_settings_light.png"
        det = detect_screen(imread_any(p), cfg=self.cfg, want_rectified=False)
        self.assertTrue(det.ok, msg=det.reason_code)
        self.assertFalse(det.diagnostics["display_refine"].get("applied", False))
        self.assertEqual(det.diagnostics["display_refine"].get("reason"), "disabled")

    def test_blank_negative_rejected(self):
        p = SYN_DIR / "neg_03_white_paper.png"
        det = detect_screen(imread_any(p), cfg=self.cfg, want_rectified=False)
        self.assertFalse(det.ok)
        self.assertEqual(det.reason_code, "BLANK_REJECTED")
        self.assertIsNone(det.corners)

    def test_invalid_image(self):
        det = detect_screen(None, cfg=self.cfg, want_rectified=False)
        self.assertFalse(det.ok)
        self.assertEqual(det.reason_code, "INVALID_IMAGE")

    def test_overlay_and_data_url(self):
        p = SYN_DIR / "syn_01_white_page.png"
        img = imread_any(p)
        det = detect_screen(img, cfg=self.cfg, want_rectified=True, want_debug=True)
        ov = draw_detection_overlay(img, det, max_width=640)
        ed = draw_edges_image(det, max_width=640)
        self.assertEqual(ov.shape[1], 640)
        self.assertLessEqual(ed.shape[1], 640)
        self.assertGreater(int(ov.std()), 5)
        url = encode_image_data_url(ov, ".jpg", 80)
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))


class BalancePenaltyTests(unittest.TestCase):
    """对边长度失衡罚分（S02-B 新增）：明显被拉成梯形的候选要扣分。"""

    @staticmethod
    def _scene():
        h, w = 700, 900
        gray = np.full((h, w), 40, np.uint8)
        quad = np.array([[100, 200], [500, 200], [470, 420], [160, 420]], np.float32)
        cv2.fillConvexPoly(gray, quad.astype(np.int32).reshape(-1, 1, 2), 200)
        rng = np.random.default_rng(7)
        for _ in range(80):
            x = int(rng.integers(170, 430))
            y = int(rng.integers(215, 400))
            cv2.rectangle(gray, (x, y), (x + int(rng.integers(8, 26)), y + int(rng.integers(4, 14))), 70, -1)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        edge = cv2.Canny(gray, 60, 160)
        edge_dist = cv2.distanceTransform(255 - edge, cv2.DIST_L2, 3)
        return quad, gray, edge, edge_dist, float(h * w)

    def test_imbalanced_quad_is_penalized(self):
        from host.vision import screen_detector as sd
        quad, gray, edge, edge_dist, img_area = self._scene()
        cfg = DetectConfig()
        ok_on, score_on, parts_on, code_on = sd._score_quad(quad, gray, edge, edge_dist, img_area, cfg)
        self.assertTrue(ok_on, msg=code_on)
        self.assertGreater(parts_on["opposite_ratio"], cfg.quad_balance_start)
        self.assertLess(parts_on["balance_factor"], 1.0)
        # 把罚分阈值调高等于关闭该策略，得分应更高，比值应等于 balance_factor
        cfg_off = DetectConfig(quad_balance_start=10.0)
        ok_off, score_off, parts_off, code_off = sd._score_quad(quad, gray, edge, edge_dist, img_area, cfg_off)
        self.assertTrue(ok_off, msg=code_off)
        self.assertEqual(parts_off["balance_factor"], 1.0)
        self.assertLess(score_on, score_off)
        self.assertAlmostEqual(score_on / score_off, parts_on["balance_factor"], delta=0.002)


class DebugReportTests(unittest.TestCase):
    def test_generate_report_single(self):
        p = SYN_DIR / "syn_02_settings_light.png"
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "debug"
            res = generate_debug_report([p], out, max_width=480)
            self.assertEqual(res["n"], 1)
            self.assertEqual(res["n_ok"], 1)
            index = Path(res["index"])
            self.assertTrue(index.exists())
            html = index.read_text(encoding="utf-8")
            for needle in ["可视化调试总览", "syn_02_settings_light.png", "检测成功", "绿色：识别成功的屏幕轮廓"]:
                self.assertIn(needle, html)
            detail = (out / "detail_0000.html").read_text(encoding="utf-8")
            for needle in ["摄像头原始图像", "边缘检测结果", "轮廓、角点与中心", "透视矫正后的屏幕画面",
                           "检测质量评分", "算法处理耗时", "屏幕四角坐标", "data:image/"]:
                self.assertIn(needle, detail)
            manifest = json.loads((out / "debug_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["n"], 1)


class LabelToolTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.img_path = self.dir / "sample.png"
        img = np.zeros((240, 320, 3), dtype=np.uint8)
        img[:] = (40, 80, 120)
        cv2.imwrite(str(self.img_path), img)
        self.orig_hash = _sha256(self.img_path)
        self.srv = label_tool.make_server(self.dir, port=0, quiet=True)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)
        self.td.cleanup()

    def _get_json(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_list_and_save_gt(self):
        data = self._get_json("/api/images")
        self.assertEqual(len(data["images"]), 1)
        self.assertFalse(data["images"][0]["has_gt"])
        self.assertEqual(data["images"][0]["width"], 320)

        payload = json.dumps({
            "name": "sample.png",
            "corners": [[10, 20], [300, 20], [300, 220], [10, 220]],
        }).encode("utf-8")
        req = urllib.request.Request(self.base + "/api/save", data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            saved = json.loads(r.read().decode("utf-8"))
        self.assertTrue(saved["ok"])
        gt_path = self.dir / "sample.gt.json"
        self.assertTrue(gt_path.exists())
        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        self.assertEqual(gt["corners"], [[10.0, 20.0], [300.0, 20.0], [300.0, 220.0], [10.0, 220.0]])
        self.assertEqual(gt["order"], ["TL", "TR", "BR", "BL"])
        # 原始照片必须未被改写
        self.assertEqual(_sha256(self.img_path), self.orig_hash)

        data2 = self._get_json("/api/images")
        self.assertTrue(data2["images"][0]["has_gt"])

    def test_bad_save_rejected(self):
        bad_cases = [
            {"name": "sample.png", "corners": [[1, 1], [2, 2]]},
            {"name": "missing.png", "corners": [[1, 1], [2, 2], [3, 3], [4, 4]]},
            {"name": "sample.png", "corners": [[1, 1], [2, 2], [3, 3], [999, 4]]},
        ]
        for body in bad_cases:
            req = urllib.request.Request(self.base + "/api/save",
                                         data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(req, timeout=5)

    def test_image_endpoint(self):
        with urllib.request.urlopen(self.base + "/image?name=sample.png", timeout=5) as r:
            data = r.read()
        self.assertEqual(data, self.img_path.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
