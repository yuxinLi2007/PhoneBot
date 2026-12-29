# PhoneBot 项目状态

> 最近更新：2026-12-29 20:38（Asia/Tokyo）
> 当前版本文档：非机械 MVP 开发中（未发布版本号）
> 当前阶段：REPO-01 产品级 GitHub 仓库改造与 Git 标准化工作流——**已通过验收，PR #1 已合并，远端 `main` 已核验**（合并提交 `2db4015dca276993178e109fd0cbe9ce0ec326e5`）；S01、S02、NET-01 全部保留，下一步从 `main` 建立 `feat/s03-ocr` 恢复 S03 独立新实拍验收。
> 当前结论：**S01 通过；S02 通过；NET-01 通过；REPO-01 通过**。S02-A（带标记九点校准）三位置 9/9、合计 27/27 命中，平均 1.82 px；S02-B（无标记普通手机屏幕检测）12 张实拍全部检出、10/12 达到 IoU ≥ 0.90，平均角点误差 25.75 px；正式报告 `reports/S02-calibration-v1.md` 已生成并上传。**NET-01 通过验收**：STA 主 + AP 备用配网、NVS 配网、mDNS、`/status`、访问码、电脑端设备发现与禁止切 Wi-Fi 已落地；NET01-1.0.0 暴露 `/setup` 403 缺陷、1.0.1 暴露 STA 状态缓存缺陷，均由 1.0.2 修复并上板验证（117/117 自动化测试、接口与鉴权、31.5 分钟稳定性 64/64、POWERON 断电重启自动重连、系统代理绕过）；正式报告 `reports/NET01-network-v1.md` 已生成并同步。**S03 开发中，尚未验收**：OCR 流水线、目标搜索、调试界面、验收工具与相关自动化测试已完成，独立新实拍验收尚未开始；REPO-01 已通过验收并合并，下一步从 `main` 建立 `feat/s03-ocr` 恢复。**REPO-01 已通过验收**：唯一 Git 工作区、迁移分支、可移植入口与长期工作流已建立；受测提交 `531728525081cda8d62960a1e20384ccf9370393` 完成本机干净克隆与 GitHub 远端克隆两次 setup/demo/test/build-firmware 验证；PR #1 已合并到 `main`（merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`），远端 `main` 98 个已跟踪文件与本地逐 blob 一致，`main` 回归 117 项中 115 通过、2 跳过、0 失败；正式报告 `reports/REPO01-migration-v1.md` 已升级为“通过”。第二台实体电脑验证尚未发生。

## 1. 当前阶段完成情况

### REPO-01 产品级 GitHub 仓库改造与 Git 标准化（2026-12-29，已通过验收并合并 PR #1，main 已核验）

- **目标与边界**：解决“本地开发工程”和“独立 GitHub 报告克隆”分离的问题；保留 S01、S02、NET-01 已验收成果与 S03 未验收代码；本地阶段只做迁移、提交、克隆验证与编译；随后按用户明确授权推送工作分支 `migration/reproducible-project` 并创建 PR #1；验收后用户明确同意合并，已以普通 merge 合并进 `main`（未强推、未改写共享历史）。全程不烧录、不操作 SD 卡、不切 Wi-Fi、不拍照、不调用 `--send`。
- **唯一工作区**：当前 Git 仓库根目录（`git rev-parse --show-toplevel`），稳定分支 `main`（已合并 PR #1，merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`）；REPO-01 迁移分支从远端 `main` 基线 `80a25de` 建立后已合并。原工程目录与旧报告克隆 `phonebot-github` 原位保留、不再写入。
- **迁移内容**：`eye_wifi/`（NET01-1.0.2 源码、网页、`target.png`、CMake、`sdkconfig`、`dependencies.lock` 等）、`host/`（network、vision、ocr、ui、tools、tests 与公开合成 fixture）、`tools/`（setup/demo/test/build-firmware/init-idf/报告离线检查等入口）、`docs/`、`reports/` 历史正式报告、根目录依赖与协作规则。
- **可移植改造**：去掉测试/工具/界面中的旧机器绝对路径硬编码；合成测试缓存写到 `.cache/s02b/synthetic`；依赖真实实拍样本的 2 项测试改为一律可跳过；新增 `host/tools/screen_demo.py`；`tools/phonebot_report.py` 支持 `REPO01`–`REPO99` 并停用 `--send`。
- **长期规则**：`AGENTS.md` 与 `docs/GIT_WORKFLOW.md` 写入分支、逐路径暂存、受测代码先提交、报告单独提交、版本追溯、敏感扫描、授权后推送/核验/PR 和跨电脑交接流程；`docs/HANDOFF.md`、`docs/MODELS.md`、重写的 `README.md`（含产品首页与无板演示）已建立。
- **受测代码提交**：`531728525081cda8d62960a1e20384ccf9370393`（修复 `test_s03_debug` 冷启动偶发超时后）。开发工作区与干净克隆的全量自动化测试均为 **117 项中 115 通过、2 跳过、0 失败**；2 项仅因缺少本机私人实拍样本而跳过。
- **本机干净克隆验收（`D:\PhoneBot-Dev-Clean-2`）**：从本地迁移分支 `git clone --no-local`，HEAD 与受测提交一致，初始无 `.venv`、私人数据、日志、缓存或构建目录。`setup.ps1` 132.5 秒成功（Python 3.11.7 / OpenCV 5.1.0 / NumPy 2.4.6 / ONNX Runtime 1.20.1 / RapidOCR 1.4.4）；`demo.ps1` 19.6 秒，6/6 合成样例符合预期；`test.ps1` 连续两次均为 115 通过、2 跳过、0 失败。
- **固件干净构建（只编译，未烧录）**：`build-firmware.ps1` 166.9 秒成功，ESP-IDF `v5.4.3-dirty`、目标 `esp32s3`，1,101/1,101 构建步骤完成，0 警告、0 错误；产物 `eye_wifi.bin` 1,008,272 字节，SHA-256 `3A61872CF891B253F2790FEA1F897044F8E02C85E5C1FC224B7EA46289AC9A67`。未连接或烧录开发板。
- **GitHub 发布、合并与远端克隆复验（2026-12-29）**：获用户明确授权后推送 `migration/reproducible-project`（未推 `main`、未强推、未改仓库可见性），`git ls-remote` 核验远端 SHA `961b156a88df9c559316eab9b5785479d9b6e093` 与本地一致；创建 PR #1（base `main`）。在全新隔离目录 `D:\PhoneBot-Remote-Verify-01` 直接从 GitHub 克隆该分支后复验：`setup.ps1` 133.4 秒成功；`demo.ps1` 13.4 秒、6/6 符合预期；`test.ps1` 两次均为 117 项中 115 通过 / 2 跳过 / 0 失败；`build-firmware.ps1` 167.5 秒、0 警告 0 错误（`eye_wifi.bin` 1,008,272 字节，仅编译未烧录）；验证后工作树干净；源码不引用旧目录 `D:\phonebot`。用户确认验收并同意合并后，PR #1 以普通 merge 合并（2026-12-29T11:35:13Z，merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`，状态 MERGED）；远端 `main` 与本地均为 98 个已跟踪文件、逐 blob 比对 0 差异；远端克隆切到 `main` 复跑 `tools\test.ps1` 为 117 项中 115 通过、2 跳过、0 失败，工作树干净。
- **后续动作**：REPO-01 已完成并通过验收；下一步从 `main` 建立 `feat/s03-ocr` 恢复 S03 独立新实拍验收（S03 验收前不进入 S04）。第二台实体电脑验证尚未发生，作为已记录的换机风险保留。

