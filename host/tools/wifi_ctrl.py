# -*- coding: utf-8 -*-
"""手机热点/电脑 Wi-Fi 只读状态工具（NET-01 起禁止自动切换电脑 Wi-Fi）。

NET-01 规则：
- 电脑必须始终保持原有互联网连接（Codex 通过云端模型工作）；
- 开发板改为 STA 主模式，电脑与开发板处于同一个局域网；
- 本文件只保留“读当前 SSID”的只读查询；任何自动连接/切换调用都会直接报错。

不保存密码、不写日志。
"""

from __future__ import annotations

import subprocess
import time


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "mbcs", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _run(args: list) -> str:
    try:
        p = subprocess.run(args, capture_output=True)
    except Exception as exc:  # netsh 不可用
        return f"[error] {exc}"
    return _decode(p.stdout or b"") + _decode(p.stderr or b"")


def current_ssid() -> str:
    """只读：返回 WLAN 接口当前连着的 SSID；未连接返回空字符串。"""
    out = _run(["netsh", "wlan", "show", "interfaces"])
    for line in out.splitlines():
        s = line.strip()
        up = s.upper()
        if up.startswith("SSID") and ":" in s and not up.startswith("BSSID"):
            return s.split(":", 1)[1].strip()
    return ""


def connect(profile: str, ssid: str | None = None) -> None:  # noqa: ARG001
    """已禁用：NET-01 起禁止自动切换电脑 Wi-Fi（切换会让电脑断网、Codex 掉线）。"""
    raise RuntimeError("禁止自动切换电脑 Wi-Fi：NET-01 起电脑保持家里 Wi-Fi，"
                       "请用开发板局域网 IP 或 http://phonebot.local 访问")


def wait_for(ssid: str, timeout: float = 30.0, interval: float = 1.0) -> bool:
    """只读等待：检查当前 SSID 是否等于给定值（不发起任何连接）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if current_ssid() == ssid:
            return True
        time.sleep(interval)
    return current_ssid() == ssid
