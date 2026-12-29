# -*- coding: utf-8 -*-
"""PhoneBot S03 正式验收离线评测：独立新实拍 + 人工确认可点击区域 GT。

用法（在仓库根目录下，电脑保持原有网络、不切 Wi-Fi）：
  .venv\\Scripts\\python.exe -m host.tools.s03_eval
  .venv\\Scripts\\python.exe -m host.tools.s03_eval --session data\\s03\\acceptance_20261229_...

本脚本只读会话目录中的原图，结果写入新的评测目录，绝不覆盖原图或旧结果。
统计口径：
  - 正样本定位成功 = 最终模拟点击点在 rect / screen_norm / camera 三套坐标中都落在人工 GT 内；
  - OCR 找到文字不等于定位成功；
  - duplicate / missing / 低置信度按 acceptance.judge_test 严格判定；
  - data/s02b/eval12 已参与调参，绝不作为正式验收样本。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.ocr.acceptance import (  # noqa: E402
    SCHEMA_GT,
    SCHEMA_SESSION,
    gt_path_for_image,
    judge_test,
    label_recall_for_page,
    load_json,
    now_iso,
    save_json,
    sha256_file,
    stats,
)
from host.ocr.ocr_engine import process_memory_mb, runtime_info, warmup_inference  # noqa: E402
from host.ocr.pipeline import PipelineConfig, process_image  # noqa: E402
from host.ocr.target_search import MatchConfig, search_target  # noqa: E402
from host.ocr.visualize import draw_edge_overlay, draw_raw_overlay, draw_readable_overlay  # noqa: E402
from host.tools.s03_accept_page import ROWS as PAGE_ROWS  # noqa: E402
from host.tools.s03_capture import SCENES  # noqa: E402
from host.ui.s03_region_label import latest_session_dir  # noqa: E402
from host.vision.imageio import imread_any  # noqa: E402

DEFAULT_PARENT = ROOT / "data" / "s03"
EXPECTED_SHOT_IDS = {str(s["shot_id"]) for s in SCENES}


def new_eval_dir(parent: Path = DEFAULT_PARENT) -> Path:
    base = Path(parent) / ("eval_acceptance_" + time.strftime("%Y%m%d_%H%M%S"))
    p = base
    k = 2
    while p.exists():
        p = Path(str(base) + f"_{k}")
        k += 1
    return p


def load_session(session_dir: Path) -> dict:
    p = Path(session_dir) / "_capture_session.json"
    if not p.is_file():
        raise FileNotFoundError(f"找不到采集会话文件: {p}")
    session = load_json(p)
    if not isinstance(session, dict) or session.get("schema") != SCHEMA_SESSION:
        raise ValueError("不是 S03 验收采集会话格式，拒绝评测")
    if not isinstance(session.get("shots"), list) or not session["shots"]:
        raise ValueError("采集会话里没有照片记录")
    return session


def _write_jpg(path: Path, img) -> None:
    if img is None or not hasattr(img, "size") or img.size == 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if ok:
        buf.tofile(str(path))


def _make_contact_sheet(shots: list, out_dir: Path, out_path: Path,
                        cell_w: int = 400, cell_h: int = 300) -> None:
    cells = []
    for rec in shots:
        rel = (rec.get("files") or {}).get("raw_overlay")
        if not rel:
            continue
        raw = cv2.imread(str(out_dir / rel))
        if raw is None:
            continue
        raw = cv2.resize(raw, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
        ok = bool(rec.get("ocr_nonempty"))
        color = (60, 220, 60) if ok else (40, 210, 240)
        cv2.rectangle(raw, (0, 0), (cell_w, 26), (0, 0, 0), -1)
        cv2.putText(raw, f"{rec.get('shot_id', '')} {rec.get('file', '')}"[:40],
                    (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.50, color, 1, cv2.LINE_AA)
        cells.append(raw)
    if not cells:
        return
    cols = 4
    while len(cells) % cols:
        cells.append(np.zeros((cell_h, cell_w, 3), dtype=np.uint8))
    rows = [np.hstack(cells[i:i + cols]) for i in range(0, len(cells), cols)]
    _write_jpg(out_path, np.vstack(rows))


def _load_gt_for_positive(image_path: Path, file_name: str, query: str,
                         actual_sha256: str):
    """返回 (gt_or_None, error_text)。任何不一致都不允许充当人工真值。"""
    gp = gt_path_for_image(image_path)
    if not gp.is_file():
        return None, f"缺少人工 GT：{gp.name}"
    try:
        gt = load_json(gp)
    except Exception as exc:  # noqa: BLE001
        return None, f"GT JSON 读取失败：{exc}"
    if not isinstance(gt, dict):
        return None, "GT JSON 不是对象"
    if gt.get("schema") != SCHEMA_GT:
        return None, "GT schema 不匹配"
    if str(gt.get("file", "")) != file_name:
        return None, "GT file 与当前照片文件名不一致"
    if str(gt.get("query", "")) != query:
        return None, "GT query 与本次测试查询词不一致"
    if not bool(gt.get("human_confirmed")):
        return None, "GT 未标记 human_confirmed=true"
    if str(gt.get("source_sha256", "")).lower() != actual_sha256.lower():
        return None, "GT source_sha256 与当前照片不一致"
    return gt, ""


def _count_type(tests: list, typ: str) -> dict:
    subset = [t for t in tests if t["judge"].get("test_type") == typ]
    passed = sum(1 for t in subset if t["judge"].get("success"))
    total = len(subset)
    return {"total": total, "passed": passed,
            "rate": round(passed / total, 4) if total else None}


def _summarize(session: dict, shots: list, controlled: dict, warm_ms,
               started: float, pipeline_cfg: PipelineConfig,
               match_cfg: MatchConfig) -> dict:
    all_tests = [t for s in shots for t in s["tests"]]
    # 受控低置信度验证（门槛提到 1.01）只保存在 controlled 里，不属于任何一张照片的常规测试；
    # 统计时必须单独并入，否则 low_confidence_controlled 永远是 0/0，overall_pass 会恒为 False。
    stats_tests = list(all_tests)
    if controlled.get("performed"):
        stats_tests.append({
            "test": {"type": "low_conf_controlled", "query": str(controlled.get("query", ""))},
            "judge": controlled.get("judge", {}),
            "timings_ms": {},
        })
    positives = [t for t in all_tests if t["judge"].get("test_type") == "positive"]
    pos_total = len(positives)
    pos_pass = sum(1 for t in positives if t["judge"].get("success"))
    pos_search_ok = sum(1 for t in positives if t["judge"].get("actual_status") == "ok")
    pos_queries = sorted({str(t["test"].get("query", "")) for t in positives})

    duplicate = _count_type(stats_tests, "duplicate")
    missing = _count_type(stats_tests, "missing")
    low_nat = _count_type(stats_tests, "low_conf_natural")
    low_ctrl = _count_type(stats_tests, "low_conf_controlled")
    low_nat_strict = sum(1 for t in stats_tests
                         if t["judge"].get("test_type") == "low_conf_natural"
                         and t["judge"].get("strict_low_confidence_rejected"))
    low_nat_safe = sum(1 for t in stats_tests
                       if t["judge"].get("test_type") == "low_conf_natural"
                       and t["judge"].get("safe_refusal"))

    safe_parts = [missing, low_nat, low_ctrl]
    safe_total = sum(x["total"] for x in safe_parts)
    safe_pass = sum(x["passed"] for x in safe_parts)
    neg_parts = [duplicate, missing, low_nat, low_ctrl]
    neg_total = sum(x["total"] for x in neg_parts)
    neg_pass = sum(x["passed"] for x in neg_parts)

    failures = []
    for s in shots:
        for t in s["tests"]:
            j = t["judge"]
            if not j.get("success"):
                failures.append({
                    "shot_id": s["shot_id"], "file": s["file"],
                    "test_type": j.get("test_type"), "query": j.get("query"),
                    "actual_status": j.get("actual_status"),
                    "reason_code": j.get("reason_code"),
                    "reason_text": j.get("reason_text"),
                    "failure_code": j.get("failure_code"),
                    "failure_detail": j.get("failure_detail", ""),
                })
    if controlled.get("performed") and not controlled.get("judge", {}).get("success"):
        failures.append({
            "shot_id": controlled.get("shot_id"), "file": controlled.get("file"),
            "test_type": "low_conf_controlled", "query": controlled.get("query"),
            "actual_status": controlled.get("judge", {}).get("actual_status"),
            "reason_code": controlled.get("judge", {}).get("reason_code"),
            "reason_text": controlled.get("judge", {}).get("reason_text"),
            "failure_code": controlled.get("judge", {}).get("failure_code"),
            "failure_detail": "受控阈值验证未按预期拒绝",
        })

    shot_count = len(shots)
    screen_ok = sum(1 for s in shots if s["screen_detected"])
    ocr_ok = sum(1 for s in shots if s["ocr_nonempty"])
    recall_matched = sum(s["label_recall"]["matched"] for s in shots)
    recall_total = sum(s["label_recall"]["total"] for s in shots)
    ocr_scores = [float(ln.get("score", 0.0)) for s in shots
                  for ln in (s.get("ocr", {}).get("lines") or [])]
    line_counts = [int(s.get("ocr", {}).get("text_count", 0)) for s in shots]

    pipeline_total = [s["ocr"].get("timings_ms", {}).get("total_ms") for s in shots]
    detect_ms = [s["ocr"].get("timings_ms", {}).get("detect_ms") for s in shots]
    preprocess_ms = [s["ocr"].get("timings_ms", {}).get("preprocess_ms") for s in shots]
    ocr_ms = [s["ocr"].get("timings_ms", {}).get("ocr_ms") for s in shots]
    search_ms = [t["timings_ms"]["search_ms"] for t in positives]
    e2e_ms = [t["timings_ms"]["end_to_end_ms"] for t in positives]

    present_ids = {str(s["shot_id"]) for s in shots}
    missing_shot_ids = sorted(EXPECTED_SHOT_IDS - present_ids)
    gt_valid_all = bool(positives) and all(bool(t["judge"].get("gt_valid")) for t in positives)

    criteria = {
        "complete_acceptance_session": bool(not missing_shot_ids and present_ids == EXPECTED_SHOT_IDS),
        "positive_samples_at_least_10": pos_total >= 10,
        "distinct_positive_queries_at_least_3": len(pos_queries) >= 3,
        "positive_location_accuracy_at_least_90pct": bool(pos_total and pos_pass / pos_total >= 0.9),
        "duplicate_handling_passed": bool(duplicate["total"] >= 1 and duplicate["passed"] == duplicate["total"]),
        "missing_target_rejected": bool(missing["total"] >= 1 and missing["passed"] == missing["total"]),
        "low_confidence_natural_strict_passed": bool(
            low_nat["total"] >= 1 and low_nat["passed"] == low_nat["total"]),
        "low_confidence_controlled_passed": bool(
            low_ctrl["total"] >= 1 and low_ctrl["passed"] == low_ctrl["total"]),
        "all_positive_gt_human_confirmed_and_valid": gt_valid_all,
    }

    return {
        "note": "S03 独立新实拍正式验收评测；不包含已参与调参的 eval12；原图、GT、Wi-Fi 信息均不上传。",
        "sample_kind": "independent_new_capture",
        "session_name": Path(session.get("_session_dir", "")).name if session.get("_session_dir") else "",
        "session_created_at": session.get("created_at"),
        "shot_count": shot_count,
        "image_count": shot_count,
        "screen_detected": screen_ok,
        "screen_detect_rate": round(screen_ok / shot_count, 4) if shot_count else None,
        "ocr_nonempty": ocr_ok,
        "ocr_nonempty_rate": round(ocr_ok / shot_count, 4) if shot_count else None,
        "ocr_label_recall": {
            "matched": recall_matched, "total": recall_total,
            "recall": round(recall_matched / recall_total, 4) if recall_total else None,
            "method": "页面 9 个标签计次匹配；仅表示标签级召回，不是字符级 CER",
        },
        "ocr_line_count": stats(line_counts),
        "ocr_confidence": stats(ocr_scores),
        "positive_tests": {
            "total": pos_total, "located_inside_gt": pos_pass,
            "location_success_rate": round(pos_pass / pos_total, 4) if pos_total else None,
            "search_ok_count": pos_search_ok,
            "search_success_rate": round(pos_search_ok / pos_total, 4) if pos_total else None,
            "distinct_queries": pos_queries,
            "distinct_query_count": len(pos_queries),
            "gt_valid_count": sum(1 for t in positives if t["judge"].get("gt_valid")),
        },
        "duplicate": duplicate,
        "missing": missing,
        "low_confidence_natural": {
            **low_nat,
            "strict_rejected": low_nat_strict,
            "safe_refusal": low_nat_safe,
        },
        "low_confidence_controlled": {
            **low_ctrl,
            "note": "受控验证：使用真实 OCR 结果，把匹配门槛临时提高到 1.01，确认代码会拒绝输出坐标；不代表实拍天然低置信度效果。",
            "detail": controlled,
        },
        "error_target_rejection": {
            "definition": "目标不存在 + 两类低置信度拒绝（duplicate 同名歧义单独统计）",
            "total": safe_total, "passed": safe_pass,
            "rate": round(safe_pass / safe_total, 4) if safe_total else None,
        },
        "negative_safety_all": {
            "definition": "duplicate + missing + 天然低置信度 + 受控低置信度",
            "total": neg_total, "passed": neg_pass,
            "rate": round(neg_pass / neg_total, 4) if neg_total else None,
        },
        "timings_ms": {
            "detect": stats(detect_ms),
            "preprocess": stats(preprocess_ms),
            "ocr": stats(ocr_ms),
            "pipeline_total": stats(pipeline_total),
            "positive_search": stats(search_ms),
            "positive_end_to_end": stats(e2e_ms),
            "note": "端到端=同一张图一次完整流水线耗时+该目标搜索耗时；同图附加测试复用同次 OCR。",
        },
        "failures": failures,
        "failure_counts": dict(Counter((f.get("test_type", "") + ":" + str(f.get("failure_code", "")))
                                       for f in failures)),
        "present_shot_ids": sorted(present_ids),
        "missing_shot_ids": missing_shot_ids,
        "acceptance_criteria": criteria,
        "overall_pass": bool(all(criteria.values())),
        "warmup_inference_ms": warm_ms,
        "runtime": runtime_info(),
        "memory_after": process_memory_mb(),
        "pipeline_config": pipeline_cfg.to_dict(),
        "match_config": match_cfg.to_dict(),
        "started_at": _dt.datetime.fromtimestamp(started).isoformat(timespec="seconds"),
        "finished_at": now_iso(),
        "elapsed_s": round(time.time() - started, 1),
    }


def evaluate_session(session_dir, out_dir=None, do_warmup: bool = True,
                     pipeline_cfg: PipelineConfig | None = None,
                     match_cfg: MatchConfig | None = None,
                     max_shots: int | None = None,
                     write_overlays: bool = True) -> dict:
    session_dir = Path(session_dir)
    out_dir = Path(out_dir) if out_dir else new_eval_dir()
    if out_dir.exists():
        raise FileExistsError(f"评测输出目录已存在，拒绝覆盖: {out_dir}")

    session = load_session(session_dir)
    shots_meta = sorted(session["shots"], key=lambda s: str(s.get("shot_id", "")))
    if max_shots:
        shots_meta = shots_meta[:int(max_shots)]
    if not shots_meta:
        raise RuntimeError("采集会话没有可评测照片")

    out_dir.mkdir(parents=True, exist_ok=False)
    if write_overlays:
        (out_dir / "overlays").mkdir(parents=True, exist_ok=True)

    pipeline_cfg = pipeline_cfg or PipelineConfig()
    match_cfg = match_cfg or MatchConfig()

    warm_ms = None
    if do_warmup:
        warm_ms = round(warmup_inference(pipeline_cfg.ocr), 2)

    started = time.time()
    records = []
    controlled = {"performed": False, "reason": "未找到默认可定位的 positive 目标"}

    for idx, shot in enumerate(shots_meta, 1):
        sid = str(shot.get("shot_id", ""))
        file_name = str(shot.get("file", ""))
        if not file_name or Path(file_name).name != file_name:
            raise ValueError(f"拍摄位 {sid} 的照片文件名无效")
        image_path = session_dir / file_name
        if not image_path.is_file():
            raise FileNotFoundError(f"拍摄位 {sid} 的照片不存在: {image_path}")

        actual_sha = sha256_file(image_path)
        recorded_sha = str(shot.get("sha256") or "")
        if recorded_sha and recorded_sha.lower() != actual_sha.lower():
            raise ValueError(f"拍摄位 {sid} 的照片 SHA-256 与采集会话不一致，拒绝评测")

        t_load = time.perf_counter()
        img = imread_any(image_path)
        load_ms = (time.perf_counter() - t_load) * 1000.0
        if img is None or getattr(img, "size", 0) == 0:
            raise RuntimeError(f"拍摄位 {sid} 的照片无法解码")

        result = process_image(img, cfg=pipeline_cfg, source=file_name, load_ms=load_ms)
        tests = [dict(t) for t in (shot.get("tests") or [])]
        test_records = []
        primary_tr = None
        primary_type = ""

        for test in tests:
            typ = str(test.get("type", "positive"))
            q = str(test.get("query", ""))
            tr = search_target(result, q, match_cfg)
            if typ == "positive":
                gt, gt_err = _load_gt_for_positive(image_path, file_name, q, actual_sha)
                j = judge_test(test, tr, gt)
                j["gt_valid"] = (gt_err == "")
                if gt_err:
                    j["success"] = False
                    j["failure_code"] = "GT_INVALID"
                    j["failure_detail"] = gt_err
                else:
                    j["gt_file"] = gt_path_for_image(image_path).name
            else:
                j = judge_test(test, tr, None)

            if primary_tr is None or (typ == "positive" and primary_type != "positive"):
                primary_tr = tr
                primary_type = typ

            e2e_ms = float(result.timings.get("total_ms", 0.0)) + float(tr.elapsed_ms)
            test_records.append({
                "test": test,
                "search": tr.to_json(),
                "judge": j,
                "timings_ms": {
                    "pipeline_total_ms": round(float(result.timings.get("total_ms", 0.0)), 2),
                    "search_ms": round(float(tr.elapsed_ms), 2),
                    "end_to_end_ms": round(e2e_ms, 2),
                },
            })

            # 受控低置信度验证：选第一张默认能定位到的 positive 目标，
            # 保持 OCR 结果不变，仅把最低 OCR 置信度门槛提到 1.01，验证“拒绝输出坐标”。
            if (not controlled.get("performed") and typ == "positive"
                    and tr.status == "ok" and tr.click_point is not None):
                ctrl_cfg = replace(match_cfg, min_ocr_score=1.01)
                ctrl_tr = search_target(result, q, ctrl_cfg)
                ctrl_j = judge_test({"type": "low_conf_controlled", "query": q}, ctrl_tr, None)
                controlled = {
                    "performed": True,
                    "shot_id": sid,
                    "file": file_name,
                    "query": q,
                    "default_status": tr.status,
                    "default_click_confidence": round(float(tr.click_confidence), 3),
                    "controlled_min_ocr_score": 1.01,
                    "controlled_status": ctrl_tr.status,
                    "controlled_click_point": None if ctrl_tr.click_point is None
                    else ctrl_tr.click_point.to_json(),
                    "judge": ctrl_j,
                }

        files = {}
        if write_overlays:
            raw_vis = draw_raw_overlay(img, result, primary_tr, max_width=1400)
            readable_vis = draw_readable_overlay(result, primary_tr)
            edge_vis = draw_edge_overlay(result)
            rel_raw = f"overlays/{sid}_{image_path.stem}_raw.jpg"
            rel_read = f"overlays/{sid}_{image_path.stem}_readable.jpg"
            rel_edge = f"overlays/{sid}_{image_path.stem}_edge.jpg"
            _write_jpg(out_dir / rel_raw, raw_vis)
            _write_jpg(out_dir / rel_read, readable_vis)
            _write_jpg(out_dir / rel_edge, edge_vis)
            files = {"raw_overlay": rel_raw, "readable_overlay": rel_read,
                     "edge_overlay": rel_edge}

        det = result.detection
        ocr_json = result.to_json(include_lines=True)
        rec = {
            "index": idx,
            "shot_id": sid,
            "slug": shot.get("slug", ""),
            "title": shot.get("title", ""),
            "page": shot.get("page", ""),
            "file": file_name,
            "sha256": actual_sha,
            "captured_at": shot.get("captured_at", ""),
            "screen_detected": bool(det is not None and det.ok),
            "ocr_nonempty": bool(result.ok),
            "label_recall": label_recall_for_page(result.texts, PAGE_ROWS),
            "ocr": ocr_json,
            "tests": test_records,
            "files": files,
        }
        records.append(rec)
        print(f"[{idx:02d}/{len(shots_meta):02d}] {sid} {file_name}: "
              f"screen={'OK' if rec['screen_detected'] else 'FAIL'} "
              f"ocr={'OK' if rec['ocr_nonempty'] else result.reason_code} "
              f"lines={len(result.lines)} total={result.timings.get('total_ms', 0):.0f}ms")

    # 把会话目录名以不敏感形式保存在 summary 中（仅本地 json，不写完整路径到报告）
    session_for_summary = dict(session)
    session_for_summary["_session_dir"] = str(session_dir)
    summary = _summarize(session_for_summary, records, controlled, warm_ms,
                         started, pipeline_cfg, match_cfg)
    summary["eval_dir_name"] = out_dir.name
    summary["session_name"] = session_dir.name

    payload = {"summary": summary, "shots": records, "controlled_low_confidence": controlled}
    save_json(out_dir / "eval.json", payload)
    if write_overlays:
        _make_contact_sheet(records, out_dir, out_dir / "contact_sheet.jpg")

    lines = [
        "PhoneBot S03 正式验收评测（独立新实拍）",
        f"采集会话: {session_dir.name}",
        f"样本照片: {summary['shot_count']}；屏幕检出: {summary['screen_detected']}/{summary['shot_count']}；"
        f"OCR 非空: {summary['ocr_nonempty']}/{summary['shot_count']}",
        f"OCR 页面标签级召回: {summary['ocr_label_recall']['matched']}/"
        f"{summary['ocr_label_recall']['total']} = {summary['ocr_label_recall']['recall']}",
        f"正样本定位成功: {summary['positive_tests']['located_inside_gt']}/"
        f"{summary['positive_tests']['total']} = {summary['positive_tests']['location_success_rate']}",
        f"同名重复处理: {summary['duplicate']['passed']}/{summary['duplicate']['total']}",
        f"目标不存在拒绝: {summary['missing']['passed']}/{summary['missing']['total']}",
        f"天然低置信度严格拒绝: {summary['low_confidence_natural']['passed']}/"
        f"{summary['low_confidence_natural']['total']}",
        f"受控低置信度拒绝: {summary['low_confidence_controlled']['passed']}/"
        f"{summary['low_confidence_controlled']['total']}",
        f"正样本端到端耗时 ms: {summary['timings_ms']['positive_end_to_end']}",
        f"验收条件全部满足: {summary['overall_pass']}",
        "",
    ]
    for k, v in summary["acceptance_criteria"].items():
        lines.append(f"  [{'PASS' if v else 'FAIL'}] {k}")
    if summary["failures"]:
        lines.append("")
        lines.append("失败/未通过项:")
        for f in summary["failures"]:
            lines.append(f"  - {f.get('shot_id')} {f.get('test_type')} {f.get('query')}: "
                         f"{f.get('failure_code')} {f.get('failure_detail', '')}")
    (out_dir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:14]))
    print(f"输出目录: {out_dir}")
    return {"summary": summary, "shots": records,
            "controlled_low_confidence": controlled, "out_dir": str(out_dir)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="S03 独立新实拍正式验收离线评测（不覆盖原图/旧结果）")
    ap.add_argument("--session", default="",
                    help="S03 验收采集会话目录；留空默认选择 data/s03 下最新的 acceptance_*")
    ap.add_argument("--out", default="", help="输出目录；留空新建 data/s03/eval_acceptance_时间")
    ap.add_argument("--no-warmup", action="store_true", help="不执行首次推理预热（正式验收不建议）")
    ap.add_argument("--no-overlays", action="store_true", help="不生成叠加调试图（仅用于本地快速自测）")
    ap.add_argument("--max-shots", type=int, default=0, help="仅测试脚本用：只看前几张（正式验收不要设置）")
    args = ap.parse_args(argv)
    try:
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
            print("请先完成手机实拍采集和人工区域标注，再运行本评测。")
            return 2
    if not session.is_dir():
        print("采集会话目录不存在：", session)
        return 2

    out = Path(args.out) if args.out else new_eval_dir()
    try:
        res = evaluate_session(session, out, do_warmup=not args.no_warmup,
                               max_shots=args.max_shots or None,
                               write_overlays=not args.no_overlays)
    except FileExistsError as exc:
        print(str(exc))
        return 3
    print("评测完成。是否达到全部验收条件：", "是" if res["summary"]["overall_pass"] else "否（详见 summary.txt）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