### NET-01 开发板局域网通信架构升级（2026-12-29，已完成并通过验收）

- **最终结果（2026-12-29 19:15，NET01-1.0.2）**：
  - 最终固件 **NET01-1.0.2** 已按用户明确确认通过 COM5 烧录成功（`logs/net01_1_0_2_flash_20261229.log`，bootloader / 分区表 / 应用三段 `Hash of data verified`；未执行 `erase-flash`、未用强制参数、未改 eFuse 或安全配置、未操作 NVS 与 SD 卡）。
  - 构建：`idf.py build` 通过、0 警告（`logs/_net01_build_0102.log`）；`eye_wifi.bin` 1,007,968 字节，SHA-256 `65F66EF84213D193F3CC05216F7681EBB93DDFFB5B84949D771E914E23676EFF`。
  - 自动化测试：全量 **117/117 通过**（16.705 s，`logs/_net01_unittest_proxyfix.log`，含系统代理绕过回归）。
  - 真机接口与鉴权：`/` 返回 200、16,262 字节（保留“测九点”、`autoPoints`、`measure` 与 `/status` 轮询）；`/capture` 无访问码 401、带访问码 200（800×600 JPEG，24,714 字节，约 2.01 s）；`/still` 带访问码 200（1600×1200 JPEG，118,465 字节，约 5.84 s）；`/status` 正常返回非敏感 JSON。
  - 稳定性：18:18:47–18:50:17 连续采样 1,890 秒（31.5 分钟），64/64 次 `/status` 成功、0 失败；`uptime_s` 48→1,927，`boot_id` 全程不变（无重启）；`network_mode=sta`、`wifi_state=connected`、`sta_connected=true`、`ap_active=false`、`camera_ready=true`、`mdns_started=true` 全程不变；RSSI −52～−24 dBm；`free_heap` 7,783,528～7,783,916 字节、`free_psram` 7,616,424 字节，无持续下降；`captures_ok=2`、`captures_fail=0` 全程不变；请求耗时（排除首次主机名解析 11,183.8 ms）最小 70.5 ms、中位 92.0 ms、最大 187.1 ms。
  - 断电重启自动重连：用户切断 USB 供电再上电后，`reset_reason_name=POWERON`、`boot_id` 变为 `4281973982`；约 190 秒（`uptime_s=190`）与约 326 秒两次复查均为 `firmware=NET01-1.0.2`、`network_mode=sta`、`wifi_state=connected`、`sta_configured=true`、`sta_connected=true`、`ap_active=false`、局域网地址不变、OV2640 就绪、`mdns_started=true`、`captures_fail=0`，无需重新配网。
  - 系统代理问题：Windows 系统代理曾把局域网请求拖慢到每请求约 4.6–5 秒；电脑端统一显式绕过系统代理（`ProxyHandler({})`）后 `/status` 直连约 98–105 ms；仅改电脑端，无需重新烧录（见 D-025）。
  - mDNS：`phonebot.local` 可解析、可访问；但 Windows 主机名解析耗时波动（约 2.9–14 秒），报告已如实记录；局域网 IP 直连为稳定备用路径。
  - S02 回归：未修改 `host/vision/screen_detector.py` 与九点校准算法；页面九点功能保留；S02-A 历史 27/27、平均 1.82 px、最大 4.75 px、最小 0.49 px 原样保留（本轮未重新做人工九点点击）；S02-B 19 项测试通过，既有 4 张实拍冒烟均检出（B01 质量 97.56 / 71.2 ms、B03 94.83 / 61.8 ms、B05 74.58 / 108.7 ms、B09 95.46 / 74.4 ms）。
  - 报告：`reports/NET01-network-v1.md`（19,388 字节，`**状态：通过**`，SHA-256 `6FA87839AA84215A0A0CBAEB32CCB0ADC8F7CC9AAF00AEB9F3DC7C86F5619E91`）本地检查通过并已同步 GitHub；远端核验 Commit `80a25de4963dd6b2dc04e4d67be50cabbf25529a`；链接 `https://github.com/yuxinLi2007/PhoneBot/blob/80a25de4963dd6b2dc04e4d67be50cabbf25529a/reports/NET01-network-v1.md`；本地回执 `reports/_receipts/NET01-network-v1.md.txt`。
  - **NET-01 通过验收。** 下一步恢复 S03 独立新实拍验收。
