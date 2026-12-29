# PhoneBot 局域网通信架构（NET-01）

> 最近更新：2026-12-29 19:18（Asia/Tokyo）
> 状态：NET01-1.0.2 已按用户明确确认于 2026-12-29 18:00 通过 COM5 烧录（三分区 `Hash of data verified`），已完成真机接口与鉴权、31.5 分钟稳定性 64/64、POWERON 断电重启自动重连、117/117 自动化测试与凭据泄露检查；**NET-01 已通过验收**，正式报告 `reports/NET01-network-v1.md` 已生成并同步 GitHub。
> 关联：`docs/DECISIONS.md` D-023（取代 D-004）、`docs/S02B-hardware-stability.md`（意外重启排查）、`PROJECT_STATUS.md`。

## 1. 为什么要改

旧版 `eye_wifi` 只有纯 AP 热点模式：电脑要拿图像就得改连开发板热点 `PhoneBot-XXXX`，一改连电脑就断了互联网——Codex 依赖云端模型，随即出现 502 Bad Gateway / 上游连接失败。NET-01 的目标是：

- 电脑**始终**连原来的互联网 Wi-Fi，不切换、不断网；
- 开发板主动连接家里的 2.4 GHz 路由器，用 DHCP 拿局域网 IP；
- 电脑和开发板处在同一个局域网，电脑用 `http://phonebot.local/` 或局域网 IP 访问摄像头；
- 开发板热点只在“首次配网 / 家里网络连不上”时出现，配网完成后自动关闭。

## 2. 架构

```
                 ┌────────────────────────────┐
                 │  家庭路由器（2.4 GHz Wi-Fi）  │
                 └───────┬────────────┬───────┘
             (无线)      │            │       (无线)
        ┌────────────────┴──┐   ┌─────┴──────────────────┐
        │ Windows 电脑       │   │ ESP32-S3-EYE V2.2      │
        │ 保持原有 Wi-Fi     │   │ eye_wifi 固件 NET01-1.0.2 │
        │ host/network + OCR │──▶│ STA(DHCP IP) + mDNS    │
        └───────────────────┘   │ HTTP :80 / /status ...  │
                                └─────┬──────────────────┘
                                      │ 仅在首次配网/回退时
                                  备用热点 PhoneBot-XXXX
                                     ▲
                                 智能手机（临时连接配网）
```

- 开发板：`phonebot_net.c` 负责 Wi-Fi（STA 主 + AP 备用）、NVS、mDNS、重连、串口命令；`camera_main.c` 负责摄像头与 HTTP。
- 电脑：`host/network/device.py` 负责发现设备、探测 `/status`、缓存地址、重连；`host/ocr/camera_client.py` 负责带访问码取图。
- 手机：平时不需要连开发板；只在首次配网时临时连一次备用热点。

## 3. 联网模式与回退规则

| 情况 | 固件行为 |
| --- | --- |
| NVS 中没有保存家庭 Wi-Fi | 直接进入 AP 备用模式（APSTA），等待手机配网 |
| 已保存家庭 Wi-Fi | 以纯 STA 启动，自动连接，DHCP 取 IP，起 HTTP 与 mDNS |
| 启动后约 15 秒仍未连上 | 自动打开备用 AP（APSTA），同时 STA 继续按退避重试 |
| 运行中断线 | 立即开始重连；退避 2 → 4 → 8 → 15 秒（上限 15 秒）；约 20 秒未恢复则打开备用 AP |
| STA 连上（拿到 IP） | 约 5 秒后自动关闭备用 AP，只保留 STA |
| 单次连接尝试 | 超过 30 秒未成功则放弃本次，按退避重试 |
| 网络一直失败 | 只重试，**不重启开发板** |

