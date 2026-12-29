# PhoneBot 变更记录（CHANGELOG）

> 本文件从 NET-01（2026-12-29）起建立。更早的阶段记录见 `PROJECT_STATUS.md` 与 `reports/` 下的正式报告。
> 格式：`[状态] 日期 阶段/任务 — 变更摘要`。状态取值：`已完成`（已开发并验证）、`待烧录/待验收`（代码完成但未上板验证）、`已验收`（真实验收通过）。

## [已验收] 2026-12-29 — REPO-01 产品级仓库改造与 Git 标准化开发工作流

**状态：本地迁移、受测代码提交、本机与 GitHub 远端克隆两次 setup/demo/test/build-firmware 验证全部完成；用户确认验收并同意合并后，PR #1 已以普通 merge 合并到 `main`（merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`）；远端 `main` 98 个已跟踪文件与本地逐 blob 一致，`main` 回归 117 项中 115 通过、2 跳过、0 失败；REPO-01 正式通过验收，报告升级为“通过”；未烧录、未操作 SD 卡、未切换 Wi-Fi。**

- 建立唯一 Git 工作区与迁移分支 `migration/reproducible-project`；原工程与旧报告克隆原位保留。
- 迁入 `eye_wifi/`（NET01-1.0.2）、`host/`、`tools/`、`docs/`、历史正式报告、依赖锁定与公开合成 fixture；排除 `.venv`、`data/`、`logs/`、`backup/`、构建目录、模型二进制和私人实拍。
- 新增 `tools/setup.ps1`、`test.ps1`、`demo.ps1`、`build-firmware.ps1`（只编译）与 `host/tools/screen_demo.py` 无板合成演示；新增 `docs/GIT_WORKFLOW.md`、`docs/HANDOFF.md`、`docs/MODELS.md`，重写 `README.md`、`AGENTS.md`、`reports/README.md` 与旧 `.clinerules` 报告规则。
- 测试与工具去除本机绝对路径；2 项依赖私人实拍的测试可跳过；`tools/phonebot_report.py` 支持 `REPO01`–`REPO99` 并停用 `--send`，仅保留离线检查。
- 受测代码提交：`531728525081cda8d62960a1e20384ccf9370393`（并修复 `test_s03_debug` 把一次性 OCR 预热计入超时导致的干净克隆偶发失败）。
- 开发工作区与本机干净克隆（`D:\PhoneBot-Dev-Clean-2`）回归：全量 117 项中 115 通过、2 跳过、0 失败；2 项仅因不携带私人实拍样本而跳过；合成演示 6/6 符合预期。
- 本机干净克隆验收：`setup.ps1` 132.5 秒成功（Python 3.11.7、OpenCV 5.1.0、NumPy 2.4.6、ONNX Runtime 1.20.1、RapidOCR 1.4.4）；`demo.ps1` 19.6 秒；`test.ps1` 连续两次通过；`build-firmware.ps1` 166.9 秒，1,101/1,101 步骤，0 警告、0 错误。固件产物 1,008,272 字节，SHA-256 `3A61872CF891B253F2790FEA1F897044F8E02C85E5C1FC224B7EA46289AC9A67`；**只编译，未烧录**。
- GitHub 发布与合并（获用户明确授权）：先推送工作分支 `migration/reproducible-project`（未推 `main`、未强推、未改可见性），远端 SHA `961b156a88df9c559316eab9b5785479d9b6e093` 与本地一致；创建 PR #1（base `main`）；用户确认验收并同意合并后以普通 merge 合并（2026-12-29T11:35:13Z，merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`），PR 状态 MERGED，未 squash、未改写共享历史。
- GitHub 远端克隆复验（全新目录 `D:\PhoneBot-Remote-Verify-01`，直接从远端克隆）：`setup.ps1` 133.4 秒成功；`demo.ps1` 13.4 秒 6/6；`test.ps1` 两次 115 通过 / 2 跳过 / 0 失败；`build-firmware.ps1` 167.5 秒、0 警告 0 错误、`eye_wifi.bin` 1,008,272 字节（SHA-256 `C79A16E94C9766A984517C78E6609460287C198A3AB29A277A3EC69A77DD6530`；与上次构建大小相同、哈希不同，因二进制内嵌构建日期）；验证后工作树干净。
- 合并后核验：远端 `main` 与本地 `main` 的 98 个已跟踪文件逐 blob 一致（0 差异）；远端克隆切到 `main` 复跑 `tools\test.ps1`：117 项中 115 通过、2 跳过、0 失败，测试后工作树干净；第二台实体电脑验证尚未发生。
- 正式报告 `reports/REPO01-migration-v1.md` 已升级为“通过”。