- 背景：旧版纯 AP 热点会让电脑断网，Codex 云端模型随即出现 502；2026-12-29 起暂停 S03，优先升级为 STA 主模式 + AP 备用配网。电脑全程不切 Wi-Fi。
- 固件（新增 `eye_wifi/main/phonebot_net.c`、`phonebot_net.h`）：STA 连接家庭 2.4 GHz 路由器 + DHCP；NVS（`phonebot_net` 命名空间）保存 Wi-Fi 配置、备用 AP 凭据与访问码；重连退避 2–15 s、单次尝试超时 30 s、启动约 15 s 未连上开备用 AP、断线约 20 s 开备用 AP、STA 恢复约 5 s 关备用 AP；网络失败不重启；mDNS `phonebot.local`；串口命令 `phonebot-status/token/ap/provision/reconnect/clear-wifi`；启动与 `/status` 记录复位原因。
- 固件（`camera_main.c`、`index.html`、新增 `setup.html`）：新增 `/status`（公开非敏感 JSON）、`/setup`、`POST /api/wifi`（仅备用 AP 网段可访问）；`/capture`、`/still` 增加 `X-PhoneBot-Token` 访问码（缺失/错误返回 401）；`/` 保持公开；摄像头引脚、UXGA、质量、800×600 预览 / 1600×1200 原图路径与九点 JS 算法未改。
- 电脑端：新增 `host/network/device.py`（手动 URL > mDNS > 上次地址 > 显式旧 AP 兼容；缓存 `data/network/device.json` 不含访问码/密码；`/status` 探测、超时、在线检测、重连；局域网 HTTP 请求显式绕过 Windows 系统代理）；重写 `host/ocr/camera_client.py`（删除 `192.168.4.1` 硬编码，访问码来自参数或 `PHONEBOT_TOKEN`，401 → `AUTH_REQUIRED`，用 `boot_id` 统计重启）；更新 `capture_session.py`、`s03_capture.py`、`s03_debug.py`、`tools/s02b_capture_full.bat`、`host/tools/wifi_ctrl.py`（禁止切 Wi-Fi）；`tools/phonebot_report.py` 支持 `NET01`–`NET09` 报告名。
- 历史版本与排错（保留）：
  - **NET01-1.0.0**（17:01 烧录）：暴露 `/setup` 403 缺陷；根因为 IPv6 双栈套接字对 IPv4 客户端返回 IPv4-mapped 地址、旧判断只认 `AF_INET`；1.0.1 修复。
  - **NET01-1.0.1**（17:24 烧录）：手机经备用热点在 `http://192.168.4.1/setup` 配网成功；暴露“STA 实际已连但状态缓存永远为假、备用热点约 20 s 开关一次”缺陷；根因为关闭备用 AP 时清空了 STA 缓存，而 ESP-IDF v5.4 保留了 STA 关联、不会再来 `GOT_IP` 事件；1.0.2 以每秒最多一次驱动/协议栈对账（`reconcile_sta_state()`）修复（见 D-024）。
  - 1.0.0 的 `eye_wifi.bin` 1,007,472 字节（SHA-256 `AC130168EDB245DD5A617245A380E433B8077EC2528560C2B18EE4BAA1947B07`）、1.0.1 的 1,007,680 字节（SHA-256 `73F5D5F30D42F76600D3633943AC032BFAE18AA7978F1624F6C663FDC0F6CE61`）均为历史，已被 1.0.2 覆盖。