- 备用 AP：`PhoneBot-XXXX`（首次生成后存 NVS，之后不再每次重启换名换密）、随机密码、WPA2-PSK、信道 6、最多 1 个客户端、默认网关 `192.168.4.1`（以 `/status` 的 `ap_ip` 和串口输出为准）。
- 模式字段：`/status` 的 `network_mode` 为 `sta` 或 `apsta`；`wifi_state` 为 `connected` / `connecting` / `ap_fallback` / `unconfigured` 之一。
- mDNS：主机名 `phonebot.local`，服务 `_http._tcp` 端口 80，TXT `device=PhoneBot`、`version=NET01-1.0.2`。mDNS 启动失败最多重试 5 次（间隔 10 秒），失败只影响 `phonebot.local` 名字，IP 访问照常。

## 4. HTTP 接口

| 路径 | 方法 | 是否要访问码 | 返回 |
| --- | --- | --- | --- |
| `/` | GET | 否 | 中文控制页面（含访问码输入框、预览循环、九点测试） |
| `/capture` | GET | 是 | 800×600 预览 JPEG（质量 12） |
| `/still` | GET | 是 | 1600×1200 原始 JPEG（质量 10） |
| `/status` | GET | 否 | 非敏感 JSON 设备状态 |
| `/setup` | GET | 仅备用 AP 网段客户端 | 手机配网页面（其他来源返回 403） |
| `/api/wifi` | POST | 仅备用 AP 网段客户端 | `{"ssid":"...","password":"..."}` → 保存并尝试连接 |

- 访问码通过 HTTP 头 `X-PhoneBot-Token` 提供（32 位十六进制，首次启动生成并存 NVS）。缺失或错误时返回 `401 Unauthorized`，正文 `{"ok":false,"error":"auth_required"}`。
- 访问码只在 USB 串口用 `phonebot-token` 查看；网页输入后只保存在浏览器 `localStorage`；电脑端通过环境变量 `PHONEBOT_TOKEN` 或构造参数传入。
- `/status` 字段：`device`、`firmware`、`network_mode`、`wifi_state`、`sta_configured`、`sta_connected`、`ip`、`ap_active`、`ap_ip`、`ap_ssid`、`rssi`、`camera_ready`、`camera_sensor`、`captures_ok`、`captures_fail`、`uptime_s`、`free_heap`、`free_psram`、`reset_reason`、`reset_reason_name`、`last_disconnect_reason`、`boot_id`、`mdns_started`。**不包含任何 Wi-Fi 密码、备用热点密码或访问码。**
- 摄像头服务只面向局域网，**不得**做端口映射、内网穿透或公网转发。

## 5. 手机首次配网（六步指导法）

前提：电脑**始终连着原来的 Wi-Fi**（不要切），只需在电脑上打开一个只读串口窗口（`idf.py -p COM5 monitor --no-reset`），手机和电脑在同一房间。

1. **需要打开什么**：电脑上的串口窗口；手机上的“设置 → Wi-Fi”和手机浏览器。
2. **需要点击什么**：在手机 Wi-Fi 列表里找到并点击 `PhoneBot-XXXX`（具体名字看串口窗口）。先不要关掉电脑的串口窗口。
3. **需要输入什么**：热点密码（在电脑串口窗口敲 `phonebot-ap` 回车，屏幕会显示 `AP_SSID=...` 与 `AP_PASSWORD=...`，只在现场看，不要发给 AI、不要截图外传）；连上后，在手机浏览器打开 `http://192.168.4.1/setup`（若串口显示 `ap_ip` 不同则用显示的那个），填写**家里 2.4 GHz Wi-Fi 的名称和密码**，点“保存并连接”。
4. **正常情况下应看到什么**：页面先提示“已保存，正在连接”；随后开发板串口约 10–30 秒内打印 `ONLINE http://<局域网IP>/  mDNS http://phonebot.local/  rssi=...`；再等约 5 秒备用热点自动消失，手机自动回到家里的 Wi-Fi。
5. **如何判断成功**：手机切回家里的 Wi-Fi 后，浏览器打开 `http://phonebot.local/`（或串口显示的局域网 IP）能看到 PhoneBot 页面并输入访问码看到预览；电脑浏览器同样能打开 `http://<局域网IP>/status`，`sta_connected` 为 `true`。
6. **失败时怎么办**：备用热点会在约 15–20 秒后自动重新出现——重新连上它、检查是否选了 **2.4 GHz** 的 Wi-Fi（不是 5 GHz）、密码大小写是否正确后重试。可在串口敲 `phonebot-status` 看状态（不会重启开发板）。**不要反复拔电/按复位键。**

