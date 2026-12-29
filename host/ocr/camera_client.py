# -*- coding: utf-8 -*-
"""PhoneBot S03-C / NET-01：开发板图像客户端（只读 HTTP，不切换电脑 Wi-Fi）。

地址解析顺序：手动 URL -> mDNS(phonebot.local + 广播 A 记录) -> 上次成功地址。
旧 AP 固件通过手动地址兼容；访问码只从构造参数或环境变量 PHONEBOT_TOKEN 读取，
不会写入状态文件或日志。
"""
from __future__ import annotations

import os
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

from .pipeline import decode_image_bytes
from host.network.device import (
    STATUS_PATH, TOKEN_HEADER, DeviceFinder, DeviceDiscoveryError,
    normalize_base_url, open_direct, probe_status,
)

PREVIEW_PATH = "/capture"
STILL_PATH = "/still"
EXPECTED_SIZE = {"preview": (800, 600), "still": (1600, 1200)}
USER_AGENT = "PhoneBot-Host-NET01/1.0"


@dataclass
class CameraState:
    total_requests: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    had_success: bool = False
    reconnects: int = 0
    possible_reboots: int = 0
    confirmed_reboots: int = 0
    last_boot_id: int = 0
    last_base_url: str = ""
    last_discovery: str = ""
    last_success_ts: Optional[float] = None
    last_error_ts: Optional[float] = None
    last_error: str = ""
    last_note: str = ""

    def to_json(self) -> dict:
        return {
            "total_requests": self.total_requests,
            "successes": self.successes,
            "failures": self.failures,
            "consecutive_failures": self.consecutive_failures,
            "reconnects": self.reconnects,
            "possible_reboots": self.possible_reboots,
            "confirmed_reboots": self.confirmed_reboots,
            "last_boot_id": self.last_boot_id,
            "last_base_url": self.last_base_url,
            "last_discovery": self.last_discovery,
            "last_success_ts": self.last_success_ts,
            "last_error_ts": self.last_error_ts,
            "last_error": self.last_error,
            "last_note": self.last_note,
            "reboot_detection": "status_boot_id_when_available; possible_reboots_is_heuristic_only",
        }


@dataclass
class CameraCapture:
    ok: bool
    endpoint: str
    image: object = None
    width: Optional[int] = None
    height: Optional[int] = None
    bytes: int = 0
    elapsed_ms: float = 0.0
    error_code: str = ""
    error_text: str = ""
    warning: str = ""
    fetched_at: float = 0.0
    state: dict = field(default_factory=dict)
    raw: bytes = b""

    def to_json(self) -> dict:
        return {
            "ok": bool(self.ok),
            "endpoint": self.endpoint,
            "width": self.width,
            "height": self.height,
            "bytes": self.bytes,
            "elapsed_ms": round(float(self.elapsed_ms), 2),
            "error_code": self.error_code,
            "error_text": self.error_text,
            "warning": self.warning,
            "fetched_at": self.fetched_at,
            "state": self.state,
        }


@dataclass
class CameraStatus:
    ok: bool
    base_url: str
    status: dict = field(default_factory=dict)
    error_code: str = ""
    error_text: str = ""
    elapsed_ms: float = 0.0

    def to_json(self) -> dict:
        return {
            "ok": bool(self.ok),
            "base_url": self.base_url,
            "status": dict(self.status),
            "error_code": self.error_code,
            "error_text": self.error_text,
            "elapsed_ms": round(float(self.elapsed_ms), 2),
        }


class StatusNotAvailable(RuntimeError):
    pass


def _classify_error(exc: Exception) -> tuple:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 401:
            return ("AUTH_REQUIRED",
                    "需要访问码：在电脑串口控制台输入 phonebot-token 查看访问码，并设置环境变量 PHONEBOT_TOKEN")
        if exc.code == 403:
            return ("FORBIDDEN", "开发板拒绝访问：该接口只允许特定局域网客户端")
        return ("HTTP_ERROR", f"开发板返回 HTTP {exc.code}")
    if isinstance(exc, StatusNotAvailable):
        return ("STATUS_INVALID", "开发板 /status 返回内容无效")
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return ("TIMEOUT", "请求超时：确认电脑与开发板在同一局域网且信号稳定")
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", exc)
        rs = str(reason).lower()
        if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in rs:
            return ("TIMEOUT", "请求超时：确认电脑与开发板在同一局域网且信号稳定")
        if isinstance(reason, ConnectionRefusedError) or "refused" in rs:
            return ("CONNECTION_REFUSED", "连接被拒绝：开发板 HTTP 服务可能未启动，或地址/端口不对")
        if "route" in rs or "unreachable" in rs or "network" in rs:
            return ("NETWORK_UNREACHABLE",
                    "网络不可达：确认电脑仍连着家里 Wi-Fi，且电脑与开发板在同一局域网")
        return ("NETWORK_ERROR", f"网络请求失败：{reason}")
    return ("REQUEST_ERROR", f"取图失败：{exc!r}")


