# PhoneBot 项目协作规则（Codex / 其他 AI 助手 / 人类开发者）

本文件是 PhoneBot 仓库的长期开发规则。**每次开始工作**（新对话、新电脑、新分支）先读：

1. 本文件 `AGENTS.md`；
2. `PROJECT_STATUS.md`（动态进度以它为准）；
3. `docs/DECISIONS.md`、`docs/GIT_WORKFLOW.md`；
4. `reports/README.md` 和最近一份正式阶段报告。

再检查本地真实文件、Git 状态（`git status`、当前分支、上游、最新提交）和硬件状态。**不得凭记忆或旧对话下结论。**

## 0. 当前状态（2026-12-29，REPO-01 已通过验收并合并 PR #1，main 已核验；下一步恢复 S03）

- **本仓库是 PhoneBot 唯一开发工作区。** 早期原工程目录只作为历史保留，不再在其中开发；
  旧报告克隆 `phonebot-github` 也不再使用。
- 已通过验收：**S01**、**S02**（S02-A 带标记九点校准 + S02-B 无标记普通屏幕检测）、**NET-01**（板端 `NET01-1.0.2`）、**REPO-01**（PR #1 已合并，`main` 已核验）。
- 开发中、**尚未验收**：**S03**（中文 OCR 与目标定位）。未开始：**S04**、**S05**。
- 当前任务：**REPO-01 已通过验收并完成合并**（PR #1，merge commit `2db4015dca276993178e109fd0cbe9ce0ec326e5`）。受测代码提交 `531728525081cda8d62960a1e20384ccf9370393` 已完成本机干净克隆与 GitHub 远端克隆两次 setup/demo/test/build-firmware 验证；远端 `main` 的 98 个已跟踪文件与本地逐 blob 一致，`main` 回归 117 项中 115 通过、2 跳过、0 失败；正式报告已升级为“通过”。**禁止直接推 `main`、禁止自动合并 PR**；下一步从 `main` 建立 `feat/s03-ocr` 恢复 S03 独立新实拍验收，S03 验收前不进入 S04。第二台实体电脑验证尚未发生。
- 固件版本以 `eye_wifi` 源码里的版本号与 `PROJECT_STATUS.md` 为准（当前 `NET01-1.0.2`）。未经用户明确确认，**不得烧录**。

## 1. 协作方式

- 使用中文交流。用户没有编程、嵌入式和 AI 基础，技术术语要附简短解释。
- 能通过电脑安全完成的工作直接执行：读代码、改代码、安装必要依赖、编译、测试、写文档、生成报告。
- 不要只给计划或只给代码让用户复制。需要用户操作时，严格按“六步指导法”（第 12 节）说明。
- 修改前先检查现有实现，优先复用已经验证通过的功能，不重复创建工程。
- 不得虚构编译、烧录、硬件、浏览器、模型或 GitHub 的结果。未测就写“未测试/待验收”，失败就写“未通过”。

## 2. 项目目标与阶段

- 项目：PhoneBot，智能手机物理操作机器人。长期参考 PhysiClaw 思路，最终加入语音、自动校准、无线充电、人工接管和机械结构。
- 当前只做**非机械部分 MVP**，按 S01 → S05 推进：
  - S01：ESP32-S3-EYE 摄像头、JPEG、Wi-Fi、浏览器实时预览。**已通过**。
  - S02：手机屏幕检测与九点自动校准。**已通过**。S02-A 带标记九点校准；S02-B 无标记普通手机屏幕检测。
  - S03：中文 OCR 与界面目标定位。**开发中，未验收**。
  - S04：中文语音交互。未开始。
  - S05：语音→定位→人工模拟点击→视觉复核的完整联调。未开始。
- 手机无需 Root、无需安装控制软件、不依赖 ADB；优先兼容 Android 和 iOS。
- 首版由用户手动点击并让摄像头复核，不自动操作支付、账号或删除数据等高风险动作。

## 3. 硬件与串口规则（重要）

- 当前硬件：ESP32-S3-EYE V2.2（ESP32-S3、OV2640、8 MB Flash、8 MB Octal PSRAM、板载麦克风、240×240 LCD）、Windows 电脑、一部智能手机、USB 数据线。
- 当前**没有**机械臂、电机、舵机、触屏笔、无线充电模块或独立主机。需要新增硬件时，先说明型号、原因、用途、预计价格和替代方案。
- **默认串口 `COM5`**（可用环境变量 `PHONEBOT_PORT` 覆盖）。如果 COM5 不存在或编号变化，先重新检测并告知用户，不得擅自操作其他串口设备。
- **未经用户明确确认，禁止烧录、擦除 Flash、运行 `erase-flash`、修改 eFuse/安全配置、恢复未知备份、操作 SD 卡、拍照。**
- 串口监控只读取日志，优先用 `idf.py -p COM5 monitor --no-reset`（本仓库脚本 `tools/init-idf.ps1`、`tools/open-phonebot-serial.ps1` 已封装）。打开串口仍可能触发复位，必须如实记录，不要把复位后的日志误当成此前状态。
- 板上 LCD 在 `eye_wifi` 固件中不显示属于已知设计，不要只凭 LCD 黑屏判断故障。
- **禁止自动切换电脑当前 Wi-Fi、禁止断开电脑互联网。** 采集与调试一律走局域网 STA（见 `docs/NETWORK.md`）。