补充：

- 家里 Wi-Fi 若开启了“AP 隔离 / 客户端隔离”，手机和电脑会互相访问不到开发板，需要在家用路由器设置里关闭该选项（或改用允许互访的访客网络）。
- 名字解析不到 `phonebot.local` 时（部分 Windows/手机或路由器不支持 mDNS），直接用串口或 `/status` 显示的局域网 IP。若路由器 DHCP 租约会变，建议在路由器里给开发板绑定固定 IP。
- 想重新配网（换路由器）：在串口输入 `phonebot-provision` 强制打开备用 AP（会立即启动配网 AP），然后重复上面步骤；或在串口输入 `phonebot-clear-wifi` 清除已保存的家庭 Wi-Fi（会重新进入配网模式）。**这两个命令会改动 NVS，跟用户确认后再用。**

## 6. 电脑端使用

```powershell
# 自动发现（mDNS → 上次成功地址）；打印地址与 /status 摘要
.venv\Scripts\python.exe -m host.network.device

# 手动指定地址
.venv\Scripts\python.exe -m host.network.device --url http://192.168.1.50

# 跳过 mDNS，只用上次地址
.venv\Scripts\python.exe -m host.network.device --no-mdns

# 清除本地缓存的上次地址（不影响开发板）
.venv\Scripts\python.exe -m host.network.device --clear-saved
```

- 发现顺序：手动 URL > mDNS（`phonebot.local` 与 UDP A 记录查询）> 上次成功地址（`data/network/device.json`）> 显式指定的旧 AP 地址（兼容旧固件）。
- 缓存文件只含 `schema`、`url`、`legacy`、`saved_at`，**不含访问码或密码**；可用环境变量 `PHONEBOT_DEVICE_STATE` 改路径。
- 访问码：设置环境变量 `PHONEBOT_TOKEN`（只在本机会话内，不写文件）。
- 探测：先请求 `/status`（JSON）；旧固件没有 `/status` 时，只有显式标记 legacy 才回退尝试 `/capture` 是否返回 JPEG。
- 超时：默认 3 秒；`--timeout` 可调。
- `host/tools/wifi_ctrl.py` 只读当前 SSID，`connect()` 直接抛错——**代码层面禁止切换电脑 Wi-Fi**。
- 旧的 `192.168.4.1` 硬编码已从电脑端源码删除（有测试守护）。

## 7. 安全边界与 NVS 说明

- **当前没有启用 Flash Encryption，也没有启用 NVS Encryption**，Secure Boot 处于 Disabled（2026-12-28 只读检查结论）。因此 NVS 分区（0x9000，24 KB）里保存的 `wifi_ssid`、`wifi_pass`、`ap_ssid`、`ap_pass`、`api_token` 是**明文**的：NVS 只是“掉电不丢”的存储，**不能抵御能物理接触开发板并读取 Flash 的人**。
- 不进日志：`phonebot_net.c` 只在 USB 串口按命令打印热点凭据/访问码，普通日志只打印“已启用备用 AP（不打印密码）”，配网提交日志写“values not logged”。
- 不落电脑端文件：访问码用环境变量/构造参数传递；`data/network/device.json` 只存地址。
- 后续安全升级（**未实施，需单独评估与用户确认**）：Flash Encryption（release 模式）+ NVS Encryption（独立密钥分区）、Secure Boot V2、访问码轮换/撤销、HTTPS（自签证书 + 指纹校验）、关闭备用 AP 的长时间开启。**注意：启用 Flash Encryption / Secure Boot 涉及 eFuse，属于不可逆操作，且会影响备份恢复与重新烧录流程，本项目在没有单独评审和用户书面确认前不得开启。**