NETWORK_ERROR_CODES = ("TIMEOUT", "CONNECTION_REFUSED", "NETWORK_UNREACHABLE", "NETWORK_ERROR")


class CameraClient:
    """低频按需取图客户端；不写磁盘凭据、不切换 Wi-Fi；网络失败会自动重新发现设备。"""

    def __init__(self, base_url: Optional[str] = None, timeout: float = 6.0,
                 token: Optional[str] = None, state_path=None,
                 finder: Optional[DeviceFinder] = None, auto_discover: bool = True,
                 failover: bool = False):
        """failover=True：手动 base_url 仍为第一优先级，但网络失败后允许重新发现
        （同一个手动地址 -> mDNS -> 上次成功地址）。默认 False：手动地址固定不动，
        方便离线测试/脚本明确指定单个地址。"""
        self.timeout = float(timeout)
        self.token = (token if token is not None else os.environ.get("PHONEBOT_TOKEN", "")).strip()
        self.state_path = state_path
        self.auto_discover = bool(auto_discover or finder is not None)
        self.failover = bool(failover)
        self._explicit_base = bool(base_url)
        self._manual_url = normalize_base_url(base_url) if base_url else ""
        self.base_url = self._manual_url
        if finder is not None:
            if self.token:
                finder.token = self.token
            self._finder = finder
            self.failover = True
        elif self.auto_discover and (not self._explicit_base or self.failover):
            self._finder = DeviceFinder(state_path=state_path,
                                        timeout=min(max(self.timeout, 0.5), 3.0),
                                        token=self.token or None)
        else:
            self._finder = None
        self.state = CameraState(last_base_url=self.base_url)
        self.last_status = {}

    def _url(self, path: str) -> str:
        return (self.base_url or "") + path

    def _headers(self) -> dict:
        h = {"Cache-Control": "no-store", "Connection": "close", "User-Agent": USER_AGENT}
        if self.token:
            h[TOKEN_HEADER] = self.token
        return h

    def _can_rediscover(self) -> bool:
        return bool(self.auto_discover and self._finder is not None)

    def _manual_hint(self) -> Optional[str]:
        return self._manual_url or None

    def _apply_discovery(self, res) -> bool:
        if not getattr(res, "ok", False):
            self.state.last_discovery = (getattr(res, "error", "") or "discovery failed")[:200]
            return False
        self.base_url = normalize_base_url(res.base_url)
        self.state.last_base_url = self.base_url
        self.state.last_discovery = str(getattr(res, "source", ""))
        st = getattr(res, "status", None)
        if isinstance(st, dict) and st:
            self.last_status = dict(st)
            self._observe_boot_id(st)
        return True

    def _ensure_base(self) -> bool:
        if self.base_url:
            return True
        if not self._can_rediscover():
            return False
        return self._apply_discovery(self._finder.discover(manual_url=self._manual_hint()))

    def _rediscover(self) -> bool:
        """网络异常后重新发现：手动地址（若有）仍最优先，其次 mDNS、上次成功地址。"""
        if not self._can_rediscover():
            return False
        return self._apply_discovery(self._finder.discover(manual_url=self._manual_hint()))

    def _observe_boot_id(self, st: dict) -> None:
        try:
            boot = int(st.get("boot_id", 0) or 0)
        except (TypeError, ValueError):
            return
        if boot <= 0:
            return
        if self.state.last_boot_id and boot != self.state.last_boot_id:
            self.state.confirmed_reboots += 1
            self.state.last_note = "检测到开发板启动编号 boot_id 已变化（确认发生过重启）"
        self.state.last_boot_id = boot

    def status(self, timeout: Optional[float] = None) -> CameraStatus:
        """读取 /status（公开、非敏感）。网络异常时自动重新发现并重试一次。"""
        if not self._ensure_base():
            return CameraStatus(False, "", error_code="NO_DEVICE",
                                error_text="没有发现 PhoneBot 设备：请确认电脑和开发板在同一个局域网")
        t0 = time.perf_counter()
        retried = False
        while True:
            try:
                st = probe_status(self.base_url, timeout=self.timeout if timeout is None else timeout)
                if st is None:
                    raise StatusNotAvailable()
                elapsed = (time.perf_counter() - t0) * 1000.0
                self.last_status = dict(st)
                self._observe_boot_id(st)
                return CameraStatus(True, self.base_url, status=dict(st), elapsed_ms=elapsed)
            except Exception as exc:  # noqa: BLE001
                elapsed = (time.perf_counter() - t0) * 1000.0
                code, text = _classify_error(exc)
                if not retried and code in NETWORK_ERROR_CODES and self._can_rediscover():
                    retried = True
                    if self._rediscover():
                        continue
                return CameraStatus(False, self.base_url, error_code=code,
                                    error_text=text, elapsed_ms=elapsed)

    def fetch_status(self, timeout: Optional[float] = None) -> CameraStatus:
        return self.status(timeout=timeout)

    def fetch(self, endpoint: str = "still", timeout: Optional[float] = None) -> CameraCapture:
        path = STILL_PATH if endpoint in ("still", "original") else PREVIEW_PATH
        kind = "still" if path == STILL_PATH else "preview"
        self.state.total_requests += 1
        t0 = time.perf_counter()
        if not self._ensure_base():
            elapsed = (time.perf_counter() - t0) * 1000.0
            text = "没有发现 PhoneBot 设备：请确认电脑和开发板在同一个局域网"
            self._on_failure("NO_DEVICE", text)
            return CameraCapture(False, "", elapsed_ms=elapsed, error_code="NO_DEVICE",
                                 error_text=text, fetched_at=time.time(), state=self.state.to_json())
        retried = False
        while True:
            url = self._url(path)
            try:
                req = urllib.request.Request(url, headers=self._headers())
                with open_direct(req, timeout=self.timeout if timeout is None else timeout) as resp:
                    status = getattr(resp, "status", 200)
                    if status != 200:
                        raise RuntimeError(f"HTTP {status}")
                    data = resp.read()
                elapsed = (time.perf_counter() - t0) * 1000.0
                if not data:
                    raise RuntimeError("empty response")
                img = decode_image_bytes(data)
                if img is None:
                    self._on_failure("INVALID_IMAGE", "返回内容不是有效图片")
                    return CameraCapture(False, url, bytes=len(data), elapsed_ms=elapsed,
                                         error_code="INVALID_IMAGE", error_text="返回内容不是有效图片",
                                         fetched_at=time.time(), state=self.state.to_json())
                h, w = img.shape[:2]
                warning = ""
                exp = EXPECTED_SIZE[kind]
                if (w, h) != exp:
                    warning = f"实际尺寸 {w}x{h} 与当前 eye_wifi 预期 {exp[0]}x{exp[1]} 不同（未判失败）"
                self._on_success()
                return CameraCapture(True, url, image=img, width=int(w), height=int(h),
                                     bytes=len(data), elapsed_ms=elapsed, warning=warning,
                                     fetched_at=time.time(), state=self.state.to_json(), raw=data)
            except Exception as exc:  # noqa: BLE001
                elapsed = (time.perf_counter() - t0) * 1000.0
                code, text = _classify_error(exc)
                if not retried and code in NETWORK_ERROR_CODES and self._can_rediscover():
                    retried = True
                    if self._rediscover():
                        continue
                self._on_failure(code, text)
                return CameraCapture(False, url, elapsed_ms=elapsed, error_code=code,
                                     error_text=text, fetched_at=time.time(), state=self.state.to_json())

    def fetch_preview(self, timeout: Optional[float] = None) -> CameraCapture:
        return self.fetch("preview", timeout=timeout)

    def fetch_still(self, timeout: Optional[float] = None) -> CameraCapture:
        return self.fetch("still", timeout=timeout)

    def _on_success(self) -> None:
        self.state.successes += 1
        self.state.last_base_url = self.base_url
        if self.state.had_success and self.state.consecutive_failures > 0:
            self.state.reconnects += 1
            if self.state.consecutive_failures >= 3:
                self.state.possible_reboots += 1
                self.state.last_note = ("连接中断后恢复，疑似开发板重启或网络抖动"
                                        "（没有 /status boot_id 证据时只能标为疑似）")
            else:
                self.state.last_note = "连接短暂中断后恢复（未确认是否重启）"
        elif self.state.consecutive_failures == 0:
            self.state.last_note = "连接正常"
        self.state.consecutive_failures = 0
        self.state.had_success = True
        self.state.last_success_ts = time.time()
        self.state.last_error = ""

    def _on_failure(self, code: str, text: str) -> None:
        self.state.failures += 1
        self.state.consecutive_failures += 1
        self.state.last_error_ts = time.time()
        self.state.last_error = f"{code}: {text}"
        if self.state.had_success and self.state.consecutive_failures >= 3:
            self.state.last_note = "连续取图失败：可能已断网、离开同一局域网或开发板异常重启"
        else:
            self.state.last_note = "取图失败"

    def reset_state(self) -> None:
        self.state = CameraState(last_base_url=self.base_url)
