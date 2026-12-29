# -*- coding: utf-8 -*-
r"""PhoneBot S03 正式验收：引导式新实拍采集（1600x1200 原图，不覆盖原图）。

用法（在仓库根目录下运行；电脑保持连接家庭 Wi-Fi，电脑与开发板在同一个局域网）：
    .venv\Scripts\python.exe -m host.tools.s03_capture
    .venv\Scripts\python.exe -m host.tools.s03_capture --url http://<开发板局域网IP>
    .venv\Scripts\python.exe -m host.tools.s03_capture --url http://phonebot.local

重要：
- 本工具只保存新照片和本地会话 JSON；不保存 Wi-Fi 密码、不上传任何照片。
- 不切换电脑 Wi-Fi：采集期间电脑必须保持联网（Codex 走云端模型）。
- 设备地址默认自动发现（mDNS -> 上次成功地址）；也可用 --url 手动指定。
- 访问码只从环境变量 PHONEBOT_TOKEN 读取，不写入源码、会话文件或日志。
- 11 个拍摄位包含 10 个正样本目标定位测试 + 1 个低置信度实拍尝试；
  A01 同图附加“目标不存在（计算器）”，A02 同图附加“同名重复（相册）”。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.ocr.acceptance import SCHEMA_SESSION, now_iso, sha256_file, save_json  # noqa: E402
from host.network.device import TOKEN_HEADER, open_direct  # noqa: E402

DEFAULT_URL = ""
DEFAULT_PARENT = ROOT / "data" / "s03"
MAX_ATTEMPTS = 3

# (shot_id, slug, page, 标题, 操作提示, tests)
SCENES = [
    {
        "shot_id": "A01", "slug": "light_center", "page": "light",
        "title": "浅色页面 · 居中",
        "hint": "切到【浅色】测试页标签；手机摆正、居中平放，四个角都在画面里，四周留桌面。",
        "tests": [{"type": "positive", "query": "蓝牙"},
                  {"type": "missing", "query": "计算器"}],
    },
    {
        "shot_id": "A02", "slug": "light_left", "page": "light",
        "title": "浅色页面 · 向左移",
        "hint": "仍用【浅色】页；把手机整体往画面左边挪 2～3 厘米，保持完整入镜。",
        "tests": [{"type": "positive", "query": "无线局域网"},
                  {"type": "duplicate", "query": "相册"}],
    },
    {
        "shot_id": "A03", "slug": "light_right", "page": "light",
        "title": "浅色页面 · 向右移",
        "hint": "仍用【浅色】页；把手机整体往画面右边挪 2～3 厘米，保持完整入镜。",
        "tests": [{"type": "positive", "query": "显示与亮度"}],
    },
    {
        "shot_id": "A04", "slug": "light_rotate", "page": "light",
        "title": "浅色页面 · 顺时针旋转",
        "hint": "仍用【浅色】页；把手机在桌面上顺时针转约 8～12 度（不要转太多）。",
        "tests": [{"type": "positive", "query": "声音与振动"}],
    },
    {
        "shot_id": "A05", "slug": "light_tilt", "page": "light",
        "title": "浅色页面 · 轻倾斜",
        "hint": "仍用【浅色】页；把手机一头用小物件垫高 1～2 厘米，形成轻微透视。",
        "tests": [{"type": "positive", "query": "电池"}],
    },
    {
        "shot_id": "A06", "slug": "dark_center", "page": "dark",
        "title": "深色页面 · 居中",
        "hint": "切到【深色】测试页标签；拿走垫高物，手机摆正居中。",
        "tests": [{"type": "positive", "query": "存储"}],
    },
    {
        "shot_id": "A07", "slug": "dark_left", "page": "dark",
        "title": "深色页面 · 向左移",
        "hint": "仍用【深色】页；手机整体向左挪 2～3 厘米，保持完整入镜。",
        "tests": [{"type": "positive", "query": "个人热点"}],
    },
    {
        "shot_id": "A08", "slug": "dark_rotate", "page": "dark",
        "title": "深色页面 · 逆时针旋转",
        "hint": "仍用【深色】页；把手机逆时针转约 8～12 度。",
        "tests": [{"type": "positive", "query": "蓝牙"}],
    },
    {
        "shot_id": "A09", "slug": "small_center", "page": "small",
        "title": "小字体页面 · 居中",
        "hint": "切到【小字体】测试页标签；手机摆正居中。",
        "tests": [{"type": "positive", "query": "无线局域网"}],
    },
    {
        "shot_id": "A10", "slug": "small_tilt", "page": "small",
        "title": "小字体页面 · 轻倾斜",
        "hint": "仍用【小字体】页；把手机一头轻轻垫高 1～2 厘米，形成轻微透视。",
        "tests": [{"type": "positive", "query": "显示与亮度"}],
    },
    {
        "shot_id": "A11", "slug": "low_conf_blur", "page": "light",
        "title": "低置信度尝试 · 失焦/反光",
        "hint": "切回【浅色】页；故意制造轻微失焦/反光（例如拿手机轻轻晃动时拍，或让灯光反光挡住部分字）。只用于尝试低置信度拒绝，不计入 10 次正确定位。",
        "tests": [{"type": "low_conf_natural", "query": "蓝牙"}],
    },
]


def new_session_dir() -> Path:
    base = DEFAULT_PARENT / ("acceptance_" + time.strftime("%Y%m%d_%H%M%S"))
    p = base
    k = 2
    while p.exists():
        p = Path(str(base) + f"_{k}")
        k += 1
    return p


def load_session(out_dir: Path) -> dict:
    p = out_dir / "_capture_session.json"
    if p.exists():
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(s, dict) and isinstance(s.get("shots"), list):
                s.setdefault("attempts", [])
                return s
        except Exception:
            pass
    return {"schema": SCHEMA_SESSION, "created_at": now_iso(), "updated_at": now_iso(),
            "note": "S03 正式验收新实拍会话；仅本机使用，不上传照片、哈希或 Wi-Fi 信息。",
            "shots": [], "attempts": []}


def save_session(out_dir: Path, session: dict) -> None:
    session["updated_at"] = now_iso()
    save_json(out_dir / "_capture_session.json", session)


def fetch_still(url: str, timeout: float = 10.0, token: str | None = None) -> bytes:
    """底层取图函数（保留给旧脚本调用）；访问码只从参数或环境变量 PHONEBOT_TOKEN 读取。"""
    tok = (token if token is not None else os.environ.get("PHONEBOT_TOKEN", "")).strip()
    headers = {"Cache-Control": "no-store", "Connection": "close"}
    if tok:
        headers[TOKEN_HEADER] = tok
    req = urllib.request.Request(url, headers=headers)
    with open_direct(req, timeout=timeout) as resp:
        data = resp.read()
    if not data:
        raise RuntimeError("empty response")
    return data


def decode_jpeg(data: bytes):
    import cv2
    arr = np.frombuffer(data, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def mean_brightness(img) -> float:
    import cv2
    return float(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).mean())


def run_screen_check(img):
    """只跑 S02 屏幕检测，确认手机完整入镜；不跑 OCR/目标搜索，避免按算法结果挑样本。"""
    try:
        from host.vision.screen_detector import detect_screen
        return detect_screen(img, want_rectified=False, keep_candidates=False, want_debug=False)
    except Exception as exc:  # noqa: BLE001
        print("  [提示] 屏幕检测异常:", exc)
        return None


def save_unique(out_dir: Path, base: str, data: bytes) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / (base + ".jpg")
    k = 1
    while p.exists():
        k += 1
        p = out_dir / f"{base}_{k}.jpg"
    p.write_bytes(data)
    return p


def active_shot(session: dict, shot_id: str):
    for s in session["shots"]:
        if s.get("shot_id") == shot_id:
            return s
    return None


def upsert_shot(session: dict, shot_rec: dict) -> None:
    shots = [s for s in session["shots"] if s.get("shot_id") != shot_rec["shot_id"]]
    shots.append(shot_rec)
    shots.sort(key=lambda s: s.get("shot_id", ""))
    session["shots"] = shots


def _base_from_arg(url: str) -> str:
    """把 --url 里可能带的 /still、/capture、/status 去掉，只留基础地址。"""
    raw = str(url or "").strip().rstrip("/")
    low = raw.lower()
    for suffix in ("/still", "/capture", "/status"):
        if low.endswith(suffix):
            return raw[: -len(suffix)]
    return raw


def _capture_loop(args, out_dir: Path, session: dict) -> int:
    from host.ocr.camera_client import CameraClient

    client = CameraClient(base_url=_base_from_arg(args.url) or None, timeout=10.0, failover=True)
    shown = client.base_url or "自动发现（mDNS phonebot.local / 上次成功地址）"
    print("=" * 78)
    print(" PhoneBot S03 正式验收采集（新实拍照片，原图只新增、不覆盖）")
    print(" 取图地址:", shown + "/still")
    print(" 保存目录:", out_dir)
    print(" 网络要求：电脑保持连接家里 Wi-Fi（不要切到开发板热点），")
    print("           只要电脑与开发板在同一个局域网即可，工作过程中不会断网。")
    print(" 手机准备：")
    print("   1) 手机浏览器已打开验收测试页，并分别打开【浅色】【深色】【小字体】3 个标签页")
    print("   2) 手机保持常亮、不要锁屏；采集时不要刷新网页")
    print("   3) 手机连接家里 Wi-Fi（不是开发板热点），所以手机可以正常上网")
    print(" 操作：摆好手机 -> 按【回车】拍照；r 回车=重拍；s 回车=跳过；q 回车=退出")
    print("=" * 78)

    while True:
        cap = client.fetch_still(timeout=10.0)
        if cap.ok:
            print(f"取图接口连通正常：{cap.width}x{cap.height}，{cap.bytes / 1024:.0f} KB，"
                  f"耗时 {cap.elapsed_ms:.0f} ms（地址 {client.base_url}，来源 {client.state.last_discovery or '手动'}）")
            break
        print("连不上取图地址:", cap.error_code, cap.error_text)
        print("请确认：1) 电脑仍连着家里 Wi-Fi；2) 开发板已连上同一个路由器（串口会打印局域网 IP）；"
              "3) 若提示需要访问码，先在串口控制台用 phonebot-token 查看访问码并设置环境变量 PHONEBOT_TOKEN。")
        ans = input("重试请按回车，退出输入 q：").strip().lower()
        if ans == "q":
            return 2

    for i, scene in enumerate(SCENES, 1):
        if i < args.start or i > args.end:
            continue
        sid = scene["shot_id"]
        base = f"{sid}_{scene['slug']}"
        existing = active_shot(session, sid)
        print()
        print("-" * 78)
        print(f"【{i}/{len(SCENES)}】 {sid}  {scene['title']}" + ("   （已拍过）" if existing else ""))
        print("  操作:", scene["hint"])
        if existing:
            ans = input("  这张已拍过：按回车跳过 / 输入 r 重拍 / q 退出: ").strip().lower()
            if ans == "q":
                print("已退出，已拍照片保留。")
                return 0
            if ans != "r":
                continue

        while True:
            ans = input("  摆好后按【回车】拍照 / s=跳过 / q=退出: ").strip().lower()
            if ans == "q":
                print("已退出。")
                return 0
            if ans == "s":
                print("  已跳过", sid)
                break
            t0 = time.time()
            cap = client.fetch_still(timeout=10.0)
            if not cap.ok:
                print("  取图失败:", cap.error_code, cap.error_text, "（电脑保持家里 Wi-Fi；确认后按回车重试）")
                continue
            data = cap.raw
            img = cap.image
            if img is None:
                print("  返回的不是有效 JPEG，请重试。")
                continue
            h, w = img.shape[:2]
            if (w, h) != (1600, 1200):
                print(f"  警告：原图分辨率是 {w}x{h}，不是约定的 1600x1200；请确认取图地址是 /still。")
            path = save_unique(out_dir, base, data)
            sha = hashlib.sha256(data).hexdigest()
            b = mean_brightness(img)
            det = run_screen_check(img)
            det_ok = bool(det.ok) if det is not None else False
            det_q = float(getattr(det, "quality", 0.0)) if det is not None else 0.0
            det_ms = float(getattr(det, "elapsed_ms", 0.0)) if det is not None else 0.0
            det_reason = getattr(det, "reason_text", "") if det is not None else "检测器异常"
            print(f"  已保存 {path.name}  {w}x{h}  {len(data)/1024:.0f} KB  亮度均值 {b:.0f}")
            if det_ok:
                print(f"  屏幕检测: OK  质量 {det_q:.1f}  耗时 {det_ms:.0f} ms")
            else:
                print(f"  屏幕检测: 失败  {det_reason}  耗时 {det_ms:.0f} ms")

            prev_n = sum(1 for a in session["attempts"] if a.get("shot_id") == sid)
            attempt = {
                "attempt": prev_n + 1,
                "file": path.name, "width": w, "height": h,
                "bytes": len(data), "sha256": sha,
                "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "elapsed_s": round(time.time() - t0, 2),
                "brightness": round(b, 1),
                "screen_detect_ok": det_ok, "screen_quality": round(det_q, 2),
                "screen_ms": round(det_ms, 1), "screen_reason": det_reason,
            }
            shot_rec = {
                "shot_id": sid, "slug": scene["slug"], "title": scene["title"],
                "page": scene["page"], "tests": [dict(t) for t in scene["tests"]],
                **attempt,
            }
            session["attempts"].append({"shot_id": sid, **attempt})
            upsert_shot(session, shot_rec)
            save_session(out_dir, session)

            if not det_ok:
                again = input("  屏幕检测未通过，建议重拍：输入 r 回车重拍，直接回车=保留并继续: ").strip().lower()
                if again == "r":
                    continue
            break

    print()
    print("=" * 78)
    done = [s for s in session["shots"] if s.get("shot_id") in {sc["shot_id"] for sc in SCENES}]
    print(f"采集完成：当前会话有 {len(done)}/{len(SCENES)} 个拍摄位。照片在: {out_dir}")
    print("原图从不覆盖；重拍产生的旧文件保留在目录中，但会话只指向最新一张。")
    print("请回复 Codex：「拍完了」。")
    print("=" * 78)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PhoneBot S03 正式验收新实拍采集（同一局域网，不切换电脑 Wi-Fi）")
    ap.add_argument("--url", default=DEFAULT_URL,
                    help="开发板地址，如 http://192.168.x.x 或 http://phonebot.local；留空=自动发现")
    ap.add_argument("--out", default="", help="会话目录；留空=新建 data/s03/acceptance_时间")
    ap.add_argument("--start", type=int, default=1, help="从第几个拍摄位开始（1-11）")
    ap.add_argument("--end", type=int, default=len(SCENES), help="到第几个拍摄位结束")
    args = ap.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    out_dir = Path(args.out) if args.out else new_session_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    session = load_session(out_dir)
    return _capture_loop(args, out_dir, session)


if __name__ == "__main__":
    raise SystemExit(main())