## 8. 复位原因与串口监控

- 固件启动第一行会打印 `RESET reason=<n> (<名字>)`，来源 ESP-IDF `esp_reset_reason()`；对应值也出现在 `/status` 的 `reset_reason` / `reset_reason_name`。
- 常见取值含义：`POWERON`（上电，含插 USB 供电）、`SW`（软件主动重启）、`PANIC`（程序崩溃）、`INT_WDT`/`TASK_WDT`/`WDT`（看门狗）、`DEEPSLEEP`、`BROWNOUT`（欠压）、`USB_UART_CHIP_RESET`（USB 串口/JTAG 引起）、`EXT_PIN`（外部复位脚）等（名称以 `phonebot_net_reset_reason_name()` 的实际输出为准）。
- 分类记录要求：主动重启、打开串口监视器造成的复位、USB 连接变化造成的复位、供电异常、看门狗、panic、内存不足、分辨率切换异常要分开写；**主动重启不算意外重启**。
- 只读监控优先用 `idf.py -p COM5 monitor --no-reset`（ESP-IDF v5.4.3 源码确认支持，且必须同时给出 `--port` 才生效）。本轮只读串口验证使用与 `--no-reset` 相同的 DTR/RTS 时序；实际是否复位仍以 `/status` 与启动日志的 `reset_reason_name` 为准（本轮打开 COM5 观察到 `USB` 复位，属于测试操作，不计为意外重启）。
- 不要为了拿热点密码反复重启开发板：用串口命令 `phonebot-ap`（不重启）。

## 9. 固件备份与恢复（回滚到 NET-01 之前的纯 AP 固件）

- 快照目录：`backup\eye_wifi_AP_before_NET01_20261229_155704\`（bootloader 0x0 / 20,784 B、partition-table 0x8000 / 3,072 B、eye_wifi.bin 0x10000 / 890,464 B，均附 SHA-256 清单与 `MANIFEST_SHA256.json`）。
- 恢复说明：同目录 `RESTORE_eye_wifi_AP_20261229_155704.md`。核心命令（**必须先得到用户明确确认才能执行**）：

```powershell
. tools\init-idf.ps1
cd backup\eye_wifi_AP_before_NET01_20261229_155704
python -m esptool --chip esp32s3 -p COM5 -b 460800 write_flash `
  --flash_mode dio --flash_freq 80m --flash_size 8MB `
  0x0 bootloader.bin 0x8000 partition-table.bin 0x10000 eye_wifi.bin
