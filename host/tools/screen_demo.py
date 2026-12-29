# -*- coding: utf-8 -*-
"""PhoneBot 无板演示：S02-B 普通手机屏幕自动检测（纯本地，不接开发板）。

演示什么
    给程序一张“桌面 + 手机”的照片，它会自动找出手机屏幕所在的四边形：
    四个角点、中心、倾斜角、质量评分、耗时；屏幕被透视矫正后另存一份。
    不满足条件时（空桌面 / 息屏 / 白纸）必须明确返回失败原因，不硬凑坐标。

数据从哪来
    只使用仓库里的公开合成图生成器 host/tests/make_synthetic.py 现场生成的样例
    （写入 .cache/s02b/synthetic，被 .gitignore 忽略）。
    合成图**不能**代表真实摄像头实拍成绩：S02-B 的验收成绩见
    reports/S02-calibration-v1.md。

不做什么
    不连开发板、不访问 HTTP、不打开摄像头、不切换电脑 Wi-Fi、不改任何原始文件。

用法（在仓库根目录）
    .\\tools\\demo.ps1
    .\\.venv\\Scripts\\python.exe -m host.tools.screen_demo
    .\\.venv\\Scripts\\python.exe -m host.tools.screen_demo --open

输出
    控制台逐张结果；logs/demo/ 下的可视化调试页面（index.html）和 demo_result.json。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.tests.synthetic_cache import ensure_synthetic  # noqa: E402
from host.ui.debug_report import generate_debug_report  # noqa: E402
from host.vision.imageio import imread_any  # noqa: E402
from host.vision.screen_detector import DetectConfig, detect_screen  # noqa: E402

# (文件名, 期望能否检出, 中文说明)
DEMO_CASES = (
    ("syn_02_settings_light.png", True, "浅色设置页"),
    ("syn_03_settings_dark.png", True, "深色设置页"),
    ("syn_08_rot_plus7.png", True, "手机旋转约 7 度"),
    ("neg_01_empty_desk.png", False, "空桌面（没有手机）"),
    ("neg_02_phone_offscreen.png", False, "手机息屏（屏幕全黑）"),
    ("neg_03_white_paper.png", False, "A4 白纸（不是手机屏幕）"),
)


def _fmt_pt(p) -> str:
    return f"({float(p[0]):.0f}, {float(p[1]):.0f})"


def run_case(path: Path, expect_ok: bool, label: str, cfg: DetectConfig) -> dict:
    """对一张图跑一次检测，返回可写入 JSON 的结果。"""
    img = imread_any(path)
    if img is None:
        return {"file": path.name, "label": label, "expect_ok": expect_ok,
                "ok": False, "error": "无法读取图片", "elapsed_ms": 0.0}
    det = detect_screen(img, cfg=cfg, want_rectified=True, keep_candidates=True,
                        want_debug=True)
    rec = det.to_json()
    rec.update({
        "file": path.name,
        "label": label,
        "expect_ok": expect_ok,
        "image_size": [int(img.shape[1]), int(img.shape[0])],
        "matched": bool(det.ok) == bool(expect_ok),
    })
    return rec


def print_case(idx: int, total: int, r: dict) -> None:
    mark = "OK " if r["matched"] else "!! "
    print(f"\n[{idx}/{total}] {mark}{r['file']}  -  {r['label']}")
    print(f"      期望: {'应识别出屏幕' if r['expect_ok'] else '应明确拒绝'}")
    if "error" in r:
        print(f"      实际: 读取失败 - {r['error']}")
        return
    if r["ok"]:
        print(f"      实际: 识别成功 | 质量 {r['quality']:.1f}（{r['quality_level']}）"
              f" | 耗时 {r['elapsed_ms']:.1f} ms")
        c = r["corners"]
        print("      角点: " + " ".join(
            f"{n}{_fmt_pt(p)}" for n, p in zip(("TL", "TR", "BR", "BL"), c)))
        print(f"      中心: {_fmt_pt(r['center'])} | 倾斜: {r['tilt_deg']:+.2f} 度"
              f" | 宽高比: {r['aspect']:.2f} | 面积占比: {r['area_ratio']:.2f}")
        if r.get("rectified_size"):
            w, h = r["rectified_size"]
            print(f"      透视矫正图: {w} x {h} 像素")
    else:
        print(f"      实际: 检测失败 | 原因 {r['reason_code']}: {r['reason_text']}"
              f" | 耗时 {r['elapsed_ms']:.1f} ms")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PhoneBot 无板演示：S02-B 普通手机屏幕自动检测（只用公开合成图）")
    ap.add_argument("--out", default=str(ROOT / "logs" / "demo"),
                    help="调试页面与结果输出目录（默认 logs\\\\demo，已被 .gitignore 忽略）")
    ap.add_argument("--open", action="store_true", help="生成后用默认浏览器打开总览页")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    syn_dir = ensure_synthetic()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = DetectConfig()
    print("=" * 74)
    print("PhoneBot 无板演示：S02-B 普通手机屏幕自动检测")
    print("样本：公开合成图（仅演示算法流程，不代表真实实拍验收成绩）")
    print("不连接开发板 / 不访问摄像头 / 不联网 / 不切换电脑 Wi-Fi")
    print("=" * 74)

    results = []
    for i, (name, expect_ok, label) in enumerate(DEMO_CASES, start=1):
        r = run_case(syn_dir / name, expect_ok, label, cfg)
        results.append(r)
        print_case(i, len(DEMO_CASES), r)

    n_pos = sum(1 for r in results if r["expect_ok"])
    n_neg = sum(1 for r in results if not r["expect_ok"])
    n_pos_ok = sum(1 for r in results if r["expect_ok"] and r.get("ok"))
    n_neg_ok = sum(1 for r in results if (not r["expect_ok"]) and r.get("matched"))
    n_match = sum(1 for r in results if r.get("matched"))
    ok_elapsed = [r["elapsed_ms"] for r in results if r.get("ok")]

    print("\n" + "-" * 74)
    print(f"正样本：识别成功 {n_pos_ok}/{n_pos}")
    print(f"负样本：正确拒绝 {n_neg_ok}/{n_neg}")
    if ok_elapsed:
        print("正样本单张检测耗时(ms)：最小 %.1f / 最大 %.1f" % (min(ok_elapsed), max(ok_elapsed)))
    all_ok = n_match == len(DEMO_CASES)
    print("结论：%s" % ("6 个样例全部符合预期（合成图自检，不是验收）" if all_ok
                      else "存在与预期不符的样例，请看上面的 !! 行"))

    # 可视化调试页面：原始图 / 边缘 / 轮廓与角点 / 矫正图 / 中心 / 质量 / 耗时 / 失败原因
    paths = [syn_dir / name for name, _, _ in DEMO_CASES]
    report = generate_debug_report(paths, out_dir, cfg=cfg)

    result = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "kind": "synthetic_no_board_demo",
        "note": "合成图自检，仅演示算法与调试界面，不代表真实实拍验收成绩",
        "all_matched": all_ok,
        "positives_detected": [n_pos_ok, n_pos],
        "negatives_rejected": [n_neg_ok, n_neg],
        "wall_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "debug_index": report["index"],
        "cases": results,
    }
    (out_dir / "demo_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n可视化调试页面: {report['index']}")
    print(f"结构化结果    : {out_dir / 'demo_result.json'}")
    print("页面里可看到：原始图像、边缘检测、屏幕轮廓、四个角点、透视矫正图、")
    print("              屏幕中心、质量评分、算法耗时、是否成功、失败原因。")
    print("（logs/ 已被 .gitignore 忽略，不会进入 Git，也不会上传。）")

    if args.open:
        try:
            os.startfile(report["index"])  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            print("自动打开浏览器失败，请手动打开:", report["index"], "|", e)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
