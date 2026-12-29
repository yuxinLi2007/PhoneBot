# -*- coding: utf-8 -*-
"""PhoneBot NET-01 局域网设备发现与在线状态工具。

设计约束：
- 不切换电脑 Wi-Fi，不执行任何网络配置命令；
- 不在源码写死旧 AP 地址；旧 AP 固件通过手动地址兼容；
- 只保存上次成功连接的 URL 和时间，绝不保存访问码、Wi-Fi 密码或串口日志；
- 优先 mDNS（phonebot.local），并支持广播查询 A 记录；失败时回退保存地址或手动地址。
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_PATH = ROOT / "data" / "network" / "device.json"
MDNS_HOSTNAME = "phonebot.local"
MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
STATUS_PATH = "/status"
LEGACY_PROBE_PATH = "/capture"
DEFAULT_TIMEOUT = 3.0
MAX_STATUS_BYTES = 64 * 1024
TOKEN_HEADER = "X-PhoneBot-Token"
USER_AGENT = "PhoneBot-Host-NET01/1.0"


class DeviceDiscoveryError(RuntimeError):
    """无法发现或连接 PhoneBot 设备。"""


@dataclass
class ProbeResult:
    ok: bool
    base_url: str
    status: dict = field(default_factory=dict)
    legacy: bool = False
    error: str = ""
    elapsed_ms: float = 0.0


@dataclass
class SavedDevice:
    url: str
    legacy: bool = False
    saved_at: str = ""


@dataclass
class DiscoveryAttempt:
    url: str
    source: str
    ok: bool
    error: str = ""
    elapsed_ms: float = 0.0


@dataclass
class DiscoveryResult:
    ok: bool
    base_url: str = ""
    source: str = ""
    status: dict = field(default_factory=dict)
    legacy: bool = False
    attempts: list = field(default_factory=list)
    error: str = ""

    def to_json(self) -> dict:
        return {
            "ok": bool(self.ok),
            "base_url": self.base_url,
            "source": self.source,
            "legacy": bool(self.legacy),
            "status": dict(self.status),
            "attempts": [a.__dict__ for a in self.attempts],
            "error": self.error,
        }


def normalize_base_url(url: str) -> str:
    """把用户输入规范成 http(s)://host[:port]；拒绝带账号密码、查询串或片段的地址。"""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("设备地址为空")
    if "://" not in raw:
        raw = "http://" + raw
    p = urllib.parse.urlsplit(raw)
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise ValueError("设备地址必须类似 http://局域网IP")
    if p.username or p.password:
        raise ValueError("设备地址不能包含用户名或密码")
    if p.query or p.fragment:
        raise ValueError("设备地址不能包含查询参数或片段")
    netloc = p.hostname
    if ":" in netloc and not netloc.startswith("["):
        netloc = "[" + netloc + "]"
    if p.port:
        netloc = f"{netloc}:{p.port}"
    path = p.path.rstrip("/")
    return f"{p.scheme.lower()}://{netloc}{path}"


def _state_path(path: Optional[Path | str]) -> Optional[Path]:
    if path is None:
        env = os.environ.get("PHONEBOT_DEVICE_STATE", "").strip()
        return Path(env) if env else DEFAULT_STATE_PATH
    return Path(path)


def load_saved_device(path: Optional[Path | str] = None) -> Optional[SavedDevice]:
    p = _state_path(path)
    if p is None or not p.is_file():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(obj, dict):
            return None
        url = normalize_base_url(obj.get("url", ""))
        legacy = bool(obj.get("legacy", False))
        return SavedDevice(url=url, legacy=legacy, saved_at=str(obj.get("saved_at", "")))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def save_saved_device(base_url: str, legacy: bool = False,
                      path: Optional[Path | str] = None,
                      saved_at: Optional[str] = None) -> Path:
    p = _state_path(path)
    if p is None:
        raise ValueError("未配置设备状态文件路径")
    url = normalize_base_url(base_url)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "phonebot.device.v1",
        "url": url,
        "legacy": bool(legacy),
        "saved_at": saved_at or time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8", newline="\n")
    os.replace(tmp, p)
    return p