```

- 恢复不会动 NVS 分区（0x9000）；旧固件不读 `phonebot_net` 命名空间，互不影响。
- 更早的板载固件 `memory_pendant` 的完整 8 MB 备份与恢复说明在 `backup\` 下（文件名带 `memory_pendant`）。
- **备份文件、恢复说明、串口日志、热点名/密码、访问码都不上传 GitHub。**

## 10. 常见故障排查

| 现象 | 先查什么 | 处理 |
| --- | --- | --- |
| 电脑连不上 `phonebot.local` | 电脑是否连着同一路由器（同一网段）？路由器是否屏蔽多播/mDNS？ | 改用 `/status` 或串口显示的局域网 IP；`--no-mdns` 可跳过 mDNS |
| `/status` 显示 `sta_connected:false` | `wifi_state`、`last_disconnect_reason`；密码是否改过；是否是 5 GHz Wi-Fi | 2.4 GHz 才行；重新配网（串口 `phonebot-provision` → 手机打开 `/setup`） |
| 手机连了热点但打不开 `/setup`（403 `Setup is only available on the backup AP`） | 固件版本：`/status` 的 `firmware` 字段。NET01-1.0.0 有已知缺陷（见 10.1），需升级到 **NET01-1.0.2**（包含 1.0.1 修复） | NET01-1.0.2：确认手机连的是 `PhoneBot-XXXX` 并用 `http://192.168.4.1/setup`（不是 https）；**已连上家里 Wi-Fi 后 `/setup` 返回 403 属正常**（纯 STA 时不需要配网） |
| `/capture` 返回 401 | 访问码没传或不对 | 请求头加 `X-PhoneBot-Token: <串口 phonebot-token 显示的值>`，或电脑端设 `PHONEBOT_TOKEN` |
| 预览有画面但保存原图失败 | 访问码；PSRAM 剩余（`/status` 的 `free_psram`） | 看 `/status` 的 `camera_ready`/`captures_fail` |
| 设备地址变了 | 路由器 DHCP 换了 IP | `python -m host.network.device` 自动重新发现；在路由器给开发板绑定固定 IP 更稳 |
| 怀疑意外重启 | `/status` 的 `reset_reason_name`、`uptime_s`、`boot_id` 变化；串口第一行 `RESET ...` | 按第 8 节分类记录，不贸然归因 |

### 10.1 已修复缺陷：NET01-1.0.0 手机已连备用热点，`/setup` 仍返回 403

- 现象（2026-12-29 上板实测）：手机连上 `PhoneBot-XXXX` 后，`http://192.168.4.1/status` 能打开，但 `http://192.168.4.1/setup` 只显示 `Setup is only available on the backup AP`。
- 根因：`sdkconfig` 里 `CONFIG_LWIP_IPV6=y`，`esp_http_server` 因此用 IPv6 双栈 socket 监听（`httpd_main.c` 中 `socket(PF_INET6, …)`）。lwIP 在 `getpeername()` 里把来自 IPv4 客户端的地址表示为 `AF_INET6` + IPv4-mapped 地址 `::ffff:192.168.4.x`。旧代码用 `struct sockaddr_in` 接收并判断 `sin_family != AF_INET`，永远不成立，于是把真正的热点客户端也判成“非热点客户端”。`/status` 不做这项检查，所以能打开。
- 修复（NET01-1.0.1，`main/phonebot_net.c`）：新增 `sockaddr_buffer_to_ipv4()`（同时识别 `AF_INET` 和 `AF_INET6` 下的 `::ffff:a.b.c.d` 映射地址，其他 IPv6 地址一律拒绝）与 `socket_get_ipv4()`（封装 `getpeername()` / `getsockname()`）；`phonebot_net_is_ap_client()` 优先判断“这条连接的本地地址是否等于备用热点自身 IP（`192.168.4.1`）”，拿不到本地地址时才退回“来源是否在 AP 子网内”。这样即使家里路由器也用 `192.168.4.0/24` 网段，也不会把局域网客户端误判成热点客户端。
- `/setup`、`/api/wifi` 的调用方式与返回内容未变；`/status`、`/capture`、`/still` 行为未变。
- 验证状态：源码 + 反汇编确认分支已编译进固件；`host/tests/test_net01_network.py` 新增 `ApClientSourceTests` 3 项回归测试，全量 112/112 通过；1.0.1 已于 17:24 烧录，随后真机由手机通过备用热点完成配网。当前固件已升级为 NET01-1.0.2（包含本修复），NET-01 最终验收通过。

### 10.2 已修复并上板验证：NET01-1.0.1 配网成功后 STA 状态缓存不更新，备用热点约 20 秒开关一次