## [已验收] 2026-12-29 18:00–19:18 — NET-01 局域网架构升级最终验收（NET01-1.0.2）

**状态：NET01-1.0.2 已按用户明确确认通过 COM5 烧录；真机接口与鉴权、31.5 分钟稳定性、POWERON 断电重启自动重连、S02 回归与凭据检查均通过；NET-01 正式通过验收，报告已上传并核验。**

### 烧录、构建与测试

- 18:00 通过 COM5 烧录 `eye_wifi` 的 NET01-1.0.2；bootloader / 分区表 / 应用均返回 `Hash of data verified`（`logs/net01_1_0_2_flash_20261229.log`）。未执行 `erase-flash`、未使用强制烧录参数、未修改 eFuse / 安全配置、未操作 NVS 分区与 SD 卡。
- `idf.py build` 通过且 0 警告；`eye_wifi.bin` 1,007,968 字节，SHA-256 `65F66EF84213D193F3CC05216F7681EBB93DDFFB5B84949D771E914E23676EFF`。
- 全量自动化测试 117/117 通过（16.705 秒，`logs/_net01_unittest_proxyfix.log`），包含系统代理绕过回归。

### 电脑端系统代理绕过（无需重烧）

- 系统代理曾使局域网请求每请求耗时约 4.6–5 秒。
- `host/network/device.py` 的 `open_direct()` 统一使用 `urllib.request.build_opener(urllib.request.ProxyHandler({}))`；`/status` 探测与图像客户端、采集脚本均复用该函数。
- 仅改电脑端，未改 Windows 全局代理和电脑 Wi-Fi；绕过代理后 `/status` 直连约 98–105 ms，`/capture` 约 2.01 秒，`/still` 约 5.84 秒。

### 真机接口、稳定性与重启

- `/` 返回 200（16,262 字节，保留九点校准页面功能）；`/capture` 无访问码 401、带访问码 200（800×600 JPEG，24,714 字节）；`/still` 带访问码 200（1600×1200 JPEG，118,465 字节）；`/status` 正常返回非敏感状态 JSON。
- 18:18:47–18:50:17 连续采样 1,890 秒（31.5 分钟），64/64 次 `/status` 成功、0 失败；`boot_id` 全程不变，`network_mode=sta`、`wifi_state=connected`、`sta_connected=true`、`ap_active=false`、OV2640 就绪、mDNS 已启动；`free_heap` 7,783,528–7,783,916 字节、`free_psram` 7,616,424 字节，无持续下降。
- 用户切断 USB 供电并重新上电后，`reset_reason_name=POWERON`、`boot_id` 变化，开发板自动回到 STA 并保持 `ap_active=false`，局域网地址不变，无需重新配网；`captures_fail=0`；32 分钟采样期间无意外重启。
- mDNS `phonebot.local` 可解析并访问，但 Windows 主机名解析耗时约 2.9–14 秒波动；局域网 IP 直连约 98–105 ms，作为稳定备用路径。
- 本轮未人为关闭家庭路由器制造真实无线断线（避免中断电脑互联网）；断线状态机由自动化测试覆盖，整机断电重启自动重连已真机验证。

### 兼容性与回归

- 未修改 `host/vision/screen_detector.py` 和九点校准算法；S02-A 历史 27/27 命中、平均 1.82 px、最大 4.75 px、最小 0.49 px 原数据原样保留。
- S02-B 19 项测试通过；既有 4 张实拍冒烟均检出；窗口/轮廓显示数据保留。
- 历史 3 次原因未定意外重启继续作为硬件稳定性待排查事项，未据此归因为某一种硬件故障。

### 报告与 GitHub

- 生成 `reports/NET01-network-v1.md`（19,388 字节，`**状态：通过**`，SHA-256 `6FA87839AA84215A0A0CBAEB32CC0ADC8F7CC9AAF00AEB9F3DC7C86F5619E91`）；本地检查与 `--send` 上传均通过。
- 远端核验 Commit `80a25de4963dd6b2dc04e4d67be50cabbf25529a`，提交仅新增该报告；GitHub API 核验文件大小 19,388 字节、blob SHA `725c9c4a6d68aa7b73ab92d2d5195c46cb4a3a51`，与本地原始字节一致。
- 本地 `phonebot-github` 克隆的 `git fetch` 仍因 GitHub HTTPS 连接被重置而未快进；远端内容已通过报告上传工具和 GitHub API 核验，待网络恢复后补做快进。
- 未上传备份固件、恢复说明、原始串口日志、热点完整名与密码、摄像头访问码、私人照片、构建目录或虚拟环境。

