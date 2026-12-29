"""S02-B 开发用合成测试集生成器（仅用于算法调参自测，不作为最终验收）。

生成“桌面 + 手机 + 屏幕内容”的合成照片，包含：
- 正样本 10 张：白底页面 / 浅色设置 / 深色设置 / 桌面图标 / 彩色壁纸 / 左移 / 右移 / 旋转 / 透视倾斜 / 横屏；
- 负样本 3 张：空桌面 / 手机息屏 / 白纸（不应识别为手机屏幕）。
同时输出真值角点 _gt.json，便于开发阶段快速计算角点误差。

注意：合成样本不能替代真实摄像头拍摄照片的最终验收。
"""

from __future__ import annotations

import json
import math
import os
import zlib
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / ".cache" / "s02b" / "synthetic"   # 生成物约 45 MB，被 .gitignore 忽略，不入库


def font(size: int):
    for name in ("arial.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def render_screen(kind: str, w: int, h: int) -> Image.Image:
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)

    if kind == "white_page":
        d.rectangle([0, 0, w, h], fill=(250, 250, 250))
        sq = w // 10
        m = int(w * 0.10)
        for (x, y, color) in [(m, m, (46, 160, 67)), (w - m - sq, m, (219, 68, 55)),
                              (m, h - m - sq, (66, 133, 244)), (w - m - sq, h - m - sq, (244, 180, 0))]:
            d.rectangle([x, y, x + sq, y + sq], fill=color)
        r = int(w * 0.055)
        for i in range(9):
            cx = int(w * (0.20 + 0.30 * (i % 3)))
            cy = int(h * (0.20 + 0.30 * (i // 3)))
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(15, 15, 15))
            d.text((cx - r // 2, cy - r // 2), str(i + 1), fill=(250, 250, 250), font=font(int(r * 1.2)))

    elif kind == "settings_light":
        d.rectangle([0, 0, w, h], fill=(242, 243, 247))
        d.text((int(w * 0.07), int(h * 0.035)), "Settings", fill=(20, 20, 20), font=font(int(w * 0.075)))
        f = font(int(w * 0.042))
        rows = ["Wi-Fi", "Bluetooth", "Mobile data", "Display", "Sound", "Notifications",
                "Battery", "Storage", "Privacy", "About phone"]
        y = int(h * 0.12)
        row_h = int(h * 0.078)
        for i, name in enumerate(rows):
            d.rounded_rectangle([int(w * 0.05), y, int(w * 0.95), y + row_h - 14], radius=22, fill=(255, 255, 255))
            d.text((int(w * 0.10), y + int(row_h * 0.22)), name, fill=(40, 40, 40), font=f)
            # 右侧开关
            sx, sy = int(w * 0.80), y + int(row_h * 0.30)
            on = (i % 2 == 0)
            d.rounded_rectangle([sx, sy, sx + int(w * 0.11), sy + int(row_h * 0.42)],
                                radius=int(row_h * 0.21), fill=(52, 199, 89) if on else (190, 190, 195))
            kx = sx + int(w * 0.085) if on else sx + int(w * 0.02)
            d.ellipse([kx, sy + 6, kx + int(row_h * 0.36), sy + int(row_h * 0.36)], fill=(255, 255, 255))
            y += row_h

    elif kind == "settings_dark":
        d.rectangle([0, 0, w, h], fill=(14, 14, 16))
        d.text((int(w * 0.07), int(h * 0.035)), "Settings", fill=(240, 240, 240), font=font(int(w * 0.075)))
        f = font(int(w * 0.042))
        rows = ["Wi-Fi", "Bluetooth", "Mobile data", "Display", "Sound", "Notifications",
                "Battery", "Storage", "Privacy", "About phone"]
        y = int(h * 0.12)
        row_h = int(h * 0.078)
        for i, name in enumerate(rows):
            d.rounded_rectangle([int(w * 0.05), y, int(w * 0.95), y + row_h - 14], radius=22, fill=(30, 30, 34))
            d.text((int(w * 0.10), y + int(row_h * 0.22)), name, fill=(225, 225, 225), font=f)
            sx, sy = int(w * 0.80), y + int(row_h * 0.30)
            on = (i % 2 == 0)
            d.rounded_rectangle([sx, sy, sx + int(w * 0.11), sy + int(row_h * 0.42)],
                                radius=int(row_h * 0.21), fill=(50, 130, 246) if on else (70, 70, 76))
            kx = sx + int(w * 0.085) if on else sx + int(w * 0.02)
            d.ellipse([kx, sy + 6, kx + int(row_h * 0.36), sy + int(row_h * 0.36)], fill=(240, 240, 240))
            y += row_h

    elif kind == "dark_minimal":
        d.rectangle([0, 0, w, h], fill=(2, 2, 2))
        f1 = font(int(w * 0.09))
        f2 = font(int(w * 0.04))
        d.text((int(w * 0.10), int(h * 0.30)), "22:45", fill=(250, 250, 250), font=f1)
        d.text((int(w * 0.10), int(h * 0.38)), "Monday, Dec 29", fill=(200, 200, 200), font=f2)
        for i in range(3):
            y = int(h * (0.50 + 0.08 * i))
            d.text((int(w * 0.10), y), "Notification %d" % (i + 1), fill=(180, 180, 180), font=f2)
        d.rounded_rectangle([int(w * 0.25), int(h * 0.92), int(w * 0.75), int(h * 0.95)],
                            radius=20, fill=(40, 40, 44))

    elif kind == "home_icons":
        for y in range(h):
            t = y / h
            c = (int(40 + 70 * t), int(110 + 40 * (1 - t)), int(190 + 30 * t))
            d.line([0, y, w, y], fill=c)
        cols = [((232, 80, 80), "Mail"), ((90, 200, 120), "Music"), ((250, 190, 60), "Maps"),
                ((90, 150, 250), "Files"), ((190, 120, 240), "Camera"), ((240, 120, 180), "Photos"),
                ((60, 190, 200), "Clock"), ((250, 140, 60), "Notes"), ((120, 200, 90), "Store"),
                ((200, 90, 90), "Bank"), ((100, 110, 200), "Chat"), ((220, 200, 70), "Weather")]
        f = font(int(w * 0.033))
        for i, (c, name) in enumerate(cols):
            x0 = int(w * (0.10 + 0.27 * (i % 3)))
            y0 = int(h * (0.10 + 0.135 * (i // 3)))
            s = int(w * 0.20)
            d.rounded_rectangle([x0, y0, x0 + s, y0 + s], radius=int(s * 0.26), fill=c)
            d.text((x0 + int(s * 0.18), y0 + s + 8), name, fill=(255, 255, 255), font=f)

    elif kind == "photo_wallpaper":
        for y in range(h):
            t = y / h
            c = (int(250 - 180 * t), int(150 + 60 * t), int(90 + 120 * t))
            d.line([0, y, w, y], fill=c)
        d.ellipse([int(w * 0.15), int(h * 0.15), int(w * 0.65), int(h * 0.45)], fill=(255, 220, 120))
        d.ellipse([int(w * 0.45), int(h * 0.55), int(w * 0.95), int(h * 0.85)], fill=(80, 130, 220))
        d.polygon([(0, h), (int(w * 0.55), int(h * 0.68)), (w, h)], fill=(40, 70, 90))

    else:
        d.rectangle([0, 0, w, h], fill=(230, 230, 230))
        d.text((int(w * 0.1), int(h * 0.1)), "Unknown", fill=(0, 0, 0), font=font(int(w * 0.08)))

    return img


def make_phone_face(kind: str, screen_w=1080, screen_h=1920, bezel=42, radius=88) -> np.ndarray:
    """返回 BGRA 手机正面（黑色机身 + 屏幕内容）。"""
    bw, bh = screen_w + 2 * bezel, screen_h + 2 * bezel
    img = Image.new("RGB", (bw, bh), (16, 16, 18))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=radius, fill=(14, 14, 16))
    d.rounded_rectangle([bezel - 6, bezel - 6, bw - bezel + 5, bh - bezel + 5], radius=int(radius * 0.72),
                        fill=(24, 24, 26))
    screen = render_screen(kind, screen_w, screen_h)
    img.paste(screen, (bezel, bezel))
    # 屏幕圆角遮罩：四角涂黑
    d2 = ImageDraw.Draw(img)
    for cx, cy in [(bezel + 34, bezel + 34), (bw - bezel - 34, bezel + 34),
                   (bezel + 34, bh - bezel - 34), (bw - bezel - 34, bh - bezel - 34)]:
        d2.ellipse([cx - 36, cy - 36, cx + 36, cy + 36], fill=(14, 14, 16))

    arr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGRA)
    arr[:, :, 3] = 255
    return arr


def make_desk(w=1600, h=1200, seed=0, bright: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.zeros((h, w, 3), dtype=np.float32)
    # 棕灰色桌面 + 轻微光照梯度
    base[:, :, 0] = 52 * bright + 16 * (yy / h)     # B
    base[:, :, 1] = 62 * bright + 16 * (yy / h)     # G
    base[:, :, 2] = 72 * bright + 20 * (yy / h)     # R
    # 木纹条纹
    stripes = 6.0 * np.sin(xx / 55.0 + 3.0 * np.sin(yy / 210.0))
    base += stripes[:, :, None] * 0.4
    # 暗角
    cx, cy = w / 2.0, h / 2.0
    r2 = ((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2
    base *= (1.0 - 0.30 * np.clip(r2, 0, 1))[:, :, None]
    noise = rng.normal(0, 4.0, (h, w, 1)).astype(np.float32)
    out = np.clip(base + noise, 0, 255).astype(np.uint8)
    return out


def place_phone(scene: np.ndarray, face_bgra: np.ndarray, dst_quad) -> np.ndarray:
    """把手机正面按 dst_quad（机身四角 TL,TR,BR,BL）透视贴到桌面场景上。"""
    h, w = face_bgra.shape[:2]
    src = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    dst = np.array(dst_quad, dtype=np.float32)
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(face_bgra, M, (scene.shape[1], scene.shape[0]),
                                 flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    alpha = (warped[:, :, 3:4].astype(np.float32) / 255.0)
    out = scene.astype(np.float32) * (1.0 - alpha) + warped[:, :, :3].astype(np.float32) * alpha
    # 合成后加一点整体模糊，模拟摄像头成像
    out = cv2.GaussianBlur(np.clip(out, 0, 255).astype(np.uint8), (5, 5), 1.1)
    return out


def phone_quad(center, screen_h_px, angle_deg, jitter, screen_w=1080, screen_h=1920, bezel=42):
    """生成机身四角（TL,TR,BR,BL）。jitter: 4 个角在旋转后的像素偏移 [(dx,dy),...]（TL,TR,BR,BL）。"""
    bw, bh = screen_w + 2 * bezel, screen_h + 2 * bezel
    s = screen_h_px / float(screen_h)
    w, h = bw * s, bh * s
    cx, cy = center
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    base = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    quad = []
    for (x, y), (jx, jy) in zip(base, jitter):
        rx = x * ca - y * sa
        ry = x * sa + y * ca
        quad.append([cx + rx + jx, cy + ry + jy])
    quad = np.array(quad, dtype=np.float32)
    # 真值：屏幕四角（去掉 bezel 的边框区域）→ 用同一单应性映射屏幕内四角
    src = np.array([[0, 0], [bw - 1, 0], [bw - 1, bh - 1], [0, bh - 1]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(src, quad)
    scr = np.array([[bezel, bezel], [bw - 1 - bezel, bezel],
                    [bw - 1 - bezel, bh - 1 - bezel], [bezel, bh - 1 - bezel]], dtype=np.float32).reshape(-1, 1, 2)
    gt = cv2.perspectiveTransform(scr, M).reshape(4, 2)
    return quad, gt


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    gt_all = {}
    rng = np.random.default_rng(20261229)

    def jitter(scale=0.0, seed=0):
        if scale <= 0:
            return [(0, 0)] * 4
        r = np.random.default_rng(seed)
        return [tuple(r.uniform(-scale, scale, 2)) for _ in range(4)]

    positives = [
        ("syn_01_white_page", "white_page", (960, 600), 880, 0.0, 0.0, 1.0, 920),
        ("syn_02_settings_light", "settings_light", (930, 610), 860, 1.5, 0.0, 1.0, 0),
        ("syn_03_settings_dark", "settings_dark", (960, 600), 860, -1.0, 0.0, 1.0, 0),
        ("syn_04_home_icons", "home_icons", (950, 600), 850, 0.5, 0.0, 1.05, 0),
        ("syn_05_photo_wallpaper", "photo_wallpaper", (960, 600), 850, -0.5, 0.0, 1.0, 0),
        ("syn_06_shift_left", "settings_light", (640, 600), 850, 0.0, 0.0, 1.0, 0),
        ("syn_07_shift_right", "home_icons", (1260, 610), 850, 0.0, 0.0, 1.0, 0),
        ("syn_08_rot_plus7", "settings_light", (960, 600), 850, 7.0, 0.0, 1.0, 0),
        ("syn_09_rot_minus6", "settings_dark", (960, 620), 850, -6.0, 0.0, 1.0, 0),
        ("syn_10_tilted", "home_icons", (980, 600), 830, 2.0, 26.0, 1.0, 3),
        ("syn_11_dark_minimal", "dark_minimal", (960, 600), 850, 1.0, 0.0, 0.95, 0),
        ("syn_12_landscape", "home_icons", (960, 600), 520, 0.0, 0.0, 1.0, 0),
    ]

    for (name, kind, center, screen_h_px, ang, jit_scale, bright, seed) in positives:
        if name == "syn_12_landscape":
            face = make_phone_face("home_icons", screen_w=1920, screen_h=1080)
            scene = make_desk(seed=41, bright=bright)
            quad, gt = phone_quad(center, screen_h_px, ang, jitter(jit_scale, seed),
                                  screen_w=1920, screen_h=1080)
        else:
            face = make_phone_face(kind)
            scene = make_desk(seed=zlib.crc32(name.encode("utf-8")) % 1000, bright=bright)
            quad, gt = phone_quad(center, screen_h_px, ang, jitter(jit_scale, seed))

        img = place_phone(scene, face, quad)
        noise = rng.normal(0, 2.2, img.shape).astype(np.float32)
        img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
        cv2.imwrite(str(OUT_DIR / (name + ".png")), img, [cv2.IMWRITE_PNG_COMPRESSION, 3])
        gt_all[name + ".png"] = {"corners": [[float(x), float(y)] for x, y in gt], "positive": True}

    # ---- 负样本 ----
    cv2.imwrite(str(OUT_DIR / "neg_01_empty_desk.png"), make_desk(seed=7),
                [cv2.IMWRITE_PNG_COMPRESSION, 3])
    gt_all["neg_01_empty_desk.png"] = {"corners": None, "positive": False}

    # 手机息屏
    face = make_phone_face("dark_minimal")
    face[:, :, :3] = 12   # 屏幕全黑
    face[42:-42, 42:-42, :3] = 8
    scene = make_desk(seed=8)
    quad, _ = phone_quad((960, 600), 850, 0.0, [(0, 0)] * 4)
    cv2.imwrite(str(OUT_DIR / "neg_02_phone_offscreen.png"), place_phone(scene, face, quad),
                [cv2.IMWRITE_PNG_COMPRESSION, 3])
    gt_all["neg_02_phone_offscreen.png"] = {"corners": None, "positive": False}

    # 白纸（A4 比例 1.414，不应被当成手机屏幕）
    scene = make_desk(seed=9)
    paper = np.full((1400, 990, 3), 245, dtype=np.uint8)
    src = np.array([[0, 0], [989, 0], [989, 1399], [0, 1399]], dtype=np.float32)
    dst = np.array([[630, 130], [1050, 150], [1010, 1080], [600, 1060]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(paper, M, (1600, 1200))
    mask = cv2.warpPerspective(np.full((1400, 990), 255, np.uint8), M, (1600, 1200))
    out = scene.copy()
    out[mask > 0] = warped[mask > 0]
    cv2.imwrite(str(OUT_DIR / "neg_03_white_paper.png"),
                cv2.GaussianBlur(out, (5, 5), 1.1), [cv2.IMWRITE_PNG_COMPRESSION, 3])
    gt_all["neg_03_white_paper.png"] = {"corners": None, "positive": False}

    with open(OUT_DIR / "_gt.json", "w", encoding="utf-8") as f:
        json.dump(gt_all, f, ensure_ascii=False, indent=1)
    print("synthetic set written to", OUT_DIR, "count =", len(gt_all))


if __name__ == "__main__":
    main()