- 现象（2026-12-29 17:30–17:57 上板实测）：手机在 `http://192.168.4.1/setup` 提交家庭 Wi-Fi 后，页面提示“已保存。开发板正在连接你家的 Wi-Fi…”；开发板实际已关联到路由器并拿到 DHCP 地址（电脑 ping 通 `<开发板局域网IP>`、`http://<开发板局域网IP>/status` 能打开），但 `/status` 一直报 `sta_connected:false`、`ip:""`、`wifi_state:"ap_fallback"`、`network_mode:"apsta"`（曾在 20 秒周期内看到 `sta`/`apsta` 交替）、`last_disconnect_reason:201`、`ap_active:true`。串口每 15 s 打印 `PROVISIONING: join backup AP 'PhoneBot-XXXX' ...`，并反复出现 WiFi 驱动警告 `wifi:sta is connected, disconnect before connecting to new ap`。
- 影响：画面接口能用，但设备状态错误；备用热点反复开关，手机/电脑连接被反复打断；`/status` 不能作为验收依据，NET-01 不能判为通过。
- 根因（源码 + 驱动行为）：`disable_ap_mode()` 原实现假设“APSTA → STA”切换会断开 STA，于是在关闭备用热点时主动清空 `s_sta_connected`、`s_ip` 并置重连标记。ESP-IDF v5.4 实际保留了 STA 关联，既不会产生断连事件，也不会有新的 `IP_EVENT_STA_GOT_IP`，状态缓存从此永远为假 → 20 秒后判定“STA 丢失”重开备用热点 → 再次关闭 → 循环。
- 修复（NET01-1.0.2，`main/phonebot_net.c`）：
  - `disable_ap_mode()` 不再清空 STA 状态、IP 和重连标记，关闭备用热点后保留 STA 链路（日志 `backup AP closed; STA link kept`）。
  - 新增 `reconcile_sta_state()`：用 `esp_wifi_sta_get_ap_info()` + `esp_netif_get_ip_info(s_sta_netif)` 读取驱动/协议栈的真实状态，只在“缓存为假、实际已连且拿到 IP”时校正为真（只做 false→true，日志 `STA state re-synced from driver: ip=%s rssi=%d`）。
  - `net_task()` 在主循环里每秒最多对账一次（`STA_SYNC_INTERVAL_MS = 1000`，每轮应用新状态后延后 2 s 再查），不再只依赖 Wi-Fi/IP 事件。
  - `IP_EVENT_STA_GOT_IP` 时清零 `s_last_disconnect_reason`，避免旧的 201 误导排查。
- 固件版本：`main/phonebot_net.h` 的 `PHONEBOT_FW_VERSION` 改为 `NET01-1.0.2`。
- 测试：`host/tests/test_net01_network.py` 新增 `StaStateSyncTests` 4 项源码回归；并修正 `test_failover_rediscovers_saved_address_after_manual_fails` 的测试写法（真机 `phonebot.local` 已能在本机局域网解析，离线用例需显式 `include_mdns=False`，否则会请求到真机返回 401/502）。1.0.2 初始全量 **116/116 通过**（17.861 s，`logs/_net01_unittest_0102.log`）；代理绕过修复后含回归测试的全量 **117/117 通过**（16.705 s，`logs/_net01_unittest_proxyfix.log`）。
- 构建：`idf.py build` 通过、0 警告/错误（`logs/_net01_build_0102.log`）；`eye_wifi.bin` **1,007,968 字节**，SHA-256 `65F66EF84213D193F3CC05216F7681EBB93DDFFB5B84949D771E914E23676EFF`；二进制中已确认包含 `NET01-1.0.2`、`STA state re-synced from driver`、`backup AP closed; STA link kept` 字符串。
- 验证状态（2026-12-29 19:18）：`eye_wifi.bin` 已按用户明确确认于 18:00 通过 COM5 烧录（bootloader / 分区表 / 应用三项 `Hash of data verified`，未执行 `erase-flash`、未用强制参数、未改 eFuse 或安全配置、未操作 NVS 分区与 SD 卡）。上板后 `firmware=NET01-1.0.2`、`network_mode=sta`、`wifi_state=connected`、`sta_configured=true`、`sta_connected=true`、`ap_active=false`、摄像头 OV2640 就绪、`mdns_started=true`、`captures_fail=0`；31.5 分钟稳定性 64/64 无重启，断电重启 `POWERON` 后自动重连成功。**真机验证通过。**