## [历史记录·已被最终验收覆盖] 2026-12-29 17:30–17:57 — NET-01 手机配网实测 + STA 状态缓存缺陷修复（NET01-1.0.2，已编译未烧录）

> **历史状态记录：** 本条保留当时的过程与未完成状态；最终结果见顶部“已验收”条目。

**状态：1.0.1 上板完成手机首次配网（配置保存成功、开发板拿到局域网 IP 可访问）；实测发现新缺陷——配网成功后 `/status` 仍报未连接、备用热点约 20 秒开关一次。1.0.2 已修复、全量 116/116 测试通过、编译 0 警告；尚未烧录，NET-01 未通过验收。**

### 1.0.1 上板实测（用户手机经备用热点配网）

- 手机连开发板备用热点后在 `http://192.168.4.1/setup` 输入家庭 Wi-Fi 并提交，页面提示“已保存。开发板正在连接你家的 Wi-Fi…”，配网页保存动作成功（`/setup` 403 缺陷已不存在）。
- 电脑始终连接原 WLAN（`<开发板局域网IP>/28`），未切换 Wi-Fi；开发板实际已连到该路由器并拿到 `<开发板局域网IP>`，ping 通、`http://<开发板局域网IP>/status` 能打开。
- 但 `/status` 持续返回 `firmware=NET01-1.0.1`、`network_mode=apsta`、`wifi_state=ap_fallback`、`sta_configured=true`、`sta_connected=false`、`ip=""`、`ap_active=true`、`last_disconnect_reason=201`、`captures_ok=0`；17:57:23–17:57:45 连续 8 次采样（每 3 s）均停在 `ap_fallback`。此前采样还看到 `mode` 在 `sta`/`apsta` 之间交替。
- 串口（只读 `--no-reset` 监控）每约 15 s 打印 `PROVISIONING: join backup AP 'PhoneBot-XXXX' ...`，并反复出现驱动警告 `wifi:sta is connected, disconnect before connecting to new ap`；`phonebot-status` 输出 `mode=apsta state=ap_fallback configured=yes connected=no ap=yes ip=- ap_ip=192.168.4.1`。

### 缺陷根因

- `eye_wifi/main/phonebot_net.c` 的 `disable_ap_mode()` 原先假设 APSTA→STA 切换会断开 STA，于是主动清空 `s_sta_connected`/`s_ip` 并置重连标记。
- ESP-IDF v5.4 实际保留了 STA 关联：既无断连事件，也无新的 `IP_EVENT_STA_GOT_IP`。状态缓存从此永远为假 → 约 20 s 后判定 STA 丢失重开备用 AP → 关闭时再次清空 → 循环。

### 修复（NET01-1.0.2）

- `disable_ap_mode()`：不再清空 STA 状态/IP/重连标记；关闭备用热点后保留 STA 链路（日志 `backup AP closed; STA link kept`）。
- 新增 `reconcile_sta_state()`：以 `esp_wifi_sta_get_ap_info()` + `esp_netif_get_ip_info(s_sta_netif)` 的真实结果对账，只做 false→true 校正（日志 `STA state re-synced from driver: ip=%s rssi=%d`）。
- `net_task()` 增加 `STA_SYNC_INTERVAL_MS=1000` 的周期对账（应用状态后延后 2 s 再查），不再只依赖 Wi-Fi/IP 事件；`IP_EVENT_STA_GOT_IP` 时清零 `s_last_disconnect_reason`。
- `main/phonebot_net.h`：`PHONEBOT_FW_VERSION` → `NET01-1.0.2`。
- 测试：`host/tests/test_net01_network.py` 新增 `StaStateSyncTests`（4 项）；修正 `test_failover_rediscovers_saved_address_after_manual_fails`（真机 `phonebot.local` 已可解析，离线用例改用 `DeviceFinder(..., include_mdns=False)`）。全量 **116/116 通过**（17.861 s，`logs/_net01_unittest_0102.log`）。
- 构建：`idf.py build` 通过、0 警告；`eye_wifi.bin` 1,007,968 字节，SHA-256 `65F66EF84213D193F3CC05216F7681EBB93DDFFB5B84949D771E914E23676EFF`（`logs/_net01_build_0102.log`）。
- 文档：`docs/NETWORK.md` 新增 10.2 节；`PROJECT_STATUS.md`、`docs/DECISIONS.md`（D-024）同步。