- 备份：烧录前旧 AP 固件已快照到 `backup\eye_wifi_AP_before_NET01_20261229_155704\`（bootloader 0x0、partition-table 0x8000、eye_wifi.bin 0x10000 + SHA-256 清单 + 恢复说明 `RESTORE_eye_wifi_AP_20261229_155704.md`），可恢复。
- 本轮未切电脑 Wi-Fi、未操作 SD 卡、未修改 eFuse 或安全配置；S03 已完成成果全部保留，现恢复 S03 独立新实拍验收。

### S01 / S02 / S03 既有成果（保留）

- S01 全部验收检查已通过，共 8/8 项：PSRAM、OV2640、JPEG 采集、热点、HTTP、手机预览、连续帧数、遮挡与暂停/继续、独立高清原图保存。
- 已查清原开发板运行的是 `memory_pendant`，不是 `eye_wifi`；该固件不匹配问题已通过“完整备份 → 回读校验 → COM5 烧录 `eye_wifi`”解决。
- 已用 esptool 只读确认：ESP32-S3 rev v0.2、8 MB Flash、Secure Boot Disabled、Flash Encryption Disabled、`SPI_BOOT_CRYPT_CNT=0x0`。
- 已完整备份原 8 MB Flash 并通过 `verify_flash` 回读校验；备份与本地恢复说明均未上传。
- 已执行 `idf.py -p COM5 flash monitor` 烧录 `eye_wifi`；未执行 `erase-flash`，未修改 eFuse/安全配置，未操作 SD 卡。
- 手机实测：页面显示 800×600 预览；30 秒内帧计数从 0 增至 272，平均 **9.07 帧/秒**；遮挡/移开、暂停/继续、保存并打开原图均正常；手机会话约持续 511 秒，未观察到 panic、内存错误或异常重启。
- 源码已确认：`/capture` 为 800×600、质量 12 的实时预览；`/still` 为 1600×1200、质量 10 的独立高清原图。本轮未修改 `eye_wifi` 源码。
- 正式报告 `reports/S01-camera-v1.md` 已生成、检查、上传并核验。
- S02（带标记九点图）三位置实测完成：手机浏览器页面三次都显示 1600×1200 原图、9/9 命中、无橙色十字（位置 1 原位、位置 2 向左移动、位置 3 向右移动）。
- 新增本地复核工具 `tools/verify_calibration.py`（按 `main/index.html` 原阈值把 `colorType/autoPoints/mapFor/measure` 移植到 Python），对三张原图做离线复核：27/27 点满足命中判定，每位置平均误差 1.47 / 2.64 / 1.35 px，最大误差 2.05 / 4.75 / 2.02 px；复核数据在 `logs/s02_calibration_measure_20261229.json`（仅本地）。
- S02-A 未修改 `eye_wifi` 源码，未重新烧录；当时普通手机界面检测尚未实现，随后由 S02-B 完成并通过（见下）。
- **S02-B（无标记普通手机屏幕检测）已完成并通过离线验收**：`host/vision/screen_detector.py` 等电脑端 OpenCV 传统视觉实现；12 张 1600×1200 实拍照片（人工标注四角 GT）全部检出，IoU ≥ 0.90 为 **10/12**，平均角点误差 **25.75 px**（2.38% 对角线），单张耗时中位 63.8 ms、最大 111.8 ms；失败案例 B05（IoU 0.864）、B08（IoU 0.831）已如实记录。
- 合成自测样本 12 正 + 3 负：正样本 12/12 命中，负样本 3/3 正确拒绝（`ASPECT_REJECTED` / `BLANK_REJECTED`），平均误差 11.04 px；合成结果不计入实拍验收成绩。
- 单元/集成测试 19/19 通过（`host/tests/test_s02b_units.py`）。
- S02 全程未修改 `eye_wifi` 源码、未重新烧录、未操作 SD 卡。

- **S03（OCR 文字识别与目标定位）开发中、因 REPO-01 暂停独立新实拍验收，尚未验收**：
  - 已完成电脑端实现：`host/ocr/`（mapping / preprocess / ocr_engine / pipeline / target_search / camera_client / visualize / acceptance）、`host/ui/s03_debug.py`（本地可视化调试台）、`host/tools/s03_accept_page.py`（验收测试页）、`host/tools/s03_capture.py`（引导式新实拍）、`host/ui/s03_region_label.py`（人工可点击区域标注）、`host/tools/s03_eval.py`（离线验收评测）以及 4 个一键 `.bat`（`tools/s03_debug.bat`、`s03_capture.bat`、`s03_region_label.bat`、`s03_eval.bat`）。
  - OCR 方案：RapidOCR 1.4.4 + ONNX Runtime 1.20.1（CPU 本地推理，`onnxruntime` 必须锁 1.20.1）；模型 PP-OCRv4 检测/识别 + v2 方向分类，共 16,189,007 字节；见 `docs/DECISIONS.md` D-017。
  - 流水线：S02-B 屏幕检测 → 透视矫正 → 水平翻转成“可读方向”（D-016）→ 尺寸保护 → RapidOCR → 每行文字三套坐标（`camera_px` / `rect_px` / `screen_norm`）；未修改 S02 已验收的 `host/vision/screen_detector.py` 与 `host/vision/coordinates.py`。
  - 目标搜索（S03-B）：完全 / 包含 / 模糊（相似度 ≥ 0.72）三级匹配；`not_found`、`needs_choice`、`low_confidence_rejected`（OCR 分数 < 0.55）、`pending_confirmation` 四种安全出口都不输出未经确认的点击坐标；点击区域按列表行 / 桌面图标 / 顶部标题分别推断（D-019）。
  - 调试集（`data/s02b/eval12`，已参与调参，**不是验收成绩**）：12/12 屏幕检出、12/12 OCR 非空；总耗时均值 2287 ms、中位 2098 ms、最大 4612 ms（结果在 `data/s03/debug_eval12_20261229/`，仅本地）。
  - 自动化测试：6 个测试模块共 **84/84 通过**（14.2 秒），其中 S03 相关 65 项（`test_s03_units` 24、`test_s03_debug` 4、`test_s03_acceptance` 11、`test_s03_tools` 13、`test_s03_eval_tool` 13），S02-B 回归 19 项。
  - 本轮修复 `host/tools/s03_eval.py` 的 `_summarize` 真实 Bug：受控低置信度结果没有进入统计，导致 `low_confidence_controlled` 恒为 0/0、`overall_pass` 恒为 False；已修复、补回归测试，并用真实 OCR 流水线冒烟确认生效（D-021）。
  - **未完成 / 待验收**：独立新实拍（A01–A11）、人工可点击区域标注、`s03_eval` 正式评测、`reports/S03-ocr-v1.md` 均未做；`s03_debug` / `s03_region_label` 网页只做过 HTTP 接口与工作流自动化测试，未由真人在浏览器中逐步操作过；S03 开发期间（NET-01 之前）未打开 COM5、未切 Wi‑Fi、未烧录、未操作 SD 卡。
  - S03 开发全程未打开 COM5、未切换电脑 Wi‑Fi、未烧录、未操作 SD 卡；`eye_wifi` 源码未改动。

## 2. 本机环境

| 项目 | 实际状态 |
| --- | --- |
| 操作系统 | Windows 11 家庭版中文版，版本 10.0.26300，64 位 |
| CPU / 内存 | Intel Core Ultra 5 125H，14 核 18 线程 / 约 32 GB |
| GPU | Intel Arc Graphics；另有 GameViewer 虚拟显示适配器 |
| 项目根目录 | `<工作区>` |
| 固件工程 | `eye_wifi` |
| ESP-IDF | `C:\Espressif\frameworks\esp-idf-v5.4.3`，`v5.4.3-dirty` |
| ESP-IDF 初始化 | 官方 `export.ps1` 可加载；项目脚本 `tools/init-idf.ps1` 设置 `IDF_TARGET=esp32s3`；已在 PS7 与 Windows PowerShell 5.1 验证 |
| 系统 Python | Python 3.11.7（具体解释器路径属于本机配置，不写入仓库） |
| ESP-IDF Python | `C:\Espressif\python_env\idf5.4_py3.11_env`，Python 3.11.2，含 pyserial 3.5、esptool 4.10.0 |
| Git | Git 2.53.0.windows.1，已配置用户 `yuxinli` |
| GitHub CLI | `gh` 2.101.0，已登录账号 `yuxinLi2007`，具备 `repo` 权限 |
| 电脑端虚拟环境 | `.venv`（Python 3.11.7，独立于 ESP-IDF 环境） |
| S03 OCR 依赖 | `rapidocr-onnxruntime 1.4.4`、`onnxruntime 1.20.1`（锁定）、`opencv-python 5.1.0.95`、`numpy 2.4.6`、`pillow 13.0.0`、`shapely 2.2.0`、`pyclipper 1.4.0`、`PyYAML 6.0.5` |
| NET-01 网络依赖 | 固件新增 `espressif/mdns` 组件（构建解析为 1.16.1）；电脑端仅用 Python 标准库（urllib/socket/struct/json），未新增 pip 依赖 |

## 3. 当前工程分析（`eye_wifi`）

- 工程目标：ESP32-S3-EYE V2.2 摄像头 + Wi-Fi（STA 主 + AP 备用）+ HTTP 图传/状态/配网，不含麦克风、LCD 显示、云端或机械控制（NET-01 起）。
- 构建配置：`CONFIG_IDF_TARGET="esp32s3"`、8 MB Flash、DIO、8 MB Octal PSRAM、`SINGLE_APP_LARGE` 分区表（nvs 0x9000 / 24 KB、phy_init 0xf000 / 4 KB、factory 0x10000 / 1500 KB）、USB Serial/JTAG 控制台。
- 摄像头配置：OV2640；XCLK 20 MHz；JPEG；2 个 PSRAM 帧缓冲；启动先配置 UXGA 1600×1200、质量 10（NET-01 未改动）。
- 网络服务（NET-01，`main/phonebot_net.c/.h`）：STA 主模式 + AP 备用配网；NVS 命名空间 `phonebot_net` 保存 `wifi_ssid`、`wifi_pass`、`ap_ssid`、`ap_pass`、`api_token`（当前未启用 Flash/NVS 加密，明文存储，见 D-023）；重连退避 2–15 s、单次尝试超时 30 s、启动约 15 s 未连上或断线约 20 s 开备用 AP、STA 恢复约 5 s 关备用 AP；mDNS `phonebot.local`；不因网络失败重启。
- 备用 AP：`PhoneBot-XXXX` + 随机密码（首次生成后存 NVS）、WPA2、信道 6、最多 1 个客户端。
- HTTP 路由：`/`（中文控制页面，公开）、`/capture`（800×600 预览 JPEG，质量 12，需 `X-PhoneBot-Token`）、`/still`（1600×1200 原图，质量 10，需访问码）、`/status`（公开非敏感 JSON）、`/setup` 与 `POST /api/wifi`（仅备用 AP 网段客户端）。
- 串口命令：`phonebot-status`、`phonebot-token`、`phonebot-ap`、`phonebot-provision`、`phonebot-reconnect`、`phonebot-clear-wifi`。
- 网页：`main/index.html` 循环拉取 `/capture`、访问码输入（只存浏览器 localStorage）、401 提示、轮询 `/status`、暂停/继续、保存 1600×1200 JPEG、九点测试；`main/setup.html` 为手机首次配网页。
- 九点算法只针对 `target.png` 的四角红/绿/蓝/黄色块与九个黑圆（未改动）；普通手机界面检测在电脑端 `host/vision/screen_detector.py`（未改动）。
- 编译产物：
  - **NET01-1.0.0**（历史版本，已被后续版本覆盖）：`eye_wifi.bin` 1,007,472 字节（0xf5f70），SHA-256 `AC130168EDB245DD5A617245A380E433B8077EC2528560C2B18EE4BAA1947B07`。曾通过 COM5 烧录（`logs/net01_flash_20261229.log`）。
  - **NET01-1.0.1**（历史版本，已被 1.0.2 覆盖）：`eye_wifi.bin` 1,007,680 字节（0xf6040），SHA-256 `73F5D5F30D42F76600D3633943AC032BFAE18AA7978F1624F6C663FDC0F6CE61`；曾于 17:24 通过 COM5 烧录（`logs/net01_1_0_1_flash_20261229.log`）。
  - **NET01-1.0.2**（当前运行版本，已烧录并通过验收）：`eye_wifi.bin` 1,007,968 字节，SHA-256 `65F66EF84213D193F3CC05216F7681EBB93DDFFB5B84949D771E914E23676EFF`；已按用户确认于 2026-12-29 约 18:00 通过 COM5 烧录（`logs/net01_1_0_2_flash_20261229.log`）。
  - 烧录前旧版纯 AP 固件（890,464 字节，SHA-256 `4B42E16B6FA73F7708380B413A5BAE0C7B0E75A7E72F36E4AEB96E1FBB2EBEF7`）已快照到 `backup\eye_wifi_AP_before_NET01_20261229_155704\`，可随时恢复。

## 4. 开发板真实运行状态（COM5）

> 说明：板上当前运行 **NET01-1.0.2**（2026-12-29 约 18:00 由用户确认后通过 COM5 烧录，三分区 `Hash of data verified`；已通过全部验收；用户断电重启后 `reset_reason_name=POWERON`，STA 自动重连成功、备用热点保持关闭）。以下标注“旧版纯 AP”的记录是 2026-12-28～29 S01/S02/S03 期间的验收数据，供对照保留。

- 已确认 `COM5` 对应 ESP32-S3-EYE 的 USB Serial/JTAG，芯片为 ESP32-S3 (QFN56) revision v0.2，8 MB PSRAM、8 MB Flash。
- 当前运行状态（2026-12-29 19:12 复查）：`firmware=NET01-1.0.2`、`network_mode=sta`、`wifi_state=connected`、`sta_configured=true`、`sta_connected=true`、`ap_active=false`、`ip=<开发板局域网IP>`、`rssi=-30`、`camera_ready=true`、`camera_sensor=OV2640`、`mdns_started=true`、`uptime_s=326`、`free_heap=7,783,896`、`free_psram=7,616,424`、`boot_id=4281973982`、`reset_reason_name=POWERON`、`captures_ok=0`、`captures_fail=0`；`/status` 直连约 107.6 ms。
- 原板载固件 `memory_pendant` 已完整备份到本机 `backup\memory_pendant_before_eye_wifi_20261228_232701.bin`：
  - 大小：8,388,608 字节（0x800000）
  - SHA-256：`B861C30CF3FAE9B1AED3503E18C73B93F3BCE1EC627FB85ADF2F85CFAB1D3A0E`
  - `verify_flash 0 <备份文件>` 回读校验通过，摘要一致
  - 本地恢复说明：`backup\RESTORE_memory_pendant_20261228_232701.md`
- 已烧录 `eye_wifi`（bootloader、应用、分区表），esptool 对每段写入均报告 `Hash of data verified`。
- 烧录后串口实际输出：
  - ESP-IDF `v5.4.3-dirty`，PSRAM 池 8,388,608 字节；
  - `camera: Detected OV2640 camera`，`cam config ok`；
  - `PhoneBot: CAMERA OK 1600x1200 JPEG 39327 bytes`；
  - SoftAP 启动，DHCP server 提供 `192.168.4.1`；
  - HTTP 页面和预览路径实测正常，串口持续输出 `CAPTURE view 800x600 JPEG`；
  - `/still` 实测输出 `CAPTURE still 1600x1200 JPEG 110949 bytes, send 111 ms`。
- S01 测试期间开发板重启过一次，热点按设计自动更换凭据；重新连接后完成全部验收。
- 2026-12-29 00:28–00:29 左右（由串口 uptime 反推，精确时刻未记录）开发板再次重启（累计第 2 次观察到意外重启），热点凭据按设计更换；用户从串口读取新凭据后完成 S02 三位置实测。热点名称和凭据只用于现场，不写入文档或 GitHub。
- 2026-12-29 约 01:45–01:47（由串口 uptime 反推）用户连接热点失败时发现热点凭据已变化，串口重新输出启动完成信息，判定为**累计第 3 次**意外重启；仍无 panic 或内存错误，原因未定，见 `docs/S02B-hardware-stability.md`。
- 正式测试结束后手机客户端已正常断开；COM5 串口监视器持续运行，至 2026-12-29 03:40 左右 uptime 约 6,554,651 ms（约 109 分钟），每 12 秒输出一次 `CAMERA OK` 心跳，未见 panic、看门狗或内存错误。

## 5. 编译与测试

| 检查项 | 实际结果 | 结论 |
| --- | --- | --- |
| `idf.py build`（`eye_wifi`，ESP32-S3） | `Project build complete.`；`eye_wifi.bin` 890,464 字节；应用分区剩余 42% | 编译通过 |
| COM5 设备枚举 | ESP32-S3 USB Serial/JTAG，Status OK | 通过 |
| 安全配置只读检查 | Secure Boot Disabled；Flash Encryption Disabled；SPI_BOOT_CRYPT_CNT=0x0 | 通过 |
| 原 Flash 完整备份 | 8,388,608 字节；`verify_flash` digest matched | 通过 |
| 烧录 `eye_wifi` | `idf.py -p COM5 flash monitor` 完成，写入哈希校验通过 | 通过 |
| PSRAM/OV2640/JPEG 启动自检 | PSRAM 8 MB；OV2640；首帧 1600×1200 JPEG 39,327 字节 | 通过 |
| WiFi AP/HTTP 初始化/地址 | SoftAP、DHCP、HTTP 注册成功；OPEN 地址 `http://192.168.4.1/` | 通过 |
| 手机浏览器实时画面 | 页面正常打开并显示 800×600 预览；串口记录 `CAPTURE view 800x600 JPEG` | 通过 |
| 连续 30 秒帧数记录与平均帧率 | 起始 0 帧，30 秒后 272 帧；平均 9.07 帧/秒 | 通过 |
| 遮挡/移开画面变化 | 用户现场确认画面随遮挡变化并恢复 | 通过 |
| 暂停/继续、保存并打开 1600×1200 原图 | 用户现场确认暂停/继续正常；原图 110,949 字节并可打开 | 通过 |
| 连续运行稳定性 | 手机会话约持续 511 秒，持续返回预览帧，无 panic 或异常重启 | 通过 |
| S02-B 实拍屏幕检测（12 张） | 12/12 检出；IoU ≥ 0.90 为 10/12；平均误差 25.75 px | 通过 |
| S02-B 负样本拒绝（3 张） | 3/3 正确拒绝，无误检 | 通过 |
| S02-B 合成正样本（12 张） | 12/12 命中；平均误差 11.04 px，IoU ≥ 0.90 为 9/12 | 自测通过 |
| S02-B 单元/集成测试 | 19/19 通过 | 通过 |
| S03 全量自动化测试（6 个模块，含 S02-B 回归 19 项） | 84/84 通过（14.2 秒） | 通过 |
| S03 eval12 调试评测（已参与调参，非验收） | 12/12 屏幕检出、12/12 OCR 非空；总耗时均值 2287 / 中位 2098 / 最大 4612 ms | 仅调试 |
| S03 真实 OCR 流水线冒烟（调试集 2 张 + 假 GT，临时目录已清理） | 正样本流程走通；受控低置信度返回 `low_confidence_rejected` 且无坐标、统计 1/1 计入；`overall_pass=False` 因样本与 GT 均为临时构造（预期） | 冒烟通过，非验收 |
| NET-01 1.0.2 全量自动化测试（含代理绕过回归） | 117/117 通过（16.705 s，日志 `logs/_net01_unittest_proxyfix.log`） | 通过 |
| NET-01 1.0.2 `idf.py build`（`eye_wifi`，ESP32-S3） | `Project build complete.`，0 警告；`eye_wifi.bin` 1,007,968 字节，SHA-256 `65F66EF84213D193F3CC05216F7681EBB93DDFFB5B84949D771E914E23676EFF`；日志 `logs/_net01_build_0102.log` | 编译通过 |
| NET-01 1.0.2 烧录（`idf.py -p COM5 flash`，用户确认后执行） | 三段均 `Hash of data verified`；未 `erase-flash`、未用强制参数；日志 `logs/net01_1_0_2_flash_20261229.log` | 通过 |
| NET-01 1.0.2 板上接口与鉴权 | `/` 200（16,262 字节，九点功能保留）；`/capture` 401/200（800×600 JPEG，24,714 字节）；`/still` 200（1600×1200 JPEG，118,465 字节）；`/status` 正常且无凭据 | 通过 |
| NET-01 1.0.2 32 分钟稳定性采样 | 18:18:47–18:50:17，1,890 s（31.5 分钟），64/64 成功、0 失败；无重启；`free_heap` 7,783,528～7,783,916 B、`free_psram` 7,616,424 B 无持续下降 | 通过 |
| NET-01 1.0.2 断电重启自动重连 | 用户断电重启后 `reset_reason_name=POWERON`、`boot_id` 变化；`sta_connected=true`、`ap_active=false`、局域网地址不变，无需重新配网 | 通过 |
| NET-01 1.0.2 mDNS | `phonebot.local` 可解析可访问；Windows 主机名解析耗时约 2.9–14 s 波动；IP 直连约 98–105 ms 为稳定备用 | 通过（带限制） |
| NET-01 历史版本（1.0.0 / 1.0.1） | 1.0.0 `/setup` 403 → 1.0.1 修复；1.0.1 STA 状态缓存缺陷 → 1.0.2 修复 | 已修复并被 1.0.2 覆盖 |

