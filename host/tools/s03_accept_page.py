# -*- coding: utf-8 -*-
"""PhoneBot S03 验收测试页生成器 + 手机同局域网访问小服务（仅本机使用）。

生成 1080x1920 的“手机界面测试页”图片（浅色 / 深色 / 小字体三种），页面是一列
等距的整行卡片，每张卡片就是该行的“可点击区域”，方便人工在矫正图上确认点击区域。

  .venv\\Scripts\\python.exe -m host.tools.s03_accept_page generate
  .venv\\Scripts\\python.exe -m host.tools.s03_accept_page serve --port 8765

serve 只监听本机局域网（0.0.0.0），给同一 Wi-Fi 下的手机浏览器打开验收页用；
不联网、不上传、不写入账号信息。生成物在 data\\s03\\acceptance_page\\（仅本地）。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import mimetypes
import socket
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data" / "s03" / "acceptance_page"

PAGE_W, PAGE_H = 1080, 1920

# 9 行：前 7 个是互不相同的目标（覆盖 3 个以上中文目标），最后两行故意同名（“相册”）
# 用于验收要求里的“同名目标重复”专项测试；页面里没有“计算器”用于“目标不存在”专项测试。
ROWS = ["蓝牙", "无线局域网", "显示与亮度", "声音与振动", "电池", "存储", "个人热点", "相册", "相册"]

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]


@dataclass(frozen=True)
class PageStyle:
    key: str
    title: str
    bg: tuple
    card: tuple
    card_outline: Optional[tuple]
    text: tuple
    accent: tuple
    title_color: tuple
    font_px: int
    card_h: int
    gap: int
    top: int
    margin_x: int = 70
    radius: int = 28
    file: str = ""


def _styles() -> dict:
    return {
        "light": PageStyle(
            key="light", title="PhoneBot S03 测试页（浅色）",
            bg=(244, 246, 250), card=(30, 108, 212), card_outline=None,
            text=(255, 255, 255), accent=(150, 200, 255), title_color=(36, 46, 60),
            font_px=58, card_h=140, gap=18, top=420, file="page_light.png"),
        "dark": PageStyle(
            key="dark", title="PhoneBot S03 测试页（深色）",
            bg=(10, 13, 18), card=(30, 40, 54), card_outline=(62, 84, 112),
            text=(232, 238, 247), accent=(64, 140, 255), title_color=(190, 200, 214),
            font_px=58, card_h=140, gap=18, top=420, file="page_dark.png"),
        "small": PageStyle(
            key="small", title="PhoneBot S03 测试页（小字体）",
            bg=(244, 246, 250), card=(30, 108, 212), card_outline=None,
            text=(255, 255, 255), accent=(150, 200, 255), title_color=(36, 46, 60),
            font_px=42, card_h=104, gap=18, top=420, file="page_small.png"),
    }


def _font(px: int) -> ImageFont.FreeTypeFont:
    for cand in FONT_CANDIDATES:
        p = Path(cand)
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), px)
            except Exception:
                continue
    raise RuntimeError("找不到可用的中文字体，无法生成测试页")


def layout_for(style: PageStyle) -> dict:
    """返回该样式下每一行的卡片矩形（页面像素坐标 [x0,y0,x1,y1] 与 0~1 归一化坐标）。"""
    rows = []
    y = style.top
    x0, x1 = style.margin_x, PAGE_W - style.margin_x
    for i, label in enumerate(ROWS):
        card = [x0, y, x1, y + style.card_h]
        rows.append({
            "index": i,
            "label": label,
            "card_px": card,
            "card_norm": [round(card[0] / PAGE_W, 4), round(card[1] / PAGE_H, 4),
                          round(card[2] / PAGE_W, 4), round(card[3] / PAGE_H, 4)],
        })
        y += style.card_h + style.gap
    return {
        "key": style.key, "file": style.file, "title": style.title,
        "size": [PAGE_W, PAGE_H], "font_px": style.font_px,
        "card_h": style.card_h, "gap": style.gap, "rows": rows,
    }


def render_page(style: PageStyle) -> Image.Image:
    img = Image.new("RGB", (PAGE_W, PAGE_H), style.bg)
    d = ImageDraw.Draw(img)
    # 标题：只是页面抬头，不作为任何验收查询的目标
    d.text((style.margin_x, 120), style.title, fill=style.title_color,
           font=_font(44 if style.key != "small" else 40))
    lay = layout_for(style)
    f = _font(style.font_px)
    for row in lay["rows"]:
        x0, y0, x1, y1 = row["card_px"]
        d.rounded_rectangle([x0, y0, x1, y1], radius=style.radius, fill=style.card,
                            outline=style.card_outline, width=2 if style.card_outline else 0)
        # 左侧一个圆角小方块当“图标占位”，文字从它右边开始（左对齐成一列）
        sq = style.card_h - 44
        ax0 = x0 + 30
        ay0 = y0 + (style.card_h - sq) // 2
        d.rounded_rectangle([ax0, ay0, ax0 + sq, ay0 + sq], radius=sq // 4, fill=style.accent)
        d.text((ax0 + sq + 36, y0 + style.card_h // 2), row["label"], fill=style.text,
               font=f, anchor="lm")
    return img


def generate_all(out_dir: Path = DEFAULT_OUT, overwrite: bool = False) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    styles = _styles()
    meta = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "size": [PAGE_W, PAGE_H],
        "rows": list(ROWS),
        "note": "测试页只用于本机实拍验收；不上传 GitHub。card_px 是页面像素坐标的整行卡片区域，"
                "手机实际显示可能有缩放/黑边，正式判定以人工在矫正图上确认的区域为准。",
        "pages": {},
    }
    for key, st in styles.items():
        png = out_dir / st.file
        if png.exists() and not overwrite:
            meta["pages"][key] = layout_for(st)
            continue
        img = render_page(st)
        img.save(png, format="PNG", optimize=True)
        meta["pages"][key] = layout_for(st)
    (out_dir / "page_layout.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


# ---------------------------------------------------------------------------
# 手机访问（同一 Wi-Fi 下的小网页）
# ---------------------------------------------------------------------------

def lan_ips() -> list:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))      # UDP connect 只选路由网卡，不真的发包
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(ips)


INDEX_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhoneBot S03 验收测试页</title>
<style>
body{margin:0;padding:28px 22px;background:#0f1115;color:#e8ecf3;
     font-family:"Microsoft YaHei","Segoe UI",Arial,sans-serif}
h1{font-size:24px;margin:0 0 10px}
p{color:#98a3b3;font-size:15px;line-height:1.7;margin:6px 0 18px}
a.btn{display:block;margin:14px 0;padding:18px 20px;border-radius:14px;text-align:center;
       font-size:20px;text-decoration:none;color:#fff;background:#1d4f86;border:1px solid #2e74bd}
a.btn.dark{background:#20262f;border-color:#3a4556}
a.btn.small{background:#1f6b45;border-color:#2f9a66}
.tip{font-size:13px;color:#7f8a9b;margin-top:22px}
</style></head><body>
<h1>PhoneBot S03 验收测试页</h1>
<p>点下面任意一页，手机会全屏显示测试页；屏幕保持常亮，不要锁屏。<br>
页面只用于摄像头实拍验收，不需要联网。</p>
<a class="btn" href="/page/light">打开：浅色测试页</a>
<a class="btn dark" href="/page/dark">打开：深色测试页</a>
<a class="btn small" href="/page/small">打开：小字体测试页</a>
<p class="tip">打开后：把手机平放/斜放在摄像头下面；电脑端会拍 1600x1200 高清原图。<br>
返回本页可切换其它测试页（浏览器返回键）。</p>
</body></html>"""