### 未做 / 待做

- 1.0.2 **尚未烧录**（等待用户明确确认后执行 `idf.py -p COM5 flash`，不 `erase-flash`、不加强制参数）。
- 烧录后待验证：`/status` 为 `sta_connected:true`、`ip` 为局域网地址、`ap_active:false`、`wifi_state:"connected"` 且不再循环；`/capture`（401 与带访问码 800×600）、`/still`（1600×1200）、mDNS、S02-A/S02-B 回归、断电重启自动重连、≥30 分钟稳定性、凭据泄露检查。
- 未生成 `reports/NET01-network-v1.md`；本次未提交/上传 GitHub。

## [历史记录·已被最终验收覆盖] 2026-12-29 17:01–17:26 — NET-01 烧录上板 + `/setup` 403 缺陷修复（NET01-1.0.1，已烧录待验收）

> **历史状态记录：** 本条保留当时的过程与未完成状态；最终结果见顶部“已验收”条目。

**状态：NET01-1.0.0 已烧录并上板启动；发现并修复 1.0.0 的手机配网 403 缺陷；1.0.1 已编译、全量 112 项自动化测试通过，并经用户明确确认于 17:24 烧录成功（三分区校验通过）；1.0.1 尚未做上板验收，NET-01 未通过验收。**

### 烧录（用户明确确认后执行，17:01）

- 命令：`idf.py -p COM5 flash`（未执行 `erase-flash`，未用强制参数，未改 eFuse/安全配置，未操作 SD 卡）。
- esptool：ESP32-S3 (QFN56) rev v0.2、8 MB Flash、8 MB PSRAM；bootloader（0x0）、分区表（0x8000）、应用（0x10000）均报告 `Hash of data verified`。
- 日志：`logs/net01_flash_20261229.log`。

### 1.0.0 上板启动自检（串口实测）

- 项目名 `eye_wifi`、固件 `NET01-1.0.0`；PSRAM 8 MB 初始化正常；`Detected OV2640`；首帧 1600×1200 JPEG 58,711 字节；HTTP 启动；备用热点 `PhoneBot-XXXX`、AP IP `192.168.4.1`；串口打印 `PROVISIONING ... http://192.168.4.1/setup`。
- 手机连上备用热点后 `/status` 可打开：`firmware=NET01-1.0.0`、`mode=apsta`、`ap_active=yes`、`sta_configured=no`、`sta_connected=no`。
- 烧录后为取得完整启动日志做过 1 次**主动 USB 复位**（`rst:0x15 (USB_UART_CHIP_RESET)`），属主动操作，不计入意外重启。

### 缺陷：手机已连备用热点，`/setup` 仍返回 403

- 现象：`http://192.168.4.1/setup` 显示 `Setup is only available on the backup AP`（`/api/wifi` 同样会返回 403 `ap_client_required`）。
- 根因：`sdkconfig` 中 `CONFIG_LWIP_IPV6=y` → `esp_http_server` 使用 IPv6 双栈 socket（`httpd_main.c` 中 `socket(PF_INET6, …)`）→ lwIP 的 `getpeername()` 对 IPv4 客户端返回 `AF_INET6` + IPv4-mapped 地址 `::ffff:192.168.4.x`。旧 `phonebot_net_is_ap_client()` 用 `struct sockaddr_in` 接收并只认 `AF_INET`，永远返回 false。`/status` 不做这项检查，所以能打开。

### 修复（NET01-1.0.1）

- `eye_wifi/main/phonebot_net.c`：新增 `sockaddr_buffer_to_ipv4()`（识别 `AF_INET` 与 `AF_INET6` 的 `::ffff:a.b.c.d`，其他 IPv6 一律拒绝）与 `socket_get_ipv4()`（`getpeername`/`getsockname`）；`phonebot_net_is_ap_client()` 先比较“连接本地地址 == 备用热点自身 IP”，取不到本地地址时再退回 AP 子网判断（避免家庭路由器同为 `192.168.4.0/24` 时误放行局域网客户端）。
- `eye_wifi/main/phonebot_net.h`：`PHONEBOT_FW_VERSION` 改为 `NET01-1.0.1`。
- `/setup`、`/api/wifi` 的调用点、`/status`、`/capture`、`/still` 行为未改。

### 测试与构建