## 6. S02 九点自动校准实测记录

> 数据来源：用户 2026-12-29 00:31–00:33 在手机浏览器三次点击“测九点”的页面截图，以及下载到本机下载目录的三张 1600×1200 原图。原图只在本机保存，未上传。

### 6.1 测试条件

- 目标图：`eye_wifi/target.png`（1080×1920），四角红/绿/蓝/黄色块 + 九个黑圆。
- 网页点“测九点”会先取一张 1600×1200 的 `/still` 原图，再在浏览器内按 `colorType → autoPoints → mapFor → measure` 计算。
- 位置 1 = 原位；位置 2 = 向左移动；位置 3 = 向右移动；每次移动后重新点“测九点”。
- 位置 2 相对位置 1 在画面中水平左移约 473 px（按四角色块中心）；位置 3 与位置 1 接近，但四角色块中心位移约 2–57 px，存在轻微旋转/缩放。

### 6.2 实测结果（页面 + 离线复核）

| 位置 | 页面结果 | 橙色十字 | 离线复核命中 | 平均误差 | 最大误差 | 最小误差 | 平均黑圆半径 r | 误差/半径（平均 / 最大） |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 位置 1（原位） | 9/9 | 无 | 9/9 | 1.47 px | 2.05 px | 0.79 px | 58.8 px | 2.50% / 3.50% |
| 位置 2（向左移动） | 9/9 | 无 | 9/9 | 2.64 px | 4.75 px | 0.97 px | 57.3 px | 4.63% / 8.48% |
| 位置 3（向右移动） | 9/9 | 无 | 9/9 | 1.35 px | 2.02 px | 0.49 px | 56.6 px | 2.39% / 3.59% |
| 合计 | 27/27 | — | 27/27 | 1.82 px | 4.75 px | 0.49 px | — | — |