## 4. 开发环境

- 系统：Windows 11；仓库根目录 = 本仓库克隆位置（`git rev-parse --show-toplevel`）。
- 固件工程：`eye_wifi/`（ESP-IDF v5.4.x，目标 `esp32s3`）。早期空工程 `eye_camera` 不在仓库内，也不必创建。
- ESP-IDF 默认路径 `C:\Espressif\frameworks\esp-idf-v5.4.3`，版本 `v5.4.3-dirty`（本机有本地定制，见 `docs/HANDOFF.md`）。换电脑用环境变量 `PHONEBOT_IDF_PATH` 指定自己的 ESP-IDF v5.4.x。
- 固件编译：
  ```powershell
  . .\tools\init-idf.ps1          # 加载官方 export.ps1 并设置 IDF_TARGET=esp32s3
  .\tools\build-firmware.ps1      # 只编译，永不烧录
  ```
- 电脑端 Python：**Python 3.11**，依赖固定在 `requirements.txt`，用 `.venv` 隔离：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1
  .\tools\demo.ps1
  .\tools\test.ps1
  ```
- 禁止：重装系统级 ESP-IDF、切换 Arduino 或 PlatformIO、改动系统全局环境变量、全局代理或 TLS 设置。
- Git / GitHub：账号 `yuxinLi2007`，私有仓库 `yuxinLi2007/PhoneBot`，默认分支 `main`。操作规范见 `docs/GIT_WORKFLOW.md`（第 13 节摘要）。

## 5. 系统架构与目录

- ESP32-S3-EYE（`eye_wifi/`）：OV2640 采集 → JPEG 编码 → Wi-Fi（STA 主 + AP 备用配网）→ HTTP 页面/图像/状态服务。
- Windows（`host/`）：OpenCV 屏幕检测、透视矫正、坐标映射、OCR（S03 现状）、可视化调试界面、采集与评测工具。
- 智能手机：展示真实界面或 `target.png`，执行人工点击，提供视觉反馈。

| 目录 | 作用 |
| --- | --- |
| `eye_wifi/main/camera_main.c` | 摄像头、HTTP 路由、启动流程、版本号 |
| `eye_wifi/main/phonebot_net.c/.h` | STA/AP 状态机、NVS 配网、mDNS、访问码、串口命令 |
| `eye_wifi/main/index.html`、`setup.html` | 预览与九点页面；手机首次配网页 |
| `eye_wifi/target.png` | S02-A 九点校准标记图（1080×1920） |
| `host/network/device.py` | 局域网设备发现、`/status` 探测、上传下载（统一绕过系统代理） |
| `host/vision/screen_detector.py` | S02-B 普通手机屏幕检测（已验收，勿随意改动） |
| `host/vision/coordinates.py` | 归一化坐标与单应性映射（S02-A/B 已用） |
| `host/ocr/` | S03 现状：映射、预处理、OCR 引擎、目标搜索、验收、可视化 |
| `host/ui/` | 调试台 `s03_debug`、人工标注 `s03_region_label`、叠加 `overlay`、调试报告 `debug_report` |
| `host/tools/` | `screen_demo`（无板演示）、S03 采集/评测工具、`capture_session` |
| `host/tests/` | 自动化测试 + 公开 fixture（`fixtures/s03_acceptance_page/`） |
| `tools/` | `setup.ps1`、`demo.ps1`、`test.ps1`、`build-firmware.ps1`、`init-idf.ps1`、`open-phonebot-serial.*`、`verify_calibration.py`、`phonebot_report.py` |
| `docs/` | `DECISIONS.md`、`NETWORK.md`、`GIT_WORKFLOW.md`、`HANDOFF.md`、`MODELS.md`、`S02B-hardware-stability.md` |
| `reports/` | 阶段验收报告与模板（历史报告保留原文，修订另发版本） |
| `.clinerules/` | 旧 Cline 规则入口，已与 `docs/GIT_WORKFLOW.md` 对齐 |

## 6. 当前 `eye_wifi` 实现要点（NET01-1.0.2）

- `camera_main.c`：`pin_xclk=15`、`sda=4`、`scl=5`、`d0..d7=11/9/8/10/12/18/17/16`、`vsync=6`、`href=7`、`pclk=13`；XCLK 20 MHz；JPEG；帧缓冲在 PSRAM；启动先 UXGA 1600×1200、质量 10、2 个帧缓冲。
- 网络（`phonebot_net.c`）：**STA 主模式**连接家里 2.4 GHz 路由器（NVS 命名空间 `phonebot_net` 保存配网信息）；启动约 15 s 连不上或断线约 20 s 才开备用热点 `PhoneBot-XXXX`（随机密码，WPA2，最多 1 个客户端）；STA 恢复约 5 s 后关闭备用热点；mDNS `phonebot.local`；**不因网络失败重启**。
- HTTP：`/`（页面，公开）、`/capture`（800×600 预览 JPEG，需 `X-PhoneBot-Token`）、`/still`（1600×1200 原图，需访问码）、`/status`（公开的非敏感 JSON）、`/setup` 与 `POST /api/wifi`（仅备用热点网段可用）。
- 串口命令：`phonebot-status`、`phonebot-token`、`phonebot-ap`、`phonebot-provision`、`phonebot-reconnect`、`phonebot-clear-wifi`。
- 安全现状：Secure Boot / Flash Encryption **未启用**，NVS 里的 Wi-Fi 密码与访问码是明文（只防掉电丢失，不防物理读取）。开启需要 eFuse 不可逆操作，**必须单独评审并经用户明确确认**。
- 九点：`target.png` 为 1080×1920，四角红/绿/蓝/黄标记 + 九个黑圆；该算法只针对标记图，**不能当成普通手机界面检测**。
- 当前没有自定义分区表：使用 IDF 的 `partitions_singleapp_large.csv`（nvs 0x9000 / 24 KB、phy_init 0xf000 / 4 KB、factory 0x10000 / 1500 KB），分区表偏移 0x8000。
- 每次修改都必须回到真实源码核对，不要只依赖本摘要。

## 7. 编译、测试与验收

- 编译成功只证明代码能构建，不等于板上运行成功，更不等于浏览器画面通过。
- 每个测试记录条件、预期、实际值、证据来源和结论；模拟/合成结果与真实实测分开写。
- 自动化测试入口：`.\tools\test.ps1`（等价于 `python -m unittest discover -s host/tests -v`）。
  当前基线：**117 项**，其中 2 项依赖本机私人实拍（`data/s02b/eval12/…`），没有私人样本时如实 `skipped`，不得伪造通过。
- S01 验收至少包含：识别 OV2640 和 PSRAM、采集 JPEG、浏览器显示画面、连续观察至少 30 秒、记录起止帧数并计算平均帧率、遮挡/移开后画面变化、暂停/继续、保存并能打开 1600×1200 JPEG。
- S02 必须分别记录“带标记九点图校准”（S02-A）和“普通手机界面检测”（S02-B）两项能力。
- S03 验收：独立新实拍（至少 10 张正样本）+ 人工确认可点击区域 GT；未达标准不得写“通过”。
- 不得用没有测量过的帧率、准确率、耗时或成功率填充报告。

## 8. 阶段报告与 GitHub 同步

- 正式报告命名：`reports/S01-camera-v1.md`、`S02-calibration-v1.md`、`S03-ocr-v1.md`、`S04-voice-v1.md`、`S05-demo-v1.md`；
  其他阶段：`NET01-…`、`REPO01-…` 等。修订升版本号并**保留历史原文**（勘误另发新版本，不覆盖旧文件）。
- 报告用 `reports/TEMPLATE.md` 结构。状态行单独一行，三选一：`**状态：通过**`、`**状态：待验收**`、`**状态：未通过**`。
- 报告必须覆盖：项目名称、阶段、版本、日期、实际耗时、目标、完成内容、软硬件环境、架构、技术/模型/数据集情况（未使用要写明）、文件变更、实现原理、命令、问题与原因、解决方案、测试方法、实测结果、性能指标、成功率、验收结论、遗留问题和下一阶段计划。自采测试样本不是训练集。
- 本地检查：在仓库根目录运行
  ```powershell
  .\.venv\Scripts\python.exe .\tools\phonebot_report.py REPO01-migration-v1.md
  ```
  打印 `LOCAL OK` 才可提交。
- **自 REPO-01 起，报告、源码、文档统一通过 Git 分支与 PR 同步**（见 `docs/GIT_WORKFLOW.md`）。
  `tools/phonebot_report.py --send` 已停用（会直接报错），不得再用 API 单独向 `main` 上传同一份文件。
- 未获得用户明确的源码同步授权前，保持本地提交，**不能把报告许可扩大成源码发布许可**。
- 上传授权范围（获准后）：脱敏阶段报告、项目进度文档、阶段验收结果、项目技术总结、以及**用户单独确认过的**源码/脚本。
- 禁止上传：真实手机实拍照片与标注、原始串口日志、Wi-Fi 密码/热点密码/访问码/令牌/私钥、私人信息、Flash 备份与恢复说明、上传回执、`.venv`、构建目录、第三方缓存、模型文件。
- 禁止 `git push --force`、未经确认的 `git reset --hard`、删除历史、修改仓库可见性、覆盖其他仓库。上传后必须核验远端内容与 Commit 编号，再报告链接；未核验不得说“上传成功”。
- 当前仓库为 Private。只允许面向 `yuxinLi2007/PhoneBot`，不要创建同名仓库或上传到公共位置。

## 9. 操作权限

- 可直接：读文件、创建/修改仓库内文件、检查环境、运行基础命令、**只编译不烧录**、串口只读检查、自动化测试、写文档和已授权范围内的报告（本地）。
- 必须先说明并获得确认：擦除 Flash、重新烧录固件、切换电脑 Wi-Fi、删除项目、修改系统全局配置、使用收费云服务、购买硬件、**推送源码或任何新文件到 GitHub**、上传个人图片、修改 GitHub 权限、操作 SD 卡、拍照。
- 视觉识别有歧义或涉及高风险操作时必须停止并等待人工确认。

## 10. 隐私规则

- 任何报告、提交、日志、截图都不得包含：真实 Wi-Fi 名称/密码、热点密码、访问码、`X-PhoneBot-Token`、个人目录（如 `C:\Users\<名字>`）、真实手机界面照片、照片文件名与哈希清单。
- 敏感值只允许出现在本机被 `.gitignore` 忽略的目录（`data/`、`logs/`、`backup/`、`.cache/`）或开发板 NVS 中。
- 提交前按 `docs/GIT_WORKFLOW.md` 第 6 节做敏感扫描；发现疑似泄露只报“文件名 + 类型”，不打印具体值。

## 11. 每次任务结束的汇报格式

按以下标题汇报，未完成的项目明确写未完成，不使用虚构百分比。

【当前项目阶段】【当前阶段完成情况】【本次实际完成的工作】【新增或修改的文件】【实际执行的命令】【实际测试结果】【当前硬件运行状态】【发现的问题】【问题解决情况】【尚未完成的功能】【当前阶段是否通过验收】【阶段技术报告状态】【GitHub 上传状态】【GitHub 报告链接】【GitHub Commit 编号】【预计剩余开发时间】【下一步开发任务】【需要我本人完成的操作】

## 12. 需要用户操作时的六步指导法

每次只交办必须由用户完成的操作，并按以下顺序说明：

1. 需要打开什么。
2. 需要点击什么。
3. 需要输入什么。
4. 正常情况下应看到什么。
5. 如何判断成功。
6. 失败时怎么办。

## 13. Git 工作流摘要（完整规范见 `docs/GIT_WORKFLOW.md`）

- 开工先 `git status`、`git branch -vv`、`git log -1`，能联网时 `git fetch`；只在工作区干净且可快进时更新主分支。
- `main` 保持可接手稳定版本；**不直接在 `main` 上开发**。功能/修复/文档用独立分支：`feat/…`、`fix/…`、`docs/…`、`test/…`、`chore/…`、`migration/…`。
- 当前稳定基线为 `main`（已包含 REPO-01 合并提交）；恢复 S03 时从 `main` 建立 `feat/s03-ocr`。
- 提交格式 `type(scope): 中文摘要`，类型 `feat | fix | test | docs | build | refactor | chore`。
- **逐路径 `git add -- <路径>`，禁止 `git add .` 和 `git add -A`。** 提交前看 `git diff --cached --stat`、`git diff --cached --check` 和完整暂存差异。
- 一次提交只做一件能说明白的事；不混入无关文件；不改写共享历史；不强推。
- 每个阶段：**先提交受测代码 → 基于该提交做验证 → 再单独提交脱敏报告**；报告写清受测代码 SHA、环境、样本来源、验收标准、命令、结果、失败项、未测范围。代码再改就重测关联项。
- 发布：获授权后推送**工作分支**，核验远端 SHA 与文件，再按授权建 PR 并合并（`main` 只经 PR 更新）。同步失败要写清“本地已提交、远端未同步”。
- 换机：克隆后检出实际工作分支（未合并时不要只拉 `main`），按 `docs/HANDOFF.md` 安装依赖、跑 demo/test/build。