- `host/tests/test_net01_network.py` 新增 `ApClientSourceTests`（3 项源码级回归：IPv4-mapped 处理、`/setup` 与 `/api/wifi` 仍受 AP 客户端检查约束、ESP_LOG 行不引用密码/访问码变量）。
- 全量自动化测试 **112/112 通过**（47.654 s，日志 `logs/_net01_unittest_after_fix.log`）。
- `idf.py build` 通过、0 警告；`eye_wifi.bin` **1,007,680 字节**（0xf6040），SHA-256 `73F5D5F30D42F76600D3633943AC032BFAE18AA7978F1624F6C663FDC0F6CE61`（日志 `logs/_net01_build_fix2.log`）；反汇编 `phonebot_net.c.obj` 确认 IPv6 映射地址分支已编译进固件。

### 1.0.1 烧录（用户明确确认后执行，17:24）

- 关闭占用 COM5 的旧只读 monitor 后，执行 `idf.py -p COM5 flash`（未执行 `erase-flash`，未用强制参数，未改 eFuse/安全配置，未操作 SD 卡）。
- bootloader 0x0（20,784 字节）、应用 0x10000（1,007,680 字节）、分区表 0x8000（3,072 字节）均报告 `Hash of data verified`，结尾 `Hard resetting via RTS pin... Done`。
- 日志：`logs/net01_1_0_1_flash_20261229.log`。应用烧录范围不含 NVS 分区 0x9000，既有配置是否保留待上板复核。

### 未做 / 待做

- 1.0.1 启动日志复核、手机配网、`/api/wifi` 保存、mDNS、`/capture`/`/still`/401、断电重连、30 分钟稳定性均未实测；**NET-01 尚未通过验收**。
- 未生成 `reports/NET01-network-v1.md`；本次未上传 GitHub。

## [历史记录·已被最终验收覆盖] 2026-12-29 — NET-01 开发板局域网通信架构升级（1.0.1 已烧录待验收；后续修复见上一节）

> **历史状态记录：** 本条保留当时的过程与未完成状态；最终结果见顶部“已验收”条目。

**状态（已更新）：1.0.0 已于 2026-12-29 17:01 烧录并通过上板启动自检；配网时发现的 `/setup` 403 缺陷已修复，1.0.1 已于 17:24 烧录成功；详情见上一节。**

### 固件（`eye_wifi/`）

- 新增 `main/phonebot_net.c`、`main/phonebot_net.h`：网络管理模块（STA 主模式 + AP 备用配网）。
  - 启动读取 NVS（命名空间 `phonebot_net`）里的 Wi-Fi 配置并连接家庭 2.4 GHz 路由器；DHCP 获取局域网 IP。
  - 重连退避 2–15 s（指数）、单次连接超时 30 s；启动约 15 s 未连上启用备用 AP；运行中断线约 20 s 启用备用 AP；STA 恢复后约 5 s 关闭备用 AP；网络失败不重启开发板。
  - 备用热点 `PhoneBot-XXXX` + 随机密码（首次生成后写入 NVS，不再每次重启更换），WPA2、信道 6、最多 1 个客户端。
  - mDNS：`http://phonebot.local/`（TXT：`device=PhoneBot`、`version=` 固件版本），失败时不影响 IP 访问。
  - 访问码：首次启动生成 32 位十六进制 token 存 NVS，HTTP 头 `X-PhoneBot-Token`。
  - USB 串口命令：`phonebot-status`、`phonebot-token`、`phonebot-ap`、`phonebot-provision`、`phonebot-reconnect`、`phonebot-clear-wifi`。
  - 启动日志记录复位原因（`RESET reason=...`），`/status` 提供 `reset_reason_name` 等字段。
- 修改 `main/camera_main.c`：
  - 新增 `/status`（公开、非敏感 JSON）、`/setup`（配网页面）、`POST /api/wifi`（保存 Wi-Fi 配置，仅备用 AP 网段可访问）。
  - `/capture`、`/still` 增加访问码校验（`X-PhoneBot-Token`，缺失或错误返回 401 `auth_required`）。
  - `/` 页面保持公开；摄像头引脚、UXGA 配置、质量、800×600 预览 / 1600×1200 原图路径未改。
- 新增 `main/setup.html`：手机浏览器首次配网页面（提示必须 2.4 GHz）。
- 修改 `main/index.html`：增加访问码输入（只存浏览器 `localStorage`）、401 提示、`/status` 轮询；移除旧 AP 地址硬编码；九点校准 JS 算法未改。
- `main/CMakeLists.txt`、`main/idf_component.yml`：加入新源文件与 HTML，加入 `espressif/mdns` 组件（构建解析为 1.16.1）。