- 命中判定（源码）：`误差 ≤ 0.5 × 局部半径 r`；三次的 0.5r 阈值约 27–30 px，实测最大误差 4.75 px 远低于阈值。
- 三张原图均为 1600×1200 JPEG；本地复核使用 Pillow 解码、scipy 连通域，按 `index.html` 原阈值和判定逐行移植，页面“9/9 命中”与离线复核一致。
- 本地 Python 移植算法耗时约 0.18–0.21 秒/张（3 张共测一次，波动属正常；仅作参考，页面未显示耗时，浏览器端耗时未测量）。

### 6.3 四角色块中心（离线复核，单位 px）

| 位置 | 红 | 绿 | 蓝 | 黄 |
| --- | --- | --- | --- | --- |
| 位置 1 | (1207.6, 152.7) | (756.6, 146.2) | (728.9, 1027.5) | (1182.9, 1046.7) |
| 位置 2 | (734.0, 156.3) | (284.5, 139.3) | (291.0, 1026.7) | (738.3, 999.4) |
| 位置 3 | (1192.9, 179.3) | (754.5, 163.6) | (767.6, 1084.5) | (1198.0, 1047.7) |

### 6.4 S02-B 无标记普通手机屏幕检测（已完成，离线验收通过）

- 样本：`data/s02b/eval12` 共 12 张 1600×1200 实拍照片（亮屏桌面、设置页、深色界面、左右移动、旋转、倾斜、两张补充场景），四角 GT 由 `host/ui/label_tool.py` 人工点击显示区内侧直边交点得到。
- 结果：12/12 检出；IoU ≥ 0.90 为 10/12（均值 0.92，最小 0.83）；平均角点误差 25.75 px（中位 22.14，最大 49.73），单角最大误差 70.32 px（B05）；耗时最小 38.2、中位 63.8、均值 63.0、最大 111.8 ms。
- 失败案例：B05_dark_1.jpg（IoU 0.864，暗屏弱梯度）、B08_shift_right.jpg（IoU 0.831，Canny 边缘支持度对 Canny 候选有评分偏好）。
- 合成样本 12 正 + 3 负：正 12/12、负 3/3 正确拒绝，平均误差 11.04 px。
- 本轮没有修改 `eye_wifi` 源码，也没有重新烧录；浏览器端算法耗时仍未测量（页面未显示）。