## 11. NET-01 验收清单（已通过，2026-12-29，NET01-1.0.2）

- [x] 电脑全程保持原有互联网（不切 Wi-Fi），Codex / GitHub 可正常访问（本轮未切换电脑 Wi-Fi；GitHub API 可访问）
- [x] 开发板自动连接家庭 2.4 GHz 路由器并 DHCP 取到 IP；断电重启后 `reset_reason_name=POWERON`、`boot_id` 变化，仍为 `network_mode=sta`、`wifi_state=connected`、`sta_connected=true`、`ap_active=false`
- [x] `http://phonebot.local/` 或局域网 IP 可打开页面（mDNS 可解析可访问；Windows 解析耗时波动，局域网 IP 直连为稳定备用路径）
- [x] `/capture` 返回 800×600 JPEG（带访问码 200，24,714 字节）；不带访问码返回 401
- [x] `/still` 返回 1600×1200 JPEG（带访问码 200，118,465 字节）
- [x] `/status` 返回 JSON，含局域网 IP、RSSI、运行时间、内存、复位原因、成功/失败计数；未返回密码、访问码等敏感字段
- [x] S02-A 九点校准页面功能回归正常（`/` 仍保留“测九点”、`autoPoints`、`measure`；九点算法未改）
- [x] S02-B 电脑端屏幕检测回归（19 项测试通过；既有 4 张实拍冒烟均检出）
- [x] 手机独立完成首次配网（手机通过备用热点完成配网，电脑未切 Wi-Fi；断电重启后无需重新配网）
- [x] 开发板断电重启后自动重连（`uptime_s` 归零、`boot_id` 变化、`reset_reason_name=POWERON`；`STA` 自动恢复）
- [x] 连续运行 ≥ 30 分钟稳定性记录（1,890 秒 / 31.5 分钟，64/64 次成功、0 失败；无重启，内存无持续下降）
- [x] 确认无凭据泄露（文档、报告与 GitHub 均无家庭 Wi-Fi 密码、摄像头访问码或备用热点完整凭据）

## 12. 相关文件

- 固件：`eye_wifi/main/phonebot_net.c`、`phonebot_net.h`、`camera_main.c`、`index.html`、`setup.html`、`CMakeLists.txt`、`idf_component.yml`
- 电脑端：`host/network/device.py`、`host/network/__init__.py`、`host/ocr/camera_client.py`、`host/tools/capture_session.py`、`host/tools/s03_capture.py`、`host/ui/s03_debug.py`、`host/tools/wifi_ctrl.py`
- 测试：`host/tests/test_net01_network.py`
- 工具：`tools/phonebot_report.py`（离线检查，支持 `S01`–`S05`、`NET01`–`NET99`、`REPO01`–`REPO99`；旧 `--send` 已停用，报告统一随 Git 分支/PR 同步）
- 构建日志：`logs/_net01_build2.log`（1.0.0）、`logs/_net01_build_fix2.log`（1.0.1）、`logs/_net01_build_0102.log`（1.0.2）；测试日志：`logs/_net01_test_run3.log`（109 项）、`logs/_net01_unittest_after_fix.log`（112 项）、`logs/_net01_unittest_0102.log`（116 项）、`logs/_net01_unittest_proxyfix.log`（117 项）；烧录日志：`logs/net01_flash_20261229.log`（1.0.0）、`logs/net01_1_0_1_flash_20261229.log`（1.0.1）、`logs/net01_1_0_2_flash_20261229.log`（1.0.2）；最终真机与稳定性日志：`logs/_net01_proxyfix_realcheck.log`、`logs/_net01_stability_0102.jsonl`、`logs/_net01_stability_0102.summary.json`（均为本地，不上传）