# -*- coding: utf-8 -*-
"""S03 验收工具测试：人工可点击区域标注工具（本地，不联网）。

覆盖 host/ui/s03_region_label.py 的 LabelStore（会话读取、GT 保存与三坐标回环、
非法输入拒绝）以及 HTTP 路由（只监听 127.0.0.1 的本地服务）。

说明：host/tools/s03_eval.py 的评测逻辑测试在 host/tests/test_s03_eval_tool.py。

运行（在仓库根目录下）：
  .venv\\Scripts\\python.exe -m unittest host.tests.test_s03_tools -v
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np

from host.ocr.acceptance import (
    SCHEMA_GT, SCHEMA_SESSION, gt_path_for_image, load_json,
    point_in_gt, sha256_file,
)
from host.ocr.target_search import normalize_text
from host.ui.s03_region_label import LabelStore, latest_session_dir, make_server

ROOT = Path(__file__).resolve().parents[2]
from host.tests.synthetic_cache import ensure_synthetic  # noqa: E402
# 合成图（非验收样本，仅用于本机工具单元测试；S02 已确认该图能被屏幕检测器检出）
SYNTH = ensure_synthetic() / "syn_02_settings_light.png"


def _write_session(dir_path: Path, shots: list, schema: str = SCHEMA_SESSION) -> Path:
    dir_path.mkdir(parents=True, exist_ok=True)
    session = {"schema": schema, "created_at": "2026-12-29 16:00:00",
               "updated_at": "2026-12-29 16:00:00", "shots": shots, "attempts": []}
    (dir_path / "_capture_session.json").write_text(
        json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
    return dir_path


def _label_session(tmp: Path) -> Path:
    """最小标注会话：A01 = 1 个 positive + 1 个 missing；A11 = 仅 low_conf_natural。"""
    session = tmp / "acceptance_label"
    session.mkdir(parents=True, exist_ok=True)
    a01 = session / "A01_test.png"
    a11 = session / "A11_test.png"
    shutil.copyfile(SYNTH, a01)
    shutil.copyfile(SYNTH, a11)
    shots = [
        {"shot_id": "A01", "slug": "light_center", "title": "浅色页面 · 居中", "page": "light",
         "file": "A01_test.png", "sha256": sha256_file(a01),
         "tests": [{"type": "positive", "query": "蓝牙"},
                   {"type": "missing", "query": "计算器"}]},
        {"shot_id": "A11", "slug": "low_conf_blur", "title": "低置信度尝试", "page": "light",
         "file": "A11_test.png", "sha256": sha256_file(a11),
         "tests": [{"type": "low_conf_natural", "query": "蓝牙"}]},
    ]
    return _write_session(session, shots)


def _http(url, method="GET", body=None, headers=None, timeout=15):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def _json_post(url, obj):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    code, raw, _ = _http(url, "POST", data, {"Content-Type": "application/json"})
    return code, json.loads(raw.decode("utf-8"))


# ---------------------------------------------------------------------------
# 一、人工区域标注工具
# ---------------------------------------------------------------------------

class RegionLabelStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SYNTH.is_file():
            raise unittest.SkipTest("缺少合成测试图 syn_02_settings_light.png")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="phonebot_s03_label_"))
        self.session = _label_session(self.tmp)
        self.store = LabelStore(self.session)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _rect(self, prepared, fx0=0.10, fy0=0.30, fx1=0.80, fy1=0.40):
        h, w = prepared["readable"].shape[:2]
        return [round(fx0 * w, 1), round(fy0 * h, 1), round(fx1 * w, 1), round(fy1 * h, 1)]

    def test_items_and_prepare(self):
        items = self.store.items()
        self.assertEqual([it["shot_id"] for it in items], ["A01", "A11"])
        a01, a11 = items
        self.assertEqual(a01["query"], "蓝牙")
        self.assertTrue(a01["needs_gt"])
        self.assertFalse(a01["has_gt"])
        self.assertEqual(a01["gt_file"], "A01_test.s03gt.json")
        self.assertEqual(a01["gt_error"], "")
        self.assertEqual(a01["positive_count"], 1)
        self.assertEqual(a01["test_types"], ["positive", "missing"])
        self.assertEqual(a11["query"], "")
        self.assertFalse(a11["needs_gt"])
        self.assertFalse(a11["has_gt"])
        self.assertEqual(a11["test_types"], ["low_conf_natural"])

        prepared = self.store.prepare("A01")
        h, w = prepared["readable"].shape[:2]
        self.assertEqual((prepared["mapping"].width, prepared["mapping"].height), (w, h))
        self.assertEqual(prepared["image"].shape[:2], (1200, 1600))
        self.assertTrue(prepared["detection"].ok)
        # 可读矫正图 = 未翻转矫正图的水平镜像
        self.assertTrue(np.array_equal(prepared["readable"], cv2.flip(prepared["detection"].rectified, 1)))
        # 第二次 prepare 命中缓存（同一个对象）
        self.assertIs(self.store.prepare("A01"), prepared)

        jpg = self.store.preview_jpeg("A01")
        self.assertTrue(jpg[:2] == b"\xff\xd8")
        self.assertGreater(len(jpg), 500)
        raw, ctype = self.store.raw_bytes("A01")
        self.assertEqual(raw, (self.session / "A01_test.png").read_bytes())
        self.assertEqual(ctype, "image/png")

        with self.assertRaises(KeyError):
            self.store.find_shot("A99")

    def test_new_session_has_no_gt_and_no_prefill(self):
        """算法预测框不得被预填为人工真值：新会话每张待标注照片都没有 GT 文件。"""
        for it in self.store.items():
            if it["needs_gt"]:
                self.assertFalse(it["has_gt"])
                self.assertIsNone(it["gt_rect"])
                self.assertFalse(gt_path_for_image(self.session / it["file"]).exists())

    def test_save_gt_roundtrip_and_original_untouched(self):
        prepared = self.store.prepare("A01")
        rect = self._rect(prepared)
        img_path = self.session / "A01_test.png"
        before = img_path.read_bytes()
        before_sha = sha256_file(img_path)

        with self.assertRaises(ValueError):
            self.store.save_gt("A01", rect, confirmed=False)   # 未勾选人工确认
        with self.assertRaises(KeyError):
            self.store.save_gt("NOPE", rect, confirmed=True)   # 不存在的拍摄位

        rec = self.store.save_gt("A01", rect, confirmed=True, notes="单元测试")
        gp = gt_path_for_image(img_path)
        self.assertTrue(gp.is_file())
        self.assertEqual(rec["schema"], SCHEMA_GT)
        self.assertTrue(rec["human_confirmed"])
        self.assertEqual(rec["file"], "A01_test.png")
        self.assertEqual(rec["query"], "蓝牙")
        self.assertEqual(rec["query_normalized"], normalize_text("蓝牙"))
        self.assertEqual(rec["source_sha256"], before_sha)
        self.assertEqual(rec["rect_px"], [round(float(v), 2) for v in rect])
        self.assertEqual(rec["readable_size"], [prepared["mapping"].width, prepared["mapping"].height])
        self.assertEqual(len(rec["rect_screen_norm"]), 4)
        self.assertEqual(len(rec["rect_camera_px"]), 4)

        # 三套坐标必须与 mapping 一致（中心点三套都在 GT 内）
        x0, y0, x1, y1 = rect
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        point = prepared["mapping"].make_point(cx, cy)
        hit = point_in_gt(point, rec)
        self.assertTrue(hit["inside_all"], hit)
        cam0 = prepared["mapping"].rect_to_camera(x0, y0)
        self.assertAlmostEqual(rec["rect_camera_px"][0][0], cam0[0], places=1)
        self.assertAlmostEqual(rec["rect_camera_px"][0][1], cam0[1], places=1)
        norm0 = prepared["mapping"].rect_to_norm(x0, y0)
        self.assertAlmostEqual(rec["rect_screen_norm"][0][0], norm0[0], places=4)
        self.assertAlmostEqual(rec["rect_screen_norm"][0][1], norm0[1], places=4)

        # 原图只读：内容与 SHA-256 不变；磁盘 JSON 与返回记录一致
        self.assertEqual(img_path.read_bytes(), before)
        self.assertEqual(sha256_file(img_path), before_sha)
        disk = load_json(gp)
        self.assertEqual(disk["rect_px"], rec["rect_px"])
        self.assertEqual(disk["source_sha256"], before_sha)

        # 刷新后列表显示“已标注”
        it = self.store.items()[0]
        self.assertTrue(it["has_gt"])
        self.assertEqual(it["gt_rect"], rec["rect_px"])
        self.assertEqual(it["gt_error"], "")

    def test_invalid_rects_rejected(self):
        prepared = self.store.prepare("A01")
        h, w = prepared["readable"].shape[:2]
        bad_rects = [
            None, [1, 2, 3], "not-a-rect",
            [-5, 10, 200, 200],                    # 超出左边界
            [10, 10, w + 50, 200],                 # 超出右边界
            [10, 10, 10 + 5, h - 1],               # 太窄
            [10, 10, w - 1, 10 + 3],               # 太矮
            [10, 10, w - 1, h + 5],                # 超出下边界
        ]
        for rect in bad_rects:
            with self.subTest(rect=rect):
                with self.assertRaises((ValueError, TypeError)):
                    self.store.save_gt("A01", rect, confirmed=True)
        self.assertFalse(gt_path_for_image(self.session / "A01_test.png").exists())

    def test_non_positive_shot_cannot_save_gt(self):
        with self.assertRaises(ValueError):
            self.store.save_gt("A11", [50, 50, 400, 200], confirmed=True)
        self.assertFalse(gt_path_for_image(self.session / "A11_test.png").exists())

    def test_multiple_positives_rejected(self):
        a02 = self.tmp / "A02_test.png"
        shutil.copyfile(SYNTH, a02)
        shots = [{"shot_id": "A02", "slug": "x", "title": "多目标", "page": "light",
                  "file": "A02_test.png", "sha256": sha256_file(a02),
                  "tests": [{"type": "positive", "query": "蓝牙"},
                            {"type": "positive", "query": "电池"}]}]
        d = _write_session(self.tmp / "acceptance_label_multi", shots)
        store = LabelStore(d)
        it = store.items()[0]
        self.assertFalse(it["needs_gt"])
        self.assertEqual(it["positive_count"], 2)
        self.assertIn("最多一个 positive", it["gt_error"])
        with self.assertRaises(ValueError):
            store.save_gt("A02", [60, 100, 500, 300], confirmed=True)

    def test_bad_session_file_and_schema(self):
        empty = self.tmp / "acceptance_empty"
        empty.mkdir()
        with self.assertRaises(FileNotFoundError):
            LabelStore(empty).load_session()
        bad = _write_session(self.tmp / "acceptance_bad", [], schema="wrong/1")
        with self.assertRaises(ValueError):
            LabelStore(bad).load_session()
        missing_shots = self.tmp / "acceptance_noshots"
        missing_shots.mkdir()
        (missing_shots / "_capture_session.json").write_text(
            json.dumps({"schema": SCHEMA_SESSION}), encoding="utf-8")
        with self.assertRaises(ValueError):
            LabelStore(missing_shots).load_session()

    def test_filename_traversal_and_extension_rejected(self):
        d = self.tmp / "acceptance_traversal"
        d.mkdir()
        shots = [{"shot_id": "A01", "file": "../evil.png", "tests": [{"type": "positive", "query": "蓝牙"}]}]
        _write_session(d, shots)
        store = LabelStore(d)
        it = store.items()[0]
        self.assertEqual(it["query"], "蓝牙")
        self.assertIn("无效", it["gt_error"])
        with self.assertRaises(ValueError):
            store.prepare("A01")
        with self.assertRaises(ValueError):
            store.raw_bytes("A01")

        # 扩展名不在白名单
        d2 = self.tmp / "acceptance_ext"
        d2.mkdir()
        (d2 / "A01.txt").write_text("x", encoding="utf-8")
        _write_session(d2, [{"shot_id": "A01", "file": "A01.txt",
                             "tests": [{"type": "positive", "query": "蓝牙"}]}])
        with self.assertRaises(FileNotFoundError):
            LabelStore(d2).prepare("A01")

    def test_sha_mismatch_rejected(self):
        d = self.tmp / "acceptance_sha"
        d.mkdir()
        shutil.copyfile(SYNTH, d / "A01.png")
        _write_session(d, [{"shot_id": "A01", "file": "A01.png", "sha256": "0" * 64,
                            "tests": [{"type": "positive", "query": "蓝牙"}]}])
        store = LabelStore(d)
        with self.assertRaises(ValueError) as cm:
            store.prepare("A01")
        self.assertIn("SHA-256", str(cm.exception))

    def test_existing_gt_must_be_confirmed_and_match(self):
        prepared = self.store.prepare("A01")
        rect = self._rect(prepared)
        rec = self.store.save_gt("A01", rect, confirmed=True)
        gp = gt_path_for_image(self.session / "A01_test.png")

        for mutate, expect_has in (
            ({"human_confirmed": False}, False),
            ({"query": "电池"}, False),
            ({"schema": "other/1"}, False),
            ({"file": "other.png"}, True),        # 文件名不一致不影响 items 的 has_gt 判断，但评测会拒绝
        ):
            bad = dict(rec)
            bad.update(mutate)
            gp.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
            it = self.store.items()[0]
            self.assertEqual(it["has_gt"], expect_has, mutate)
            if not expect_has:
                self.assertIn("不一致", it["gt_error"])

    def test_latest_session_dir(self):
        parent = self.tmp / "parent"
        parent.mkdir()
        s1 = parent / "acceptance_20260101_000000"
        s1.mkdir()
        (s1 / "_capture_session.json").write_text("{}", encoding="utf-8")
        self.assertEqual(latest_session_dir(parent), s1)
        (parent / "other_dir").mkdir()
        (parent / "acceptance_no_session").mkdir()
        self.assertEqual(latest_session_dir(parent), s1)
        self.assertIsNone(latest_session_dir(self.tmp / "does_not_exist"))


class RegionLabelHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="phonebot_s03_label_http_"))
        self.session = _label_session(self.tmp)
        self.srv = make_server(self.session, "127.0.0.1", 0, quiet=True)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever,
                                       kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=2)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_routes(self):
        code, raw, headers = _http(self.base + "/")
        self.assertEqual(code, 200)
        html = raw.decode("utf-8")
        self.assertIn("PhoneBot S03 可点击区域人工标注", html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))  # 无外链
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

        code, raw, _ = _http(self.base + "/api/items")
        self.assertEqual(code, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["session"], self.session.name)
        self.assertEqual([it["shot_id"] for it in payload["items"]], ["A01", "A11"])
        self.assertTrue(payload["items"][0]["needs_gt"])
        self.assertFalse(payload["items"][0]["has_gt"])

        code, raw, headers = _http(self.base + "/preview?shot=A01")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Content-Type"), "image/jpeg")
        self.assertEqual(raw[:2], b"\xff\xd8")

        code, raw, headers = _http(self.base + "/raw?shot=A01")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertEqual(raw, (self.session / "A01_test.png").read_bytes())

        code, raw, _ = _http(self.base + "/favicon.ico")
        self.assertEqual(code, 204)

        code, raw, _ = _http(self.base + "/api/nope")
        self.assertEqual(code, 404)
        self.assertFalse(json.loads(raw.decode("utf-8"))["ok"])

        code, raw, _ = _http(self.base + "/preview")
        self.assertEqual(code, 400)                 # 缺 shot 参数
        code, raw, _ = _http(self.base + "/preview?shot=A99")
        self.assertEqual(code, 404)                 # 拍摄位不存在

    def test_save_api(self):
        code, raw, _ = _http(self.base + "/api/items")
        items = json.loads(raw.decode("utf-8"))["items"]
        a01 = items[0]
        # 用预览图的实际尺寸确定合法矩形
        code, jpg, _ = _http(self.base + "/preview?shot=A01")
        arr = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        h, w = arr.shape[:2]
        rect = [round(0.1 * w, 1), round(0.3 * h, 1), round(0.8 * w, 1), round(0.4 * h, 1)]

        # 未确认 → 400
        code, body = _json_post(self.base + "/api/save", {"shot_id": "A01", "rect": rect, "confirmed": False})
        self.assertEqual(code, 400)
        self.assertFalse(body["ok"])
        self.assertFalse(gt_path_for_image(self.session / "A01_test.png").exists())

        # 非法矩形 → 400
        code, body = _json_post(self.base + "/api/save", {"shot_id": "A01", "rect": [0, 0, 3, 3], "confirmed": True})
        self.assertEqual(code, 400)
        self.assertFalse(body["ok"])

        # 缺 shot_id → 400；不存在 → 404
        code, body = _json_post(self.base + "/api/save", {"rect": rect, "confirmed": True})
        self.assertEqual(code, 400)
        code, body = _json_post(self.base + "/api/save", {"shot_id": "A99", "rect": rect, "confirmed": True})
        self.assertEqual(code, 404)

        # 正常保存 → 200
        code, body = _json_post(self.base + "/api/save", {"shot_id": "A01", "rect": rect, "confirmed": True})
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["gt_file"], "A01_test.s03gt.json")
        self.assertEqual(body["record"]["rect_px"], [round(float(v), 2) for v in rect])
        self.assertTrue((self.session / "A01_test.s03gt.json").is_file())

        # 刷新 items → 已标注
        code, raw, _ = _http(self.base + "/api/items")
        items = json.loads(raw.decode("utf-8"))["items"]
        self.assertTrue(items[0]["has_gt"])

        # 空请求体 / 非 JSON → 400；未知 POST 路径 → 404
        code, raw, _ = _http(self.base + "/api/save", "POST", b"", {"Content-Type": "application/json"})
        self.assertEqual(code, 400)
        code, raw, _ = _http(self.base + "/api/save", "POST", b"{not json",
                             {"Content-Type": "application/json"})
        self.assertEqual(code, 400)
        code, raw, _ = _http(self.base + "/api/other", "POST", b"{}", {"Content-Type": "application/json"})
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