### 6.5 S03 OCR 调试集结果（调试样本，非正式验收）

- 样本：`data/s02b/eval12` 的 12 张 1600×1200 实拍（**已参与 S03 参数选择，只能当调试集**）；脚本 `host/tests/eval_s03.py`，输出 `data/s03/debug_eval12_20261229/`（仅本地）。
- 结果：屏幕检出 12/12，OCR 非空产出 12/12；每张识别行数 5～15 行；总耗时均值 2287.49 ms、中位 2097.55 ms、最小 1556.34 ms、最大 4612.22 ms（其中 OCR 推理均值 2205.18 ms）；预热一次 2337.68 ms（丢弃）。
- 说明：这是“能不能跑通”的调试统计，不是 OCR 准确率，也不是目标定位成功率；正式指标必须用独立新实拍 + 人工可点击区域 GT 由 `host/tools/s03_eval.py` 统计（D-020 / D-021）。
- 本轮无新增真实手机实拍：S03 开发未打开 COM5、未切 Wi‑Fi。

## 7. 报告与 GitHub 状态

- **REPO-01（2026-12-29）**：已通过验收；受测代码提交 `5317285` 已完成本机与 GitHub 远端克隆验证、测试与固件干净构建；PR #1 已以普通 merge 合并到 `main`（merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`）；远端 `main` 98 个已跟踪文件与本地逐 blob 一致，`main` 回归 117 项中 115 通过、2 跳过、0 失败。正式报告 `reports/REPO01-migration-v1.md` 已升级为“通过”。
- REPO-01 正式报告链接：`https://github.com/yuxinLi2007/PhoneBot/blob/main/reports/REPO01-migration-v1.md`（合并后状态为“通过”；第二台实体电脑验证尚未发生）。
- 正式报告：`reports\S01-camera-v1.md`，状态 `**状态：通过**`，大小 9,247 字节。
- 本地 SHA-256：`709EDF04A238BC9AE45774B086A91504FE0844403F84CBD6CD2BD828A6F72B30`。
- 已通过 `tools/phonebot_report.py` 离线检查与人工脱敏复核，并上传至私有仓库 `yuxinLi2007/PhoneBot`。
- 远端 `main` 已核验 Commit：`7ffb89f66e655c0220302d0ad3fd80b879e573e9`（`docs: record S01-camera-v1.md`）。
- 报告链接：`https://github.com/yuxinLi2007/PhoneBot/blob/7ffb89f66e655c0220302d0ad3fd80b879e573e9/reports/S01-camera-v1.md`。
- 本地独立仓库工作副本 `phonebot-github` 已同步到同一 Commit。
- 旧草稿 `reports/S01-camera-draft.md` 仅作历史记录；正式验收结论以 `reports/S01-camera-v1.md` 为准。
- S02 正式报告：`reports\S02-calibration-v1.md`，状态 `**状态：通过**`，23,472 字节，已通过 `tools/phonebot_report.py` 本地检查与上传核验。
- 远端 `main` 已核验 Commit：`476906cb134ca76f6f0c1b4e42255c0c0ca3c589`（`docs: record S02-calibration-v1.md`）。
- S02 报告链接：`https://github.com/yuxinLi2007/PhoneBot/blob/476906cb134ca76f6f0c1b4e42255c0c0ca3c589/reports/S02-calibration-v1.md`。
- 本地独立仓库工作副本 `phonebot-github` 已快进同步到同一 Commit；本地回执 `reports/_receipts/S02-calibration-v1.md.txt`（不上传）。
- 旧草稿 `reports/S02-calibration-draft.md` 仅作历史记录（状态“待验收”），未上传。
- 备份文件、恢复说明、原始串口日志、当前热点名称/密码、访问码、私人照片和固件构建目录均未上传。
- NET-01 正式报告：`reports\NET01-network-v1.md`，状态 `**状态：通过**`，19,388 字节，SHA-256 `6FA87839AA84215A0A0CBAEB32CCB0ADC8F7CC9AAF00AEB9F3DC7C86F5619E91`。
- 已通过 `tools/phonebot_report.py` 本地检查（`LOCAL OK: NET01-network-v1.md 19388 bytes`）并上传至私有仓库 `yuxinLi2007/PhoneBot`；工具回执 `VERIFIED`。
- 远端 `main` 已核验 Commit：`80a25de4963dd6b2dc04e4d67be50cabbf25529a`（`docs: record NET01-network-v1.md`）。GitHub API 返回该文件 19,388 字节、blob SHA `725c9c4a6d68aa7b73ab92d2d5195c46cb4a3a51`，与本地原始字节一致；提交仅新增该报告 1 个文件（+200 行）。
- 报告链接：`https://github.com/yuxinLi2007/PhoneBot/blob/80a25de4963dd6b2dc04e4d67be50cabbf25529a/reports/NET01-network-v1.md`。
- 本地回执：`reports/_receipts/NET01-network-v1.md.txt`（不上传）。
- `phonebot-github` 本地克隆：本轮 `git fetch` 因 GitHub HTTPS 连接被重置未能快进；远端内容已通过 GitHub API 逐字节核验，待网络恢复后补做 `git fetch origin && git pull --ff-only`。
- 未上传备份固件、恢复说明、原始串口日志、热点完整名/密码、访问码、私人照片、构建目录或虚拟环境。

