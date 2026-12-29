"""S02-B 引导式实拍采集（NET-01：电脑保持联网，通过同一局域网访问开发板）。

用法（在仓库根目录下）：
    .venv\\Scripts\\python.exe -m host.tools.capture_session
    .venv\\Scripts\\python.exe -m host.tools.capture_session --url http://<开发板IP>

流程：脚本逐张提示场景 -> 按回车从开发板 /still 取一张 1600x1200 原图
-> 存到 data\\s02b\\real\\<编号>_<场景>.jpg -> 立刻跑一次屏幕检测并打印结果。
不切换电脑 Wi-Fi；留空 --url 时自动发现（mDNS / 上次地址）。
原图只新增，不覆盖（同名文件存在时自动加序号）。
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
DEFAULT_OUT = ROOT / "data" / "s02b" / "real"
DEFAULT_URL = ""

# (编号, 短名, 场景说明, 操作提示)
SCENES = [
    ("B01", "home_1", "测试一 亮屏桌面(1)",
     "手机解锁停在主屏幕，屏幕朝上放稳在镜头下；四个角必须都在画面里，四周留一圈桌面。"),
    ("B02", "home_2", "测试一 亮屏桌面(2)",
     "还是主屏幕，把手机整体往旁边挪 2-3 厘米再拍。"),
    ("B03", "settings_1", "测试二 设置页面(1)",
     "打开手机的“设置”页面，摆回画面中间。"),
    ("B04", "settings_2", "测试二 设置页面(2)",
     "还是设置页，位置略微挪动一下再拍。"),
    ("B05", "dark_1", "测试三 深色界面(1)",
     "打开深色模式，或打开一个黑底/深色背景的界面。"),
    ("B06", "dark_2", "测试三 深色界面(2)",
     "还是深色界面，位置略微挪动一下再拍。"),
    ("B07", "shift_left", "测试四 向左移动",
     "把手机整体往画面左边移（保持完整入镜），界面用主屏幕或设置页都行。"),
    ("B08", "shift_right", "测试四 向右移动",
     "把手机整体往画面右边移（保持完整入镜）。"),
    ("B09", "rotate", "测试五 轻微旋转",
     "把手机在桌面上顺时针转 5-10 度（不要转太猛）。"),
    ("B10", "tilt", "测试五 倾斜(透视)",
     "把手机一头垫高一点，让摄像头斜着看屏幕（上边或下边抬高约 1-2 厘米）。"),
    ("B11", "extra_1", "备用样本 1",
     "任意普通界面（比如相册、聊天页、浏览器网页），摆正拍一张。"),
    ("B12", "extra_2", "备用样本 2",
     "再换一个普通界面拍一张。"),
]


def fetch_still(url: str, timeout: float = 10.0, token: str | None = None) -> bytes:
    from host.network.device import TOKEN_HEADER, open_direct
    token = token if token is not None else os.environ.get("PHONEBOT_TOKEN", "").strip()
    headers = {"Cache-Control": "no-store"}
    if token:
        headers[TOKEN_HEADER] = token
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


def run_detection(img):
    try:
        from host.vision.screen_detector import detect_screen
        return detect_screen(img, want_rectified=False, keep_candidates=False, want_debug=False)
    except Exception as exc:  # 检测异常不影响采集
        print("  [warn] 检测器异常:", exc)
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


def load_log(log_path: Path) -> list:
    if log_path.exists():
        try:
            return json.loads(log_path.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def save_log(log_path: Path, entries: list) -> None:
    log_path.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="S02-B 引导式实拍采集")
    ap.add_argument("--url", default=DEFAULT_URL, help="可选的开发板地址；留空自动发现（不切换电脑 Wi-Fi）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="照片保存目录")
    ap.add_argument("--start", type=int, default=1, help="从第几张开始（1-12）")
    ap.add_argument("--end", type=int, default=len(SCENES), help="到第几张结束")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    log_path = out_dir / "_capture_session.json"
    entries = load_log(log_path)
    return _capture_loop(args, out_dir, log_path, entries)


def _capture_loop(args, out_dir: Path, log_path: Path, entries: list) -> int:
    from host.ocr.camera_client import CameraClient

    camera = CameraClient(base_url=(args.url or "").strip() or None, timeout=10.0, failover=True)
    print("=" * 78)
    print(" PhoneBot S02-B  实拍采集（电脑保持家里 Wi-Fi，不自动切换网络）")
    print(" 取图地址:", (args.url or "").strip() or "自动发现（mDNS / 上次成功地址）")
    print(" 保存目录:", out_dir)
    print(" 操作：摆好手机 -> 按【回车】拍照；输入 r 回车=重拍；s 回车=跳过；q 回车=退出")
    print("=" * 78)

    while True:
        cap = camera.fetch_still()
        if cap.ok and cap.raw:
            print(f"连通正常，地址 {camera.base_url}，样例 {len(cap.raw)/1024:.0f} KB")
            break
        print("连不上开发板:", cap.error_code, "-", cap.error_text)
        print("请确认：1) 电脑仍连着家里 Wi-Fi；2) 电脑与开发板连接同一个路由器；")
        print("          3) 访问码已按 docs/NETWORK.md 设置（串口输入 phonebot-token 查看，不要把访问码发给 AI）。")
        ans = input("重试请按回车，退出输入 q：").strip().lower()
        if ans == "q":
            return 2

    for i in range(max(1, args.start), min(args.end, len(SCENES)) + 1):
        sid, slug, title, hint = SCENES[i - 1]
        base = f"{sid}_{slug}"
        existing = [e for e in entries if e.get("scene") == sid]
        print()
        print("-" * 78)
        print(f"【{i}/{len(SCENES)}】 {sid}  {title}" + ("   (已拍过，可重拍)" if existing else ""))
        print("  操作:", hint)
        while True:
            ans = input("  摆好后按【回车】拍照 / r=重拍 / s=跳过 / q=退出: ").strip().lower()
            if ans == "q":
                print("已退出。")
                return 0
            if ans == "s":
                print("  已跳过", sid)
                break
            try:
                t0 = time.time()
                cap = camera.fetch_still()
                if not cap.ok:
                    raise RuntimeError(f"{cap.error_code}: {cap.error_text}")
                data = cap.raw
                if not data:
                    raise RuntimeError("empty response")
            except Exception as exc:
                print("  取图失败:", exc, "（确认仍在同一局域网，再按回车重试）")
                continue
            img = decode_jpeg(data)
            if img is None:
                print("  取图返回的不是有效 JPEG，重试。")
                continue
            h, w = img.shape[:2]
            path = save_unique(out_dir, base, data)
            sha = hashlib.sha256(data).hexdigest()
            b = mean_brightness(img)
            det = run_detection(img)
            ok = bool(det.ok) if det is not None else False
            q = getattr(det, "quality", 0.0) if det is not None else 0.0
            ms = getattr(det, "elapsed_ms", 0.0) if det is not None else 0.0
            reason = getattr(det, "reason_text", "") if det is not None else ""
            print(f"  已保存 {path.name}  {w}x{h}  {len(data)/1024:.0f} KB  亮度均值 {b:.0f}")
            if ok:
                print(f"  检测: OK  质量 {q:.1f}  耗时 {ms:.0f} ms")
            else:
                print(f"  检测: 失败  {reason}  耗时 {ms:.0f} ms")
            entries.append({
                "scene": sid, "title": title, "file": path.name,
                "width": w, "height": h, "bytes": len(data), "sha256": sha,
                "brightness": round(b, 1), "elapsed_s": round(time.time() - t0, 2),
                "detect_ok": ok, "detect_quality": round(float(q), 2),
                "detect_ms": round(float(ms), 1), "detect_reason": reason,
                "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            save_log(log_path, entries)
            if not ok:
                again = input("  这张没检测到屏幕。输入 r 回车重拍，直接回车=保留并继续: ").strip().lower()
                if again == "r":
                    continue
            break

    print()
    print("=" * 78)
    print(f"采集结束，共 {len(entries)} 条记录。照片在: {out_dir}")
    print("拍完后不用切换电脑 Wi-Fi，直接告诉 Codex「拍完了」。")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())
