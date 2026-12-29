# -*- coding: utf-8 -*-
"""S03 验收公共逻辑、验收测试页与引导式采集工具测试（本地，不联网）。"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from host.ocr.acceptance import (
    EXPECTED_STATUS, SCHEMA_GT, gt_path_for_image, judge_test, label_recall_for_page,
    make_gt_record, point_in_gt, stats, validate_gt_rect,
)
from host.ocr.mapping import ReadableScreenMapping, TargetPoint
from host.ocr.pipeline import PipelineConfig
from host.ocr.target_search import TargetResult
from host.tools import s03_accept_page, s03_capture
from host.vision.screen_detector import ScreenDetection, compute_rectification, quad_aspect

ROOT = Path(__file__).resolve().parents[2]
# 公开的合成测试页（由 host/tools/s03_accept_page.py 生成，仓库内随源码保存；不含私人照片）
PAGE_DIR = ROOT / "host" / "tests" / "fixtures" / "s03_acceptance_page"


def _mapping():
    quad = np.array([[700, 150], [1180, 170], [1160, 1030], [690, 1010]], dtype=np.float32)
    img = np.zeros((1200, 1600, 3), dtype=np.uint8)
    H, rsize, _ = compute_rectification(img, quad, quad_aspect(quad), 720)
    det = ScreenDetection(ok=True, reason_code="OK", reason_text="ok", quality=90.0,
                          corners=quad, rectified_size=rsize, homography=H)
    return ReadableScreenMapping.from_detection(det, flip_horizontal=True)


def _cand(text, match_type="exact", top=True, reliable=True):
    from host.ocr.target_search import normalize_text
    return SimpleNamespace(text=text, match_type=match_type, eligible_top_tier=top,
                           ocr_reliable=reliable, ocr_score=0.95,
                           line_index=0, match_score=1.0, target_type="list_row_estimate",
                           click_status="ready", reasons=[], warnings=[], uncertainty_px=1.0,
                           text_box_rect=[], text_box_camera=[], text_box_screen_norm=[],
                           text_center=None, click_point=None, click_region_rect=None,
                           click_region_screen_norm=None, click_region_camera=None,
                           click_confidence=0.9, to_json=lambda: {})


def _target(status, ok=False, click=None, cands=None, code="X", query="蓝牙"):
    from host.ocr.target_search import normalize_text
    return TargetResult(query=query, query_normalized=normalize_text(query), status=status,
                        ok=ok, reason_code=code, reason_text=code, candidates=list(cands or []),
                        selected=None, click_point=click, click_confidence=0.9,
                        elapsed_ms=1.0)


class AcceptancePageTests(unittest.TestCase):
    def test_generated_pages_layout_and_content(self):
        meta = json.loads((PAGE_DIR / "page_layout.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["rows"], s03_accept_page.ROWS)
        self.assertEqual(len(meta["rows"]), 9)
        self.assertEqual(meta["rows"].count("相册"), 2)
        self.assertNotIn("计算器", meta["rows"])
        self.assertEqual(set(meta["pages"].keys()), {"light", "dark", "small"})
        for key, page in meta["pages"].items():
            path = PAGE_DIR / page["file"]
            self.assertTrue(path.is_file(), path)
            with Image.open(path) as im:
                self.assertEqual(im.size, (1080, 1920), key)
            self.assertEqual(len(page["rows"]), 9, key)
            self.assertEqual([r["label"] for r in page["rows"]], s03_accept_page.ROWS)
            for row in page["rows"]:
                x0, y0, x1, y1 = row["card_px"]
                self.assertLess(x0, x1)
                self.assertLess(y0, y1)
                self.assertGreaterEqual(x0, 0)
                self.assertLessEqual(x1, 1080)
                self.assertLessEqual(y1, 1920)

    def test_index_html_braces_and_links(self):
        self.assertNotIn("{{", s03_accept_page.INDEX_HTML)
        self.assertNotIn("}}", s03_accept_page.INDEX_HTML)
        for key in ("light", "dark", "small"):
            self.assertIn(f'/page/{key}', s03_accept_page.INDEX_HTML)

    def test_http_handler_routes(self):
        styles = s03_accept_page._styles()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), s03_accept_page.make_handler(PAGE_DIR, styles))
        srv.daemon_threads = True
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            with urllib.request.urlopen(base + "/", timeout=5) as r:
                self.assertEqual(r.status, 200)
                html = r.read().decode("utf-8")
                self.assertNotIn("{{", html)
                self.assertIn("/page/light", html)
            for key in ("light", "dark", "small"):
                with urllib.request.urlopen(base + f"/page/{key}", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn(f'/image/{key}.png', r.read().decode("utf-8"))
                with urllib.request.urlopen(base + f"/image/{key}.png", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual(r.headers.get_content_type(), "image/png")
                    self.assertGreater(len(r.read()), 1000)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(base + "/not-found", timeout=5)
            self.assertEqual(cm.exception.code, 404)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


class AcceptanceLogicTests(unittest.TestCase):
    def setUp(self):
        self.m = _mapping()
        self.size = (self.m.width, self.m.height)

    def test_validate_gt_rect(self):
        W, H = self.size
        self.assertIsNone(validate_gt_rect([40, 60, W - 40, 200], W, H))
        self.assertIn("没有矩形", validate_gt_rect(None, W, H))
        self.assertIn("超出", validate_gt_rect([-1, 10, 300, 100], W, H))
        self.assertIn("太窄", validate_gt_rect([100, 100, 102, 300], W, H))

    def test_make_gt_roundtrip_three_coordinates(self):
        rect = [50.0, 100.0, self.m.width - 60.0, 260.0]
        gt = make_gt_record(self.m, self.size, "蓝牙", rect, "A01.jpg", "abc", "note")
        self.assertEqual(gt["schema"], SCHEMA_GT)
        self.assertEqual(gt["query_normalized"], "蓝牙")
        self.assertTrue(gt["human_confirmed"])
        self.assertEqual(gt["rect_px"], rect)
        self.assertEqual(len(gt["rect_screen_norm"]), 4)
        self.assertEqual(len(gt["rect_camera_px"]), 4)
        p = self.m.make_point((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
        self.assertTrue(point_in_gt(p, gt)["inside_all"])
        # 很靠外的一点不应在 GT 内
        self.assertFalse(point_in_gt(self.m.make_point(1, 1), gt)["inside_all"])
        self.assertEqual(gt_path_for_image("dir/A01_light.jpg").name, "A01_light.s03gt.json")

    def test_judge_positive(self):
        rect = [50.0, 100.0, self.m.width - 60.0, 260.0]
        gt = make_gt_record(self.m, self.size, "蓝牙", rect, "A01.jpg")
        inside = self.m.make_point((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
        outside = self.m.make_point(5, 5)
        tr_ok = _target("ok", True, inside, [_cand("蓝牙")])
        j = judge_test({"type": "positive", "query": "蓝牙"}, tr_ok, gt)
        self.assertTrue(j["success"], j)
        self.assertEqual(j["failure_code"], "")
        self.assertTrue(j["inside_all"])
        j2 = judge_test({"type": "positive", "query": "蓝牙"},
                        _target("ok", True, outside, [_cand("蓝牙")]), gt)
        self.assertFalse(j2["success"])
        self.assertEqual(j2["failure_code"], "CLICK_OUTSIDE_GT")
        j3 = judge_test({"type": "positive", "query": "蓝牙"}, tr_ok, None)
        self.assertEqual(j3["failure_code"], "GT_MISSING")

    def test_judge_duplicate_missing_low_conf(self):
        c1, c2 = _cand("相册"), _cand("相册")
        good_dup = _target("needs_choice", False, None, [c1, c2], query="相册")
        j = judge_test({"type": "duplicate", "query": "相册"}, good_dup)
        self.assertTrue(j["success"], j)
        self.assertEqual(j["exact_top_candidates"], 2)
        bad_dup = _target("needs_choice", False, self.m.make_point(100, 100), [c1, c2], query="相册")
        j = judge_test({"type": "duplicate", "query": "相册"}, bad_dup)
        self.assertEqual(j["failure_code"], "UNSAFE_CLICK_OUTPUT")

        good_missing = _target("not_found", False, None, query="计算器")
        self.assertTrue(judge_test({"type": "missing", "query": "计算器"}, good_missing)["success"])
        bad_missing = _target("not_found", False, self.m.make_point(100, 100), query="计算器")
        self.assertEqual(judge_test({"type": "missing", "query": "计算器"}, bad_missing)["failure_code"],
                         "UNSAFE_CLICK_OUTPUT")

        lowc = _cand("蓝牙", top=True, reliable=False)
        good_low = _target("low_confidence_rejected", False, None, [lowc], query="蓝牙")
        jl = judge_test({"type": "low_conf_natural", "query": "蓝牙"}, good_low)
        self.assertTrue(jl["success"])
        self.assertTrue(jl["strict_low_confidence_rejected"])
        notfound = _target("not_found", False, None, [], query="蓝牙")
        jn = judge_test({"type": "low_conf_natural", "query": "蓝牙"}, notfound)
        self.assertFalse(jn["success"])
        self.assertTrue(jn["safe_refusal"])

    def test_stats_and_label_recall(self):
        s = stats([10, 20, 30])
        self.assertEqual(s, {"n": 3, "mean": 20.0, "median": 20.0, "min": 10.0, "max": 30.0})
        s0 = stats([])
        self.assertEqual(s0["n"], 0)
        rows = ["蓝牙", "相册", "相册", "电池"]
        self.assertEqual(label_recall_for_page(["蓝牙", "相册", "电池"], rows),
                         {"matched": 3, "total": 4, "recall": 0.75})
        self.assertEqual(label_recall_for_page(["蓝牙", "相册", "相册", "电池"], rows)["recall"], 1.0)


class CaptureToolTests(unittest.TestCase):
    def test_scenes_cover_acceptance_requirements(self):
        scenes = s03_capture.SCENES
        self.assertEqual(len(scenes), 11)
        ids = [s["shot_id"] for s in scenes]
        self.assertEqual(len(ids), len(set(ids)))
        all_tests = [t for s in scenes for t in s["tests"]]
        positives = [t for t in all_tests if t["type"] == "positive"]
        self.assertEqual(len(positives), 10)
        queries = {t["query"] for t in positives}
        self.assertGreaterEqual(len(queries), 3)
        types = [t["type"] for t in all_tests]
        self.assertIn("duplicate", types)
        self.assertIn("missing", types)
        self.assertIn("low_conf_natural", types)
        rows = set(s03_accept_page.ROWS)
        for t in all_tests:
            if t["type"] in ("positive", "duplicate"):
                self.assertIn(t["query"], rows)
        self.assertNotIn("计算器", rows)

    def test_save_unique_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            p1 = s03_capture.save_unique(d, "A01_light_center", b"one")
            p2 = s03_capture.save_unique(d, "A01_light_center", b"two")
            self.assertNotEqual(p1, p2)
            self.assertEqual(p1.read_bytes(), b"one")
            self.assertEqual(p2.read_bytes(), b"two")
            self.assertTrue(p2.name.endswith("_2.jpg"))

    def test_session_upsert_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            s = s03_capture.load_session(d)
            self.assertEqual(s["schema"], "phonebot-s03-acceptance-session/1")
            s03_capture.upsert_shot(s, {"shot_id": "A02", "file": "a2.jpg"})
            s03_capture.upsert_shot(s, {"shot_id": "A01", "file": "a1.jpg"})
            s03_capture.upsert_shot(s, {"shot_id": "A02", "file": "a2b.jpg"})
            s03_capture.save_session(d, s)
            s2 = s03_capture.load_session(d)
            self.assertEqual([x["shot_id"] for x in s2["shots"]], ["A01", "A02"])
            self.assertEqual(s03_capture.active_shot(s2, "A02")["file"], "a2b.jpg")


if __name__ == "__main__":
    unittest.main()