### 电脑端（`host/`、`tools/`）

- 新增 `host/network/device.py`、`host/network/__init__.py`：设备发现（手动 URL > mDNS > 上次成功地址 > 显式旧 AP 兼容）、`/status` 探测、超时、在线检测与重连、地址缓存 `data/network/device.json`（不含访问码/密码）；CLI `python -m host.network.device`。
- 重写 `host/ocr/camera_client.py`：删除 `192.168.4.1` 硬编码；访问码来自构造参数或环境变量 `PHONEBOT_TOKEN`；401 返回 `AUTH_REQUIRED`；用 `boot_id` 变化统计重启。
- 更新 `host/tools/capture_session.py`、`host/tools/s03_capture.py`、`host/ui/s03_debug.py`、`tools/s02b_capture_full.bat`：接入新的发现与访问码逻辑。
- 更新 `host/tools/wifi_ctrl.py`：只读当前 SSID，`connect()` 直接报错，禁止切换电脑 Wi-Fi。
- 更新 `tools/phonebot_report.py`：支持 `NET01`–`NET09` 前缀的报告文件名与标题；仍只允许“通过”状态的报告 `--send`。

### 测试

- 新增 `host/tests/test_net01_network.py`（25 项）：地址缓存、候选顺序、mDNS 解析、`/status`、访问码、`boot_id`、重连、禁止旧 AP 硬编码、禁止切 Wi-Fi。
- 全量自动化测试 **109/109 通过**（32.801 s，2026-12-29 复跑，日志 `logs/_net01_test_run3.log`）。
- 固件编译 `idf.py build` 通过、0 警告，`eye_wifi.bin` 1,007,472 字节，SHA-256 `AC130168EDB245DD5A617245A380E433B8077EC2528560C2B18EE4BAA1947B07`。

### 文档

- 本文件（新建）、`docs/NETWORK.md`（新建）、`docs/DECISIONS.md` 追加 D-023 并标注 D-004 被取代、`AGENTS.md` 写入“不得自动切换电脑 Wi-Fi”等长期规则、`PROJECT_STATUS.md` 更新到 NET-01 状态、`reports/README.md` 改为局域网 STA 测试与 NET01 报告说明。

### 未做 / 待做

- **未烧录**（需用户确认后执行 `idf.py -p COM5 flash monitor`）；未在开发板上运行新固件；未做手机配网、mDNS、断电重连、30 分钟稳定性实测。
- 未生成 `reports/NET01-network-v1.md`（验收通过后才生成）。
- 未修改 NVS/Flash 加密、eFuse 或安全配置；未操作 SD 卡。

## [历史] 2026-12-28 — 2026-12-29 — S01 / S02 / S03 阶段摘要

- **S01 摄像头与无线预览（已验收）**：`eye_wifi` 固件（OV2640、UXGA 1600×1200 JPEG、PSRAM 双帧缓冲、HTTP、纯 AP 热点）烧录到 ESP32-S3-EYE V2.2；手机浏览器 800×600 预览 30 秒 272 帧（约 9.07 帧/秒）；`/still` 1600×1200 原图正常。正式报告 `reports/S01-camera-v1.md`。
- **S02 屏幕检测与九点校准（已验收）**：S02-A 带标记九点校准三位置 9/9、合计 27/27，平均误差 1.82 px；S02-B 电脑端 OpenCV 无标记屏幕检测 12 张实拍 12/12 检出、10/12 达 IoU ≥ 0.90，平均角点误差 25.75 px。正式报告 `reports/S02-calibration-v1.md`。
- **S03 OCR 文字识别与目标定位（开发中，尚未验收）**：RapidOCR 1.4.4 + ONNX Runtime 1.20.1（CPU）离线流水线、目标搜索、调试界面、验收工具与相关自动化测试完成；独立新实拍验收未开始。因 NET-01 网络架构升级曾暂停；NET-01 通过后曾恢复，随后按 REPO-01 任务书再次暂停；REPO-01 已于 2026-12-29 通过验收并合并，下一步从 `main` 建立 `feat/s03-ocr` 恢复 S03 独立新实拍验收，S03 验收前不进入 S04。
- 硬件稳定性：累计观察到 3 次原因未定的意外重启（S01 期间 1 次、S02-A 前 1 次、约 01:45–01:47 1 次），无 panic/内存错误日志；记录见 `docs/S02B-hardware-stability.md`。