## 8. 当前问题与下一步

1. S01、S02、NET-01、REPO-01 均已通过，不需要用户补做 REPO-01 验收操作。下一步从 `main` 建立 `feat/s03-ocr`，恢复 S03 独立新实拍验收；S03 验收前不进入 S04。
2. 已记录的长期限制：旧版纯 AP 固件每次重启更换热点凭据、单客户端限制（NET-01 起备用热点凭据固定存 NVS、平时不再启用热点；当前 NET01-1.0.2 已通过验收）。
3. 历史累计 3 次原因未定意外重启（S01 期间 1 次；S02-A 实测前 1 次；约 01:45–01:47 1 次），串口均无 panic 或内存错误，原因未定，继续按 `docs/S02B-hardware-stability.md` 清单收集证据，不做归因。NET-01 已加复位原因记录；本轮 32 分钟稳定性采样无重启，用户断电重启为预期测试（`POWERON`，不计为意外重启）；1.0.2 烧录/串口操作中出现的 `USB` 复位为测试操作引起，同样不计入意外重启。
4. S02-B 遗留：B05、B08 两张在 IoU ≥ 0.90 下不合格；暗屏弱梯度；Canny 候选评分偏好；“外框 vs 显示区”GT 口径差异；仅一部手机/一种光照；仅离线评测，未接实时循环与浏览器端；无机械点击精度数据。
5. **NET-01 已完成（2026-12-29）**：1.0.2 已烧录并通过全部验收（接口与鉴权、mDNS、31.5 分钟稳定性 64/64、断电重启自动重连、117/117 测试、无凭据泄露）；正式报告 `reports/NET01-network-v1.md` 已上传核验。
6. 从合入后的 `main` 建立 `feat/s03-ocr` 恢复 **S03 独立新实拍验收**（需要用户配合，按六步指导法逐步说明）：① 手机与电脑连同一家庭 Wi‑Fi，电脑启动 `host.tools.s03_accept_page serve --port 8765`，手机浏览器依次打开浅色 / 深色 / 小字体三页；② 按 `docs/NETWORK.md` 用 `python -m host.network.device` 找到开发板局域网地址并设好 `PHONEBOT_TOKEN`（**不再切电脑 Wi‑Fi**）；③ 运行 `host.tools.s03_capture` 拍 A01–A11 共 11 张 1600×1200 原图；④ 运行 `host.ui.s03_region_label` 人工框出可点击区域并勾选“人工确认”；⑤ 运行 `host.tools.s03_eval` 生成新评测目录；⑥ 达到验收标准且用户确认后，写 `reports/S03-ocr-v1.md` 并上传核验。
7. S03 尚未验证的风险点：`host/ocr/camera_client.py` 的局域网访问码 + 系统代理绕过路径已在 NET-01 中用真实开发板冒烟（`/capture` 800×600、`/still` 1600×1200），但完整 S03 流水线尚未连接真实开发板端到端跑通；`s03_debug` / `s03_region_label` 网页只做过 HTTP 接口与工作流自动化测试，未由真人在浏览器里逐步点过；`target_search.py` 的“可点击区域”推断对真实测试页的命中率待实测；天然低置信度实拍能否复现 `low_confidence_rejected` 未知（若不复现如实记录，另用受控验证）。
8. 若后续阶段需要修改固件并重新烧录，必须在烧录前说明现有固件、目标固件、端口和命令，并取得用户明确确认；未经确认不烧录。电脑端任何脚本都不得自动切换电脑 Wi‑Fi（有测试守护）。

## 9. 预计剩余时间

- REPO-01 仓库改造与 Git 工作流：已完成并通过验收，PR #1 已合并、`main` 已核验；剩余 0 小时。
- NET-01 开发板局域网通信架构升级：已完成并通过验收，剩余 0 小时。
- S01：已完成，剩余 0 小时。
- S02（S02-A + S02-B）：已完成并通过，剩余 0 小时。
- S03 OCR 文字识别与目标定位：离线开发与自动化测试已完成；剩余主要是用户配合的独立实拍、人工标注与评测，预计 1–2 小时（视用户操作时间而定）。
- S04–S05（语音、联调）：按现有估算合计约 6–12 小时，后续按阶段实测结果动态修正。
