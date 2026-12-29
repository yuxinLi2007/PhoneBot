# -*- coding: utf-8 -*-
"""S03 正式验收离线评测脚本 host/tools/s03_eval.py 的单元测试（本地，不联网、不跑真实 OCR）。

用假的 process_image / search_target 替换真实流水线，验证：
  - 拒绝覆盖已有输出目录；
  - 正样本必须“点击点三套坐标都落在人工 GT 内”才算成功；
  - GT 缺失 / 未确认 / 查询词不一致 / SHA 不一致 / schema 错 → GT_INVALID，不得计成功；
  - duplicate / missing / 天然低置信度 / 受控低置信度的判定与统计；
  - 受控低置信度（门槛提到 1.01）必须计入 low_confidence_controlled 统计（回归测试）；
  - 验收条件逐项计算与 overall_pass；
  - 输出文件（eval.json / summary.txt / overlays / contact_sheet.jpg）与 main() 退出码。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

from host.ocr.acceptance import (
    SCHEMA_GT, gt_path_for_image, make_gt_record, save_json, sha256_file,
)
from host.ocr.mapping import ReadableScreenMapping
from host.ocr.target_search import MatchConfig, TargetResult, normalize_text
from host.tools import s03_eval
from host.tools.s03_capture import SCENES
from host.vision.screen_detector import ScreenDetection, compute_rectification, quad_aspect

PAGE_TEXTS = ["蓝牙", "无线局域网", "显示与亮度", "声音与振动", "电池", "存储",
              "个人热点", "相册", "相册", "计算器"]


def _fake_mapping() -> ReadableScreenMapping:
    quad = np.array([[700, 150], [1180, 170], [1160, 1030], [690, 1010]], dtype=np.float32)
    img = np.zeros((1200, 1600, 3), dtype=np.uint8)
    H, rsize, _ = compute_rectification(img, quad, quad_aspect(quad), 720)
    det = ScreenDetection(ok=True, reason_code="OK", reason_text="ok", quality=90.0,
                          corners=quad, rectified_size=rsize, homography=H)
    return ReadableScreenMapping.from_detection(det, flip_horizontal=True)


def _cand(text, line_index=0):
    return SimpleNamespace(text=text, match_type="exact", eligible_top_tier=True,
                           ocr_reliable=True, ocr_score=0.95, line_index=line_index,
                           to_json=lambda: {"text": text, "line_index": line_index})


def _mk_result(query, status, ok=False, click_point=None, candidates=None, selected=None,
               reason_code="", elapsed_ms=2.5):
    return TargetResult(query=query, query_normalized=normalize_text(query), status=status,
                        ok=ok, reason_code=reason_code or status.upper(),
                        reason_text=reason_code or status, candidates=list(candidates or []),
                        selected=selected, click_point=click_point,
                        click_confidence=0.9 if click_point is not None else 0.0,
                        elapsed_ms=elapsed_ms)


class _FakeLine:
    def __init__(self, text, score):
        self.text = text
        self.score = score


class _FakeDetection:
    ok = True


class _FakeResult:
    def __init__(self, source, texts):
        self.ok = True
        self.reason_code = "OK"
        self.reason_text = ""
        self.source = source
        self.lines = [_FakeLine(t, 0.95) for t in texts]
        self.texts = list(texts)
        self.timings = {"total_ms": 100.0, "detect_ms": 10.0, "preprocess_ms": 5.0, "ocr_ms": 80.0}
        self.detection = _FakeDetection()
        self.mapping = object()

    def to_json(self, include_lines=True):
        return {"ok": self.ok, "reason_code": self.reason_code, "source": self.source,
                "lines": [{"text": l.text, "score": l.score} for l in self.lines],
                "text_count": len(self.lines), "timings_ms": dict(self.timings)}


def _fake_draw(*args, **kwargs):
    return np.zeros((30, 40, 3), dtype=np.uint8)


class S03EvalToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="phonebot_s03_eval_"))
        self.mapping = _fake_mapping()
        w, h = self.mapping.width, self.mapping.height
        self.rect = [round(0.15 * w, 1), round(0.30 * h, 1),
                     round(0.85 * w, 1), round(0.42 * h, 1)]
        self.sess = self.tmp / "acceptance_test"
        self.sess.mkdir()
        shots = []
        self.plan = {}
        for scene in SCENES:
            sid = scene["shot_id"]
            fname = f"{sid}.png"
            Image.new("RGB", (64, 48), (40, 40, 40)).save(self.sess / fname)
            shots.append({"shot_id": sid, "slug": scene["slug"], "title": scene["title"],
                          "page": scene["page"], "file": fname,
                          "sha256": sha256_file(self.sess / fname),
                          "captured_at": "2026-12-29 16:30:00",
                          "tests": [dict(t) for t in scene["tests"]]})
            for t in scene["tests"]:
                typ = t["type"]
                kind = {"positive": "positive", "duplicate": "duplicate",
                        "missing": "not_found", "low_conf_natural": "low_conf"}[typ]
                self.plan[(fname, t["query"])] = {"kind": kind}
        save_json(self.sess / "_capture_session.json",
                  {"schema": "phonebot-s03-acceptance-session/1",
                   "created_at": "2026-12-29 16:30:00", "updated_at": "2026-12-29 16:30:00",
                   "shots": shots, "attempts": []})
        self.shots = shots
        self._write_positive_gts()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- 工具 ----
    def _write_positive_gts(self):
        for shot in self.shots:
            for t in shot["tests"]:
                if t["type"] != "positive":
                    continue
                rec = make_gt_record(self.mapping, (self.mapping.width, self.mapping.height),
                                     t["query"], self.rect, shot["file"],
                                     source_sha256=shot["sha256"])
                save_json(gt_path_for_image(self.sess / shot["file"]), rec)

    def _fake_search(self, result, query, cfg=None):
        cfg = cfg or MatchConfig()
        # 受控低置信度：门槛提到 1.01 → 必须拒绝且不给坐标
        if float(cfg.min_ocr_score) > 1.0:
            return _mk_result(query, "low_confidence_rejected", ok=False,
                              reason_code="LOW_CONFIDENCE_REJECTED")
        kind = self.plan[(result.source, query)]["kind"]
        if kind in ("positive", "outside"):
            if kind == "positive":
                x0, y0, x1, y1 = self.rect
                pt = self.mapping.make_point((x0 + x1) / 2.0, (y0 + y1) / 2.0)
            else:
                pt = self.mapping.make_point(self.mapping.width * 0.95, self.mapping.height * 0.95)
            c = _cand(query)
            return _mk_result(query, "ok", ok=True, click_point=pt, candidates=[c], selected=c)
        if kind == "duplicate":
            c1, c2 = _cand(query, 0), _cand(query, 1)
            return _mk_result(query, "needs_choice", ok=False, candidates=[c1, c2],
                              reason_code="MULTIPLE_CANDIDATES")
        if kind == "duplicate_click":
            c1, c2 = _cand(query, 0), _cand(query, 1)
            pt = self.mapping.make_point(self.mapping.width * 0.5, self.mapping.height * 0.5)
            return _mk_result(query, "needs_choice", ok=False, candidates=[c1, c2],
                              click_point=pt, reason_code="MULTIPLE_CANDIDATES")
        if kind == "not_found":
            return _mk_result(query, "not_found", ok=False, reason_code="NOT_FOUND")
        if kind == "low_conf":
            return _mk_result(query, "low_confidence_rejected", ok=False,
                              reason_code="LOW_CONFIDENCE_REJECTED")
        raise AssertionError(f"unknown plan kind: {kind}")

    def _fake_process(self, img, cfg=None, source="", load_ms=0.0):
        return _FakeResult(source, PAGE_TEXTS)

    def _run(self, out, do_warmup=True, write_overlays=False, max_shots=None):
        with mock.patch.object(s03_eval, "process_image", self._fake_process), \
             mock.patch.object(s03_eval, "search_target", self._fake_search), \
             mock.patch.object(s03_eval, "warmup_inference", lambda cfg=None: 12.5), \
             mock.patch.object(s03_eval, "draw_raw_overlay", _fake_draw), \
             mock.patch.object(s03_eval, "draw_readable_overlay", _fake_draw), \
             mock.patch.object(s03_eval, "draw_edge_overlay", _fake_draw):
            return s03_eval.evaluate_session(self.sess, out, do_warmup=do_warmup,
                                             max_shots=max_shots,
                                             write_overlays=write_overlays)

    def _run_main(self, argv):
        with mock.patch.object(s03_eval, "process_image", self._fake_process), \
             mock.patch.object(s03_eval, "search_target", self._fake_search), \
             mock.patch.object(s03_eval, "warmup_inference", lambda cfg=None: 12.5), \
             mock.patch.object(s03_eval, "draw_raw_overlay", _fake_draw), \
             mock.patch.object(s03_eval, "draw_readable_overlay", _fake_draw), \
             mock.patch.object(s03_eval, "draw_edge_overlay", _fake_draw):
            return s03_eval.main(argv)

    # ---- 测试 ----
    def test_full_pass_session(self):
        out = self.tmp / "eval_out"
        res = self._run(out, do_warmup=True, write_overlays=True)
        s = res["summary"]
        self.assertEqual(s["shot_count"], 11)
        self.assertEqual(s["screen_detected"], 11)
        self.assertEqual(s["ocr_nonempty"], 11)
        # 标签级召回按“照片 × 页面 9 个标签”累计：11 张 × 9 = 99
        self.assertEqual(s["ocr_label_recall"]["matched"], 99)
        self.assertEqual(s["ocr_label_recall"]["total"], 99)
        self.assertEqual(s["ocr_label_recall"]["recall"], 1.0)
        self.assertEqual(s["positive_tests"]["total"], 10)
        self.assertEqual(s["positive_tests"]["located_inside_gt"], 10)
        self.assertEqual(s["positive_tests"]["location_success_rate"], 1.0)
        self.assertEqual(s["positive_tests"]["search_success_rate"], 1.0)
        self.assertEqual(s["positive_tests"]["distinct_query_count"], 7)
        self.assertEqual(s["duplicate"]["total"], 1)
        self.assertEqual(s["duplicate"]["passed"], 1)
        self.assertEqual(s["missing"]["total"], 1)
        self.assertEqual(s["missing"]["passed"], 1)

        # 天然低置信度：严格通过；受控低置信度（回归）：必须被计入统计
        self.assertEqual(s["low_confidence_natural"]["total"], 1)
        self.assertEqual(s["low_confidence_natural"]["passed"], 1)
        self.assertEqual(s["low_confidence_natural"]["strict_rejected"], 1)
        self.assertEqual(s["low_confidence_controlled"]["total"], 1)
        self.assertEqual(s["low_confidence_controlled"]["passed"], 1)
        self.assertTrue(s["low_confidence_controlled"]["detail"]["performed"])
        self.assertEqual(s["low_confidence_controlled"]["detail"]["controlled_status"],
                         "low_confidence_rejected")
        self.assertIsNone(s["low_confidence_controlled"]["detail"]["controlled_click_point"])

        self.assertEqual(s["error_target_rejection"]["total"], 3)
        self.assertEqual(s["error_target_rejection"]["passed"], 3)
        self.assertEqual(s["negative_safety_all"]["total"], 4)
        self.assertEqual(s["negative_safety_all"]["passed"], 4)

        self.assertEqual(s["failures"], [])
        self.assertEqual(s["failure_counts"], {})
        self.assertEqual(s["missing_shot_ids"], [])
        self.assertEqual(s["warmup_inference_ms"], 12.5)
        self.assertTrue(s["overall_pass"])
        self.assertEqual(len(s["acceptance_criteria"]), 9)
        self.assertTrue(all(s["acceptance_criteria"].values()), s["acceptance_criteria"])

        t = s["timings_ms"]["positive_end_to_end"]
        self.assertEqual(t["n"], 10)
        self.assertAlmostEqual(t["mean"], 102.5, places=1)
        self.assertAlmostEqual(t["median"], 102.5, places=1)
        self.assertAlmostEqual(t["max"], 102.5, places=1)
        self.assertEqual(s["timings_ms"]["positive_search"]["n"], 10)

        # 输出文件
        payload = json.loads((out / "eval.json").read_text(encoding="utf-8"))
        self.assertTrue(payload["summary"]["overall_pass"])
        self.assertEqual(len(payload["shots"]), 11)
        self.assertTrue(payload["controlled_low_confidence"]["performed"])
        text = (out / "summary.txt").read_text(encoding="utf-8")
        self.assertIn("验收条件全部满足: True", text)
        self.assertIn("受控低置信度拒绝: 1/1", text)
        self.assertNotIn("[FAIL]", text)
        self.assertEqual(text.count("[PASS]"), 9)
        overlays = sorted((out / "overlays").glob("*.jpg"))
        self.assertEqual(len(overlays), 33)
        self.assertTrue((out / "contact_sheet.jpg").is_file())

    def test_no_overlays_no_warmup(self):
        out = self.tmp / "eval_plain"
        res = self._run(out, do_warmup=False, write_overlays=False)
        self.assertFalse((out / "overlays").exists())
        self.assertFalse((out / "contact_sheet.jpg").exists())
        self.assertIsNone(res["summary"]["warmup_inference_ms"])
        self.assertTrue(res["summary"]["overall_pass"])

    def test_refuses_to_overwrite_existing_out_dir(self):
        out = self.tmp / "eval_exists"
        out.mkdir()
        with self.assertRaises(FileExistsError):
            s03_eval.evaluate_session(self.sess, out, do_warmup=False, write_overlays=False)

    def test_missing_gt_is_invalid_not_success(self):
        gt_path_for_image(self.sess / "A01.png").unlink()
        s = self._run(self.tmp / "eval_missing_gt")["summary"]
        self.assertEqual(s["positive_tests"]["total"], 10)
        self.assertEqual(s["positive_tests"]["located_inside_gt"], 9)
        self.assertEqual(len(s["failures"]), 1)
        f = s["failures"][0]
        self.assertEqual(f["shot_id"], "A01")
        self.assertEqual(f["test_type"], "positive")
        self.assertEqual(f["failure_code"], "GT_INVALID")
        self.assertIn("缺少人工 GT", f["failure_detail"])
        self.assertEqual(s["failure_counts"].get("positive:GT_INVALID"), 1)
        self.assertFalse(s["acceptance_criteria"]["all_positive_gt_human_confirmed_and_valid"])
        self.assertFalse(s["overall_pass"])

    def test_gt_content_invalid_variants(self):
        gp = gt_path_for_image(self.sess / "A01.png")
        base = json.loads(gp.read_text(encoding="utf-8"))
        variants = [
            ({"human_confirmed": False}, "human_confirmed"),
            ({"query": "电池"}, "query"),
            ({"source_sha256": "0" * 64}, "source_sha256"),
            ({"schema": "other/1"}, "schema"),
            ({"file": "other.png"}, "文件名"),
        ]
        for mutate, keyword in variants:
            with self.subTest(mutate=mutate):
                bad = dict(base)
                bad.update(mutate)
                gp.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
                out = self.tmp / ("eval_invalid_" + keyword)
                s = self._run(out)["summary"]
                f = [x for x in s["failures"] if x["shot_id"] == "A01"]
                self.assertEqual(len(f), 1, s["failures"])
                self.assertEqual(f[0]["failure_code"], "GT_INVALID")
                self.assertIn(keyword, f[0]["failure_detail"])
                self.assertFalse(s["overall_pass"])
        # 非法 JSON
        gp.write_text("{broken", encoding="utf-8")
        s = self._run(self.tmp / "eval_badjson")["summary"]
        f = [x for x in s["failures"] if x["shot_id"] == "A01"]
        self.assertEqual(f[0]["failure_code"], "GT_INVALID")
        self.assertIn("读取失败", f[0]["failure_detail"])

    def test_load_gt_helper_errors(self):
        img = self.sess / "A01.png"
        shot = self.shots[0]
        sha = shot["sha256"]
        gt, err = s03_eval._load_gt_for_positive(img, "A01.png", "蓝牙", sha)
        self.assertEqual(err, "")
        self.assertEqual(gt["schema"], SCHEMA_GT)

        gt, err = s03_eval._load_gt_for_positive(img, "A01.png", "电池", sha)
        self.assertIsNone(gt)
        self.assertIn("query", err)

        gt, err = s03_eval._load_gt_for_positive(img, "A01.png", "蓝牙", "f" * 64)
        self.assertIsNone(gt)
        self.assertIn("source_sha256", err)

        gt, err = s03_eval._load_gt_for_positive(self.sess / "A11.png", "A11.png", "蓝牙", sha)
        self.assertIsNone(gt)
        self.assertIn("缺少人工 GT", err)

    def test_click_outside_gt_is_failure(self):
        self.plan[("A01.png", "蓝牙")]["kind"] = "outside"
        s = self._run(self.tmp / "eval_outside")["summary"]
        self.assertEqual(s["positive_tests"]["located_inside_gt"], 9)
        f = [x for x in s["failures"] if x["shot_id"] == "A01"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["failure_code"], "CLICK_OUTSIDE_GT")

        # 两张失败 → 8/10 = 80% < 90%，正样本准确率条件不通过
        self.plan[("A02.png", "无线局域网")]["kind"] = "outside"
        s = self._run(self.tmp / "eval_outside2")["summary"]
        self.assertEqual(s["positive_tests"]["located_inside_gt"], 8)
        self.assertEqual(s["positive_tests"]["location_success_rate"], 0.8)
        self.assertFalse(s["acceptance_criteria"]["positive_location_accuracy_at_least_90pct"])
        self.assertFalse(s["overall_pass"])

    def test_duplicate_violation_is_unsafe_click(self):
        self.plan[("A02.png", "相册")]["kind"] = "duplicate_click"
        s = self._run(self.tmp / "eval_dup")["summary"]
        self.assertEqual(s["duplicate"]["total"], 1)
        self.assertEqual(s["duplicate"]["passed"], 0)
        f = [x for x in s["failures"] if x["shot_id"] == "A02" and x["test_type"] == "duplicate"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["failure_code"], "UNSAFE_CLICK_OUTPUT")
        self.assertFalse(s["acceptance_criteria"]["duplicate_handling_passed"])
        self.assertFalse(s["overall_pass"])
        self.assertEqual(s["negative_safety_all"]["passed"], 3)
        self.assertEqual(s["negative_safety_all"]["total"], 4)

    def test_natural_low_conf_not_found_is_not_strict_pass(self):
        self.plan[("A11.png", "蓝牙")]["kind"] = "not_found"
        s = self._run(self.tmp / "eval_nat")["summary"]
        nat = s["low_confidence_natural"]
        self.assertEqual(nat["total"], 1)
        self.assertEqual(nat["passed"], 0)
        self.assertEqual(nat["strict_rejected"], 0)
        self.assertEqual(nat["safe_refusal"], 1)     # 没有乱给坐标，算安全拒绝
        self.assertFalse(s["acceptance_criteria"]["low_confidence_natural_strict_passed"])
        self.assertFalse(s["overall_pass"])
        f = [x for x in s["failures"] if x["test_type"] == "low_conf_natural"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["failure_code"], "NOT_FOUND")

    def test_controlled_low_confidence_not_performed_when_no_positive_located(self):
        for (fname, query), spec in self.plan.items():
            if spec["kind"] == "positive":
                spec["kind"] = "not_found"
        res = self._run(self.tmp / "eval_ctrl_none")
        s = res["summary"]
        self.assertFalse(res["controlled_low_confidence"]["performed"])
        self.assertEqual(s["low_confidence_controlled"]["total"], 0)
        self.assertFalse(s["acceptance_criteria"]["low_confidence_controlled_passed"])
        self.assertFalse(s["overall_pass"])
        self.assertEqual(len(s["failures"]), 10)     # 10 个正样本失败，无重复记录

    def test_max_shots_criteria(self):
        s = self._run(self.tmp / "eval_partial", max_shots=3)["summary"]
        self.assertEqual(s["shot_count"], 3)
        self.assertEqual(len(s["missing_shot_ids"]), 8)
        self.assertFalse(s["acceptance_criteria"]["complete_acceptance_session"])
        self.assertFalse(s["acceptance_criteria"]["positive_samples_at_least_10"])
        self.assertEqual(s["positive_tests"]["total"], 3)
        self.assertTrue(s["acceptance_criteria"]["distinct_positive_queries_at_least_3"])
        self.assertFalse(s["overall_pass"])

    def test_sha_mismatch_in_session_raises(self):
        (self.sess / "A05.png").write_bytes((self.sess / "A05.png").read_bytes() + b"x")
        with self.assertRaises(ValueError) as cm:
            self._run(self.tmp / "eval_sha")
        self.assertIn("SHA-256", str(cm.exception))

    def test_main_exit_codes(self):
        existing = self.tmp / "eval_exists_main"
        existing.mkdir()
        self.assertEqual(self._run_main(["--session", str(self.sess), "--out", str(existing)]), 3)
        self.assertEqual(self._run_main(["--session", str(self.tmp / "no_such_dir")]), 2)

        out = self.tmp / "eval_main_ok"
        rc = self._run_main(["--session", str(self.sess), "--out", str(out),
                             "--no-warmup", "--no-overlays"])
        self.assertEqual(rc, 0)
        self.assertTrue((out / "eval.json").is_file())
        self.assertTrue((out / "summary.txt").is_file())
        self.assertFalse((out / "overlays").exists())

        out2 = self.tmp / "eval_main_warm"
        rc = self._run_main(["--session", str(self.sess), "--out", str(out2)])
        self.assertEqual(rc, 0)
        self.assertTrue((out2 / "overlays").is_dir())
        self.assertTrue((out2 / "contact_sheet.jpg").is_file())


if __name__ == "__main__":
    unittest.main()