def clear_saved_device(path: Optional[Path | str] = None) -> bool:
    p = _state_path(path)
    if p is None or not p.exists():
        return False
    try:
        p.unlink()
        return True
    except OSError:
        return False


def _request_headers(token: Optional[str] = None, accept: str = "application/json") -> dict:
    h = {"User-Agent": USER_AGENT, "Accept": accept, "Cache-Control": "no-store",
         "Connection": "close"}
    if token:
        h[TOKEN_HEADER] = str(token)
    return h


def open_direct(req: urllib.request.Request, timeout: float = DEFAULT_TIMEOUT):
    """请求本机/局域网设备时绕过系统代理。

    Windows 上 CC Switch 等工具可能设置了全局 HTTP 代理；若局域网设备地址
    不在 ProxyOverride 中，urllib 会把 http://<开发板IP>/... 交给代理，造成
    每次请求数秒延迟甚至超时。PhoneBot 设备只可能位于本地局域网，因此这里
    显式禁用代理，不影响电脑访问互联网时使用的系统代理。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=float(timeout))


def probe_status(base_url: str, timeout: float = DEFAULT_TIMEOUT) -> Optional[dict]:
    """读取公开的 /status；只接受设备名为 PhoneBot 的 JSON，不返回任何凭据。"""
    url = normalize_base_url(base_url) + STATUS_PATH
    req = urllib.request.Request(url, headers=_request_headers())
    with open_direct(req, timeout=float(timeout)) as resp:
        if getattr(resp, "status", 200) != 200:
            return None
        data = resp.read(MAX_STATUS_BYTES + 1)
    if not data or len(data) > MAX_STATUS_BYTES:
        return None
    obj = json.loads(data.decode("utf-8"))
    if not isinstance(obj, dict):
        return None
    if str(obj.get("device", "")).strip().lower() != "phonebot":
        return None
    return obj


def probe_legacy_camera(base_url: str, timeout: float = DEFAULT_TIMEOUT,
                        token: Optional[str] = None) -> bool:
    """兼容旧 AP 固件：它没有 /status，但 /capture 可直接返回 JPEG。"""
    url = normalize_base_url(base_url) + LEGACY_PROBE_PATH
    req = urllib.request.Request(url, headers=_request_headers(token, "image/jpeg"))
    with open_direct(req, timeout=float(timeout)) as resp:
        if getattr(resp, "status", 200) != 200:
            return False
        first = resp.read(4)
    return first.startswith(b"\xff\xd8")


def probe_device(base_url: str, timeout: float = DEFAULT_TIMEOUT,
                 accept_legacy: bool = False, token: Optional[str] = None) -> ProbeResult:
    t0 = time.perf_counter()
    try:
        status = probe_status(base_url, timeout=timeout)
        elapsed = (time.perf_counter() - t0) * 1000.0
        if status is not None:
            return ProbeResult(True, normalize_base_url(base_url), status=status, elapsed_ms=elapsed)
    except Exception as exc:  # noqa: BLE001
        first_error = f"{type(exc).__name__}: {exc}"
    else:
        first_error = "status device is not PhoneBot"
    if accept_legacy:
        try:
            if probe_legacy_camera(base_url, timeout=timeout, token=token):
                elapsed = (time.perf_counter() - t0) * 1000.0
                return ProbeResult(True, normalize_base_url(base_url), legacy=True,
                                   status={"device": "PhoneBot", "firmware": "legacy-ap",
                                           "network_mode": "ap", "legacy": True},
                                   elapsed_ms=elapsed)
            first_error += "; legacy /capture is not a JPEG"
        except Exception as exc:  # noqa: BLE001
            first_error += f"; legacy: {type(exc).__name__}: {exc}"
    elapsed = (time.perf_counter() - t0) * 1000.0
    return ProbeResult(False, normalize_base_url(base_url), error=first_error, elapsed_ms=elapsed)


def build_mdns_query(hostname: str = MDNS_HOSTNAME) -> bytes:
    """构造一个要求单播应答的 mDNS A 记录查询（不依赖第三方包）。"""
    labels = [x for x in hostname.rstrip(".").split(".") if x]
    if not labels:
        raise ValueError("mDNS 主机名为空")
    qname = b"".join(bytes([len(x)]) + x.encode("ascii") for x in labels) + b"\x00"
    header = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
    # QTYPE=A(1)；QCLASS=IN|QU(0x8001)，请应答方直接单播回本机。
    return header + qname + struct.pack("!HH", 1, 0x8001)


def _read_dns_name(data: bytes, offset: int) -> tuple[str, int]:
    labels = []
    end = offset
    jumped = False
    hops = 0
    n = len(data)
    while True:
        if offset >= n:
            raise ValueError("DNS name truncated")
        length = data[offset]
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= n:
                raise ValueError("DNS pointer truncated")
            if not jumped:
                end = offset + 2
                jumped = True
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            hops += 1
            if hops > 32:
                raise ValueError("DNS pointer loop")
        elif length == 0:
            if not jumped:
                end = offset + 1
            break
        elif length & 0xC0:
            raise ValueError("unsupported DNS label type")
        else:
            offset += 1
            if offset + length > n:
                raise ValueError("DNS label truncated")
            labels.append(data[offset:offset + length].decode("ascii", "ignore"))
            offset += length
            if not jumped:
                end = offset
    return ".".join(labels), end


def parse_mdns_a_response(data: bytes, hostname: str = MDNS_HOSTNAME) -> list[str]:
    """从 mDNS 应答中取出指定主机名的 A 记录（IPv4）。"""
    if len(data) < 12:
        return []
    _, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", data[:12])
    if (flags & 0x8000) == 0:
        return []
    target = hostname.rstrip(".").lower()
    offset = 12
    try:
        for _ in range(qd):
            _, offset = _read_dns_name(data, offset)
            offset += 4
        found = []
        for _ in range(an + ns + ar):
            name, offset = _read_dns_name(data, offset)
            if offset + 10 > len(data):
                break
            rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", data[offset:offset + 10])
            offset += 10
            rdata = data[offset:offset + rdlen]
            offset += rdlen
            if rtype == 1 and (rclass & 0x7FFF) == 1 and rdlen == 4:
                if name.rstrip(".").lower() == target:
                    ip = str(ipaddress.IPv4Address(rdata))
                    if ip not in found:
                        found.append(ip)
        return found
    except (ValueError, struct.error, ipaddress.AddressValueError):
        return []

def mdns_discover_addresses(hostname: str = MDNS_HOSTNAME, timeout: float = 1.0,
                            group: str = MDNS_GROUP, port: int = MDNS_PORT) -> list[str]:
    """向局域网发送 mDNS A 记录查询并收集 phonebot.local 的 IPv4 地址。"""
    timeout = max(0.1, float(timeout))
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", int(port)))
        except OSError:
            sock.bind(("", 0))
        query = build_mdns_query(hostname)
        sock.sendto(query, (group, int(port)))
        deadline = time.perf_counter() + timeout
        found = []
        while True:
            remain = deadline - time.perf_counter()
            if remain <= 0:
                break
            sock.settimeout(remain)
            try:
                data, _addr = sock.recvfrom(9000)
            except (socket.timeout, TimeoutError):
                break
            for ip in parse_mdns_a_response(data, hostname=hostname):
                if ip not in found:
                    found.append(ip)
        return found
    except OSError:
        return []
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def build_candidates(manual_url: Optional[str] = None,
                     saved: Optional[SavedDevice] = None,
                     mdns_addresses: Iterable[str] = (),
                     include_mdns: bool = True,
                     legacy_url: Optional[str] = None) -> list[tuple[str, str, bool]]:
    """按优先级返回 (url, source, accept_legacy)。手动地址最高，其次 mDNS，再次保存地址。"""
    raw = []
    if manual_url:
        raw.append((manual_url, "manual", True))
    if include_mdns:
        raw.append(("http://" + MDNS_HOSTNAME, "mdns-host", False))
        for addr in mdns_addresses or ():
            try:
                ip = str(ipaddress.ip_address(str(addr).strip()))
            except ValueError:
                continue
            raw.append((f"http://{ip}", "mdns-a", False))
    if saved and saved.url:
        raw.append((saved.url, "saved", bool(saved.legacy)))
    if legacy_url:
        raw.append((legacy_url, "legacy-ap", True))
    out = []
    seen = set()
    for url, source, accept_legacy in raw:
        try:
            norm = normalize_base_url(url)
        except ValueError:
            continue
        if norm in seen:
            continue
        seen.add(norm)
        out.append((norm, source, accept_legacy))
    return out


def discover_device(manual_url: Optional[str] = None,
                    state_path: Optional[Path | str] = None,
                    timeout: float = DEFAULT_TIMEOUT,
                    include_mdns: bool = True,
                    legacy_url: Optional[str] = None,
                    mdns_addresses: Optional[Iterable[str]] = None,
                    mdns_discover: Optional[Callable] = None,
                    probe_func: Optional[Callable] = None,
                    token: Optional[str] = None,
                    save_state: bool = True) -> DiscoveryResult:
    """发现 PhoneBot：依次探测候选地址，成功后保存本次地址（不含任何凭据）。"""
    attempts = []
    try:
        if mdns_addresses is None and include_mdns:
            try:
                if mdns_discover is not None:
                    mdns_addresses = mdns_discover(hostname=MDNS_HOSTNAME,
                                                   timeout=min(max(timeout, 0.2), 1.0))
                else:
                    mdns_addresses = mdns_discover_addresses(
                        MDNS_HOSTNAME, timeout=min(max(timeout, 0.2), 1.0))
            except Exception:  # noqa: BLE001 - mDNS 不可用时静默回退
                mdns_addresses = []
        saved = load_saved_device(state_path) if state_path is not False else None
        candidates = build_candidates(manual_url=manual_url, saved=saved,
                                      mdns_addresses=mdns_addresses or (),
                                      include_mdns=include_mdns, legacy_url=legacy_url)
        prober = probe_func or probe_device
        for url, source, accept_legacy in candidates:
            try:
                pr = prober(url, timeout=timeout, accept_legacy=accept_legacy, token=token)
            except Exception as exc:  # noqa: BLE001
                attempts.append(DiscoveryAttempt(url, source, False, f"{type(exc).__name__}: {exc}", 0.0))
                continue
            if isinstance(pr, ProbeResult):
                ok, msg, elapsed, status, legacy = pr.ok, pr.error, pr.elapsed_ms, pr.status, pr.legacy
            elif isinstance(pr, dict):  # 方便注入更简单的假探测函数
                ok = bool(pr.get("ok"))
                msg = str(pr.get("error", ""))
                elapsed = float(pr.get("elapsed_ms", 0.0))
                status = dict(pr.get("status", {}) or {})
                legacy = bool(pr.get("legacy", False))
            else:
                ok, msg, elapsed, status, legacy = bool(pr), "", 0.0, {}, False
            attempts.append(DiscoveryAttempt(url, source, ok, "" if ok else msg, elapsed))
            if ok:
                result = DiscoveryResult(True, url, source, status=dict(status),
                                         legacy=legacy, attempts=attempts)
                if save_state:
                    try:
                        save_saved_device(url, legacy=legacy, path=state_path)
                    except (OSError, ValueError):
                        pass
                return result
        detail = "; ".join(f"{a.source}:{a.error}" for a in attempts if a.error)[:500]
        return DiscoveryResult(False, attempts=attempts,
                               error=detail or "没有找到 PhoneBot 设备")
    except ValueError as exc:
        return DiscoveryResult(False, attempts=attempts, error=str(exc))


def resolve_device_url(manual_url: Optional[str] = None,
                       state_path: Optional[Path | str] = None,
                       timeout: float = DEFAULT_TIMEOUT,
                       include_mdns: bool = True,
                       token: Optional[str] = None) -> str:
    res = discover_device(manual_url=manual_url, state_path=state_path, timeout=timeout,
                          include_mdns=include_mdns, token=token)
    if not res.ok:
        raise DeviceDiscoveryError(res.error)
    return res.base_url


class DeviceFinder:
    """供 CameraClient / CLI 复用的发现器；可注入 mdns 与 probe 以便离线测试。"""

    def __init__(self, state_path: Optional[Path | str] = None,
                 timeout: float = DEFAULT_TIMEOUT, include_mdns: bool = True,
                 legacy_url: Optional[str] = None,
                 mdns_discover: Optional[Callable] = None,
                 probe_func: Optional[Callable] = None,
                 token: Optional[str] = None):
        self.state_path = state_path
        self.timeout = float(timeout)
        self.include_mdns = bool(include_mdns)
        self.legacy_url = legacy_url
        self.mdns_discover = mdns_discover
        self.probe_func = probe_func
        self.token = token

    def discover(self, manual_url: Optional[str] = None) -> DiscoveryResult:
        return discover_device(manual_url=manual_url, state_path=self.state_path,
                               timeout=self.timeout, include_mdns=self.include_mdns,
                               legacy_url=self.legacy_url, mdns_discover=self.mdns_discover,
                               probe_func=self.probe_func, token=self.token)

    def resolve(self, manual_url: Optional[str] = None) -> DiscoveryResult:
        return self.discover(manual_url=manual_url)

    def clear_saved(self) -> bool:
        return clear_saved_device(self.state_path)


def summarize_status(status: dict) -> str:
    """只输出非敏感状态字段，绝不打印 token / 密码。"""
    keys = ("device", "firmware", "network_mode", "wifi_state", "ip", "rssi",
            "camera_ready", "camera_sensor", "uptime_s", "free_heap", "free_psram",
            "reset_reason_name", "captures_ok", "captures_fail", "boot_id", "mdns_started")
    return ", ".join(f"{k}={status.get(k)}" for k in keys if k in status)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PhoneBot NET-01 局域网设备发现（不改 Wi-Fi）")
    ap.add_argument("--url", default="", help="手动指定设备地址；留空则 mDNS/上次地址自动发现")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    ap.add_argument("--no-mdns", action="store_true", help="跳过 mDNS，只试手动地址和上次地址")
    ap.add_argument("--state-path", default="", help="设备地址缓存文件（默认 data/network/device.json）")
    ap.add_argument("--clear-saved", action="store_true", help="清除已保存地址（不操作开发板）")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    state_path = Path(args.state_path) if args.state_path else None
    if args.clear_saved and clear_saved_device(state_path):
        print("已清除本地保存的设备地址。")
    finder = DeviceFinder(state_path=state_path, timeout=args.timeout,
                          include_mdns=not args.no_mdns)
    res = finder.discover(manual_url=args.url or None)
    if not res.ok:
        print("设备发现失败：", res.error)
        print("请确认：电脑仍连着家里 Wi-Fi，开发板已连接同一个路由器；或手动用 --url 指定串口显示的局域网 IP。")
        return 2
    print("设备地址:", res.base_url)
    print("发现来源:", res.source, "（legacy AP 兼容）" if res.legacy else "")
    print("设备状态:", summarize_status(res.status))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
