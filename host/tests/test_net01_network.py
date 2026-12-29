# -*- coding: utf-8 -*-
"""NET-01 单元测试：局域网设备发现、/status、访问码、报告命名、禁止自动切 Wi-Fi。

全部在本机回环地址 127.0.0.1 的临时 HTTP 服务上完成：
不访问真实开发板、不打开串口、不切换电脑 Wi-Fi。
"""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.network.device import (  # noqa: E402
    MDNS_HOSTNAME, DeviceFinder, SavedDevice, build_candidates, build_mdns_query,
    discover_device, load_saved_device, normalize_base_url, parse_mdns_a_response,
    probe_status, save_saved_device,
)
from host.ocr.camera_client import CameraClient  # noqa: E402


def _jpeg(w: int, h: int, text: str) -> bytes:
    import cv2
    img = np.full((h, w, 3), 200, dtype=np.uint8)
    cv2.putText(img, text, (20, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
    ok, buf = cv2.imencode(".jpg", img)
    if not ok:
        raise RuntimeError("cv2.imencode failed")
    return buf.tobytes()


class _DeviceServer:
    """模拟 eye_wifi 固件的 HTTP 接口（/status、/capture、/still + 访问码）。"""

    def __init__(self):
        self.token = "unit-test-token-0123456789abcdef"
        self.boot_id = 7
        self.status_device = "PhoneBot"
        self.require_token = True
        self.seen = []
        self.preview = _jpeg(800, 600, "PREVIEW")
        self.still = _jpeg(1600, 1200, "STILL")
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _json(self, code, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _jpeg(self, data):
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                token = self.headers.get("X-PhoneBot-Token", "")
                outer.seen.append({"path": self.path, "token": token})
                if self.path == "/status":
                    return self._json(200, {
                        "device": outer.status_device, "firmware": "net01-test",
                        "network_mode": "sta", "wifi_state": "connected",
                        "sta_configured": True, "sta_connected": True,
                        "ip": "192.168.50.23", "ap_active": False, "ap_ip": "",
                        "ap_ssid": "", "rssi": -55, "camera_ready": True,
                        "camera_sensor": "OV2640", "captures_ok": 3, "captures_fail": 0,
                        "uptime_s": 42, "free_heap": 123456, "free_psram": 4000000,
                        "reset_reason": 1, "reset_reason_name": "POWERON",
                        "last_disconnect_reason": 0, "boot_id": outer.boot_id,
                        "mdns_started": True,
                    })
                if self.path in ("/capture", "/still"):
                    if outer.require_token and token != outer.token:
                        self.send_response(401)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    return self._jpeg(outer.preview if self.path == "/capture" else outer.still)
                self.send_error(404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class AddressAndStateTests(unittest.TestCase):
    def test_normalize_base_url(self):
        self.assertEqual(normalize_base_url("192.168.50.23"), "http://192.168.50.23")
        self.assertEqual(normalize_base_url("http://phonebot.local/"), "http://phonebot.local")
        self.assertEqual(normalize_base_url(" HTTP://192.168.50.23:8080/ "), "http://192.168.50.23:8080")
        for bad in ("", "http://user:pw@192.168.50.23", "http://192.168.50.23/?a=1",
                    "http://192.168.50.23/#x", "ftp://192.168.50.23"):
            with self.assertRaises(ValueError, msg=bad):
                normalize_base_url(bad)

    def test_saved_device_file_has_no_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "device.json"
            res = discover_device(manual_url="http://10.0.0.9", state_path=state,
                                  include_mdns=False, save_state=True,
                                  token="SECRET-TOKEN-MUST-NOT-BE-SAVED",
                                  probe_func=lambda url, **kw: {"ok": True,
                                                                "status": {"device": "PhoneBot"}})
            self.assertTrue(res.ok, res.error)
            raw = state.read_text(encoding="utf-8")
            obj = json.loads(raw)
            self.assertEqual(set(obj), {"schema", "url", "legacy", "saved_at"})
            self.assertEqual(obj["url"], "http://10.0.0.9")
            self.assertNotIn("SECRET-TOKEN", raw)
            saved = load_saved_device(state)
            self.assertIsNotNone(saved)
            self.assertEqual(saved.url, "http://10.0.0.9")

    def test_failure_keeps_previous_saved_address(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "device.json"
            save_saved_device("http://10.0.0.8", path=state)
            res = discover_device(manual_url="http://10.0.0.9", state_path=state,
                                  include_mdns=False,
                                  probe_func=lambda url, **kw: {"ok": False, "error": "unreachable"})
            self.assertFalse(res.ok)
            saved = load_saved_device(state)
            self.assertIsNotNone(saved)
            self.assertEqual(saved.url, "http://10.0.0.8")


class CandidateOrderTests(unittest.TestCase):
    def test_manual_then_mdns_then_saved_then_explicit_legacy(self):
        cands = build_candidates(manual_url="http://10.0.0.9",
                                 saved=SavedDevice(url="http://10.0.0.8"),
                                 mdns_addresses=["10.0.0.7"],
                                 legacy_url="http://192.168.4.1")
        self.assertEqual([c[1] for c in cands], ["manual", "mdns-host", "mdns-a", "saved", "legacy-ap"])
        self.assertEqual([c[0] for c in cands],
                         ["http://10.0.0.9", "http://phonebot.local", "http://10.0.0.7",
                          "http://10.0.0.8", "http://192.168.4.1"])

    def test_no_legacy_ap_candidate_by_default(self):
        self.assertEqual(build_candidates(include_mdns=False), [])
        cands = build_candidates(include_mdns=False, saved=SavedDevice(url="http://10.0.0.8"))
        self.assertEqual([c[1] for c in cands], ["saved"])

    def test_discovery_tries_manual_then_mdns_host_then_a_record(self):
        calls = []

        def probe(url, **kw):
            calls.append(url)
            return {"ok": url == "http://10.0.0.7", "status": {"device": "PhoneBot"}}

        res = discover_device(manual_url="http://10.0.0.9", state_path=False,
                              mdns_discover=lambda **kw: ["10.0.0.7"],
                              probe_func=probe, save_state=False)
        self.assertTrue(res.ok)
        self.assertEqual(res.source, "mdns-a")
        self.assertEqual(res.base_url, "http://10.0.0.7")
        self.assertEqual(calls, ["http://10.0.0.9", "http://phonebot.local", "http://10.0.0.7"])

    def test_discovery_all_failed_reports_error(self):
        res = discover_device(manual_url="http://10.0.0.9", state_path=False,
                              include_mdns=False, save_state=False,
                              probe_func=lambda url, **kw: {"ok": False, "error": "down"})
        self.assertFalse(res.ok)
        self.assertIn("down", res.error)


class MdnsPacketTests(unittest.TestCase):
    def test_query_has_type_a_and_unicast_response_bit(self):
        q = build_mdns_query()
        self.assertIn(b"\x08phonebot\x05local\x00", q)
        self.assertTrue(q.endswith(struct.pack("!HH", 1, 0x8001)))
        self.assertEqual(MDNS_HOSTNAME, "phonebot.local")

    def test_parse_a_response(self):
        name = b"\x08phonebot\x05local\x00"
        pkt = (struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + name
               + struct.pack("!HHIH", 1, 1, 120, 4) + socket.inet_aton("192.168.50.23"))
        self.assertEqual(parse_mdns_a_response(pkt), ["192.168.50.23"])
        self.assertEqual(parse_mdns_a_response(pkt, hostname="other.local"), [])
        self.assertEqual(parse_mdns_a_response(b"short"), [])
        # 查询报文（QR=0）不能当应答解析
        self.assertEqual(parse_mdns_a_response(build_mdns_query()), [])


class CameraClientNet01Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ds = _DeviceServer()

    @classmethod
    def tearDownClass(cls):
        cls.ds.close()

    def setUp(self):
        self.ds.token = "unit-test-token-0123456789abcdef"
        self.ds.boot_id = 7
        self.ds.status_device = "PhoneBot"
        self.ds.require_token = True
        self.ds.seen.clear()

    def test_status_is_public_and_parsed(self):
        c = CameraClient(self.ds.base, timeout=2.0)
        st = c.status()
        self.assertTrue(st.ok, st.error_text)
        self.assertEqual(st.status.get("device"), "PhoneBot")
        self.assertEqual(st.status.get("ip"), "192.168.50.23")
        self.assertEqual(st.status.get("camera_sensor"), "OV2640")
        self.assertEqual(self.ds.seen[-1]["path"], "/status")
        self.assertEqual(self.ds.seen[-1]["token"], "")
        low = json.dumps(st.status).lower()
        self.assertNotIn("password", low)
        self.assertNotIn("token", low)

    def test_probe_status_rejects_other_devices(self):
        self.ds.status_device = "OtherDevice"
        self.assertIsNone(probe_status(self.ds.base, timeout=2.0))

    def test_401_without_token_is_auth_required(self):
        c = CameraClient(self.ds.base, timeout=2.0)
        r = c.fetch_still()
        self.assertFalse(r.ok)
        self.assertEqual(r.error_code, "AUTH_REQUIRED")
        self.assertEqual(c.state.successes, 0)

    def test_token_header_used_for_still_and_preview(self):
        c = CameraClient(self.ds.base, timeout=2.0, token=self.ds.token)
        s = c.fetch_still()
        self.assertTrue(s.ok, s.error_text)
        self.assertEqual((s.width, s.height), (1600, 1200))
        self.assertGreater(len(s.raw), 100)
        p = c.fetch_preview()
        self.assertTrue(p.ok, p.error_text)
        self.assertEqual((p.width, p.height), (800, 600))
        self.assertEqual(self.ds.seen[-1]["token"], self.ds.token)
        self.assertEqual(c.state.successes, 2)
        js = s.to_json()
        self.assertNotIn("raw", js)
        self.assertNotIn(self.ds.token, json.dumps(js))

    def test_token_from_environment(self):
        old = os.environ.get("PHONEBOT_TOKEN")
        os.environ["PHONEBOT_TOKEN"] = self.ds.token
        try:
            c = CameraClient(self.ds.base, timeout=2.0)
            self.assertTrue(c.fetch_preview().ok)
        finally:
            if old is None:
                os.environ.pop("PHONEBOT_TOKEN", None)
            else:
                os.environ["PHONEBOT_TOKEN"] = old

    def test_device_requests_bypass_system_proxy(self):
        # 模拟电脑存在一个不可用/很慢的系统 HTTP 代理；局域网设备请求必须直连。
        keys = ("HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy")
        old = {k: os.environ.get(k) for k in keys}
        os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"
        os.environ["http_proxy"] = "http://127.0.0.1:9"
        os.environ["NO_PROXY"] = ""
        os.environ["no_proxy"] = ""
        try:
            st = probe_status(self.ds.base, timeout=2.0)
            self.assertIsNotNone(st)
            c = CameraClient(self.ds.base, timeout=2.0, token=self.ds.token)
            r = c.fetch_preview()
            self.assertTrue(r.ok, r.error_text)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_boot_id_change_counts_confirmed_reboot(self):
        c = CameraClient(self.ds.base, timeout=2.0)
        self.assertTrue(c.status().ok)
        self.assertEqual(c.state.confirmed_reboots, 0)
        self.ds.boot_id = 8
        self.assertTrue(c.status().ok)
        self.assertEqual(c.state.confirmed_reboots, 1)
        self.assertEqual(c.state.last_boot_id, 8)
        self.assertEqual(c.state.possible_reboots, 0)   # 有 boot_id 证据时不再标“疑似”

    def test_auto_discovery_uses_saved_address(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "device.json"
            save_saved_device(self.ds.base, path=state)
            finder = DeviceFinder(state_path=state, timeout=1.0, include_mdns=False)
            c = CameraClient(timeout=2.0, state_path=state, finder=finder, token=self.ds.token)
            r = c.fetch_still()
            self.assertTrue(r.ok, r.error_text)
            self.assertEqual(c.base_url, self.ds.base)
            self.assertEqual(c.state.last_discovery, "saved")

    def test_failover_rediscovers_saved_address_after_manual_fails(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "device.json"
            save_saved_device(self.ds.base, path=state)
            # 单元测试不依赖局域网：真机此刻可能正通过 mDNS 广播 phonebot.local
            # （2026-12-29 真机联网后确实如此），所以这里显式关闭 mDNS 候选。
            finder = DeviceFinder(state_path=state, timeout=1.0, include_mdns=False)
            c = CameraClient("http://127.0.0.1:1", timeout=0.5, state_path=state,
                             token=self.ds.token, failover=True, finder=finder)
            self.assertTrue(c._can_rediscover())
            r = c.fetch_still()
            self.assertTrue(r.ok, r.error_text)
            self.assertEqual(c.base_url, self.ds.base)

    def test_manual_url_without_failover_never_rediscovers(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "device.json"
            c = CameraClient("http://127.0.0.1:1", timeout=0.3, state_path=state)
            self.assertFalse(c._can_rediscover())
            r = c.fetch_still()
            self.assertFalse(r.ok)
            self.assertIn(r.error_code,
                          ("NETWORK_UNREACHABLE", "CONNECTION_REFUSED", "NETWORK_ERROR", "TIMEOUT"))
            self.assertFalse(state.exists())      # 没有探测地址时不能写状态文件
            self.assertEqual(c.state.possible_reboots, 0)
            st = c.status()
            self.assertFalse(st.ok)
            self.assertIn(st.error_code,
                          ("NETWORK_UNREACHABLE", "CONNECTION_REFUSED", "NETWORK_ERROR", "TIMEOUT"))


class ReportToolNamingTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("phonebot_report_net01",
                                                      ROOT / "tools" / "phonebot_report.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mod.REPORTS = Path(tmp.name)

    def _write(self, name, text):
        (self.mod.REPORTS / name).write_text(text, encoding="utf-8")

    def test_net01_report_name_accepted(self):
        self._write("NET01-network-v1.md",
                    "# NET01 开发板局域网通信架构升级\n\n**状态：待验收**\n")
        data, status = self.mod.checked("NET01-network-v1.md")
        self.assertEqual(status, "待验收")
        self.assertGreater(len(data), 10)

    def test_stage_heading_must_match_name(self):
        self._write("NET01-network-v1.md", "# S01 wrong heading\n\n**状态：待验收**\n")
        with self.assertRaises(ValueError):
            self.mod.checked("NET01-network-v1.md")

    def test_s01_still_accepted(self):
        self._write("S01-camera-v1.md", "# S01 摄像头\n\n**状态：通过**\n")
        self.assertEqual(self.mod.checked("S01-camera-v1.md")[1], "通过")

    def test_bad_names_and_sensitive_text_rejected(self):
        for bad in ("NET1-network-v1.md", "NET01-network.md", "NET01-network-v0.md",
                    "NET10-network-v1.md", "S06-x-v1.md", "net01-network-v1.md"):
            with self.assertRaises(ValueError, msg=bad):
                self.mod.checked(bad)
        self._write("NET01-network-v1.md",
                    "# NET01 测试\n\n**状态：待验收**\n\npassword: hunter2\n")
        with self.assertRaises(ValueError):
            self.mod.checked("NET01-network-v1.md")


class NoAutoWifiSwitchTests(unittest.TestCase):
    WATCHED = (
        "host/tools/capture_session.py", "host/tools/s03_capture.py", "host/ui/s03_debug.py",
        "host/ocr/camera_client.py", "host/network/device.py", "host/tools/wifi_ctrl.py",
        "tools/s02b_capture_full.bat", "tools/s02b_capture.bat", "tools/s03_capture.bat",
        "tools/s03_debug.bat", "tools/s03_eval.bat",
    )

    def test_no_auto_wifi_switch_or_hardcoded_ap_ip(self):
        for rel in self.WATCHED:
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("192.168.4.1", text, rel)
            self.assertNotIn("--wifi-switch", text, rel)
            self.assertNotIn("--hotspot", text, rel)
            self.assertNotIn("wlan connect", text, rel)

    def test_no_hardcoded_ap_ip_in_production_python(self):
        files = [p for p in (ROOT / "host").rglob("*.py") if "tests" not in p.parts]
        files += list((ROOT / "tools").glob("*.py"))
        for p in files:
            self.assertNotIn("192.168.4.1", p.read_text(encoding="utf-8"), str(p))

    def test_wifi_ctrl_connect_is_disabled(self):
        from host.tools import wifi_ctrl
        src = (ROOT / "host" / "tools" / "wifi_ctrl.py").read_text(encoding="utf-8")
        self.assertNotIn('"wlan", "connect"', src)
        with self.assertRaises(RuntimeError):
            wifi_ctrl.connect("AnySSID")
        with self.assertRaises(RuntimeError):
            wifi_ctrl.connect("AnySSID", "AnySSID")


class ApClientSourceTests(unittest.TestCase):
    """NET-01 回归：手机已连上备用热点，/setup 却返回 403 的问题。

    根因：CONFIG_LWIP_IPV6=y 时 esp_http_server 用 IPv6 双栈 socket 监听，
    getpeername() 对 IPv4 客户端返回 AF_INET6 + IPv4-mapped 地址 ::ffff:a.b.c.d；
    旧代码把结果塞进 sockaddr_in 并只认 AF_INET，所以永远判不成"热点客户端"。
    """

    def setUp(self):
        self.net = (ROOT / "eye_wifi" / "main" / "phonebot_net.c").read_text(encoding="utf-8")
        self.main = (ROOT / "eye_wifi" / "main" / "camera_main.c").read_text(encoding="utf-8")

    def _body(self, signature):
        start = self.net.index(signature)
        end = self.net.index("\n}", start)
        return self.net[start:end]

    def test_ap_client_check_handles_ipv4_mapped_ipv6(self):
        body = self._body("bool phonebot_net_is_ap_client(int sockfd)")
        helper = self._body("static bool sockaddr_buffer_to_ipv4(")
        self.assertIn("sockaddr_storage", self.net)
        self.assertIn("AF_INET6", helper)
        self.assertIn("0xff, 0xff", helper)
        self.assertIn("memcmp", helper)        # 只接受 ::ffff: 前缀的映射地址
        self.assertIn("socket_get_ipv4", body)
        self.assertIn("getpeername", self.net)
        self.assertIn("getsockname", self.net)  # 用本地地址确认连接落在热点网卡上
        self.assertNotIn("struct sockaddr_in peer", body)   # 旧写法已移除
        self.assertNotIn("peer.sin_family != AF_INET", body)

    def test_setup_and_wifi_api_still_gate_on_ap_client(self):
        self.assertIn("phonebot_net_is_ap_client(httpd_req_to_sockfd(r))", self.main)
        self.assertEqual(self.main.count("phonebot_net_is_ap_client(httpd_req_to_sockfd(r))"), 2)
        self.assertIn('"/setup"', self.main)
        self.assertIn('"/api/wifi"', self.main)

    def test_no_password_in_net_source_logging(self):
        # 任何 ESP_LOG 行都不得引用密码变量（日志只写"不记录凭据"的说明）
        log_lines = [ln for ln in self.net.splitlines() if "ESP_LOG" in ln]
        self.assertTrue(log_lines)
        for ln in log_lines:
            self.assertNotIn("s_sta_pass", ln)
            self.assertNotIn("s_ap_pass", ln)
            self.assertNotIn("s_api_token", ln)


class StaStateSyncTests(unittest.TestCase):
    """NET-01 回归：配网成功后 STA 已拿到 IP 可访问，/status 却仍报未连接。

    根因（2026-12-29 真机串口证据）：备用热点关闭时 disable_ap_mode() 把
    s_sta_connected/s_ip 清空，注释假设「切回 STA-only 会断开 STA」；实测
    ESP-IDF v5.4 的 APSTA -> STA 切换保留了 STA 关联（无断连事件、无新的
    GOT_IP，Wi-Fi 驱动反而报 "sta is connected, disconnect before connecting
    to new ap"），于是 /status 永远显示未连接、备用热点 20 秒后又重新打开。
    修复：切换时不改缓存状态；net_task 每秒向驱动核对一次真实 STA 状态。
    """

    def setUp(self):
        self.net = (Path(__file__).resolve().parents[2] / "eye_wifi" / "main" / "phonebot_net.c").read_text(encoding="utf-8")
        self.hdr = (Path(__file__).resolve().parents[2] / "eye_wifi" / "main" / "phonebot_net.h").read_text(encoding="utf-8")

    def _body(self, signature):
        start = self.net.index(signature)
        end = self.net.index("\n}", start)
        return self.net[start:end]

    def test_disable_ap_mode_does_not_clear_sta_state(self):
        body = self._body("static esp_err_t disable_ap_mode(void)")
        self.assertIn("WIFI_MODE_STA", body)
        self.assertNotIn("s_sta_connected = false", body)
        self.assertNotIn("s_ip[0]", body)
        self.assertNotIn("s_reconnect_requested", body)

    def test_net_task_resyncs_sta_state_from_driver(self):
        self.assertIn("static bool reconcile_sta_state(void)", self.net)
        body = self._body("static bool reconcile_sta_state(void)")
        self.assertIn("esp_wifi_sta_get_ap_info", body)
        self.assertIn("esp_netif_get_ip_info(s_sta_netif", body)
        self.assertIn("s_sta_connected = true", body)
        loop = self._body("static void net_task(void *arg)")
        self.assertIn("reconcile_sta_state()", loop)
        self.assertIn("STA_SYNC_INTERVAL_MS", loop)

    def test_got_ip_clears_stale_disconnect_reason(self):
        start = self.net.index("IP_EVENT_STA_GOT_IP) {")
        block = self.net[start:start + 900]
        self.assertIn("s_last_disconnect_reason = 0", block)

    def test_firmware_version_is_0102(self):
        self.assertIn('"NET01-1.0.2"', self.hdr)


if __name__ == "__main__":
    unittest.main()