PAGE_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, user-scalable=no">
<title>PhoneBot S03 {title}</title>
<style>
html,body{{margin:0;padding:0;background:#000;height:100%;overflow:hidden}}
img{{display:block;width:100vw;height:100vh;object-fit:contain;background:#000}}
</style></head><body><img src="/image/{key}.png" alt="{title}"></body></html>"""


def make_handler(out_dir: Path, styles: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):   # 控制台只打一行简讯
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path.startswith("/page/"):
                key = path[len("/page/"):].strip("/")
                if key in styles:
                    html = PAGE_HTML.format(title=styles[key].title, key=key)
                    self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                    return
            if path.startswith("/image/"):
                key = path[len("/image/"):].rsplit(".", 1)[0]
                if key in styles:
                    f = out_dir / styles[key].file
                    if f.is_file():
                        self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "image/png")
                        return
            self._send(404, b"not found", "text/plain; charset=utf-8")
            print("[访问]", path, "-> 404")

    return Handler


def serve(out_dir: Path = DEFAULT_OUT, port: int = 8765) -> None:
    out_dir = Path(out_dir)
    if not (out_dir / "page_layout.json").exists():
        generate_all(out_dir)
    styles = _styles()
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(out_dir, styles))
    srv.daemon_threads = True
    ips = lan_ips()
    print("=" * 74)
    print(" PhoneBot S03 验收页小服务已启动（只在本机局域网，不联网）")
    print(" 手机和电脑要连同一个 Wi-Fi，然后用手机浏览器打开下面地址：")
    if ips:
        for ip in ips:
            print(f"    http://{ip}:{port}/")
    else:
        print("    （没查到局域网 IP，请确认电脑已连 Wi-Fi）")
    print(" 打不开时：1) 确认手机没开流量且连着同一个 Wi-Fi；2) Windows 防火墙弹窗点“允许”。")
    print(" 停止服务：在这个窗口按 Ctrl+C，或直接关闭窗口。")
    print("=" * 74)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        print("验收页服务已停止。")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PhoneBot S03 验收测试页生成 / 手机访问服务")
    sub = ap.add_subparsers(dest="cmd")
    g = sub.add_parser("generate", help="生成测试页 PNG 与布局 JSON")
    g.add_argument("--out", default=str(DEFAULT_OUT))
    g.add_argument("--overwrite", action="store_true")
    s = sub.add_parser("serve", help="启动局域网小服务给手机浏览器打开")
    s.add_argument("--out", default=str(DEFAULT_OUT))
    s.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    if args.cmd == "serve":
        serve(Path(args.out), args.port)
        return 0
    meta = generate_all(Path(getattr(args, "out", str(DEFAULT_OUT))),
                        overwrite=getattr(args, "overwrite", False))
    print("已生成验收测试页:", Path(getattr(args, "out", str(DEFAULT_OUT))))
    for k, pg in meta["pages"].items():
        print(f"  {k}: {pg['file']}  行数={len(pg['rows'])}  字体={pg['font_px']}px")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
