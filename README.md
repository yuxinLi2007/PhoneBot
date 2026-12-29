# PhoneBot · 智能手机物理操作机器人

PhoneBot 让一块 **ESP32-S3‑EYE** 摄像头看懂手机屏幕，再由电脑算出「你想点的按钮在屏幕上的位置」。
首版是**非机械 MVP**：电脑只负责看和定位，**由人用手指点一下**，再用新画面复核页面是否变化。
它**不**向手机注入触摸事件，手机**不需要 Root、不需要安装 App、不需要 ADB**。

> 现在还没有机械臂、电机、舵机、触屏笔、无线充电模块或独立主机。
> 本仓库是 PhoneBot 的**唯一开发工作区**：固件、电脑端代码、测试、脚本和阶段报告都在这里。

## 现在做到哪一步

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| S01 | 摄像头、JPEG、Wi‑Fi、浏览器实时预览 | **通过验收**（`reports/S01-camera-v1.md`） |
| S02‑A | 带彩色标记的九点自动校准 | **通过验收**（三位置 9/9，合计 27/27；平均误差 1.82 px） |
| S02‑B | 无标记、普通手机屏幕自动检测 | **通过验收**（12 张实拍 12/12 检出，10/12 达 IoU ≥ 0.90；平均角点误差 25.75 px） |
| NET‑01 | 局域网通信架构：STA 主模式 + AP 备用配网 | **通过验收**（板端 `NET01-1.0.2`；31.5 分钟稳定性 64/64；断电重启自动重连） |
| REPO‑01 | 产品级仓库改造与 Git 标准化工作流 | **已推送工作分支并创建 PR #1（未合并）；本机与 GitHub 远端克隆复验通过，待合并验收**（`reports/REPO01-migration-v1.md`） |
| S03 | 中文 OCR 文字识别与目标定位 | **开发中，尚未验收**（源码、工具、测试已在仓库；独立新实拍未做） |
| S04 | 中文语音交互 | 未开始 |
| S05 | 语音 → 定位 → 人工点击 → 视觉复核 联调 | 未开始 |

各阶段的实测数据、失败案例与遗留问题，以 `reports/` 下对应的**正式报告**为准；
标为 `draft` 的只是历史草稿，不能当作验收结论。

## 它长什么样

```
   智能手机（普通界面 / 测试页）           ESP32-S3-EYE V2.2                 Windows 电脑
 ┌──────────────────────────┐        ┌──────────────────────┐        ┌──────────────────────────┐
 │  屏幕上的真实界面          │  摄像头 │  eye_wifi 固件        │ 局域网 │  screen_detector（找屏幕） │
 │  （测试页 / 设置页 …）      │ ─────▶ │  OV2640 · PSRAM 8MB   │ ─────▶ │  透视矫正 · 坐标映射        │
 │                            │        │  NET01-1.0.2         │  HTTP  │  OCR 文字识别（S03 开发中）  │
 │  人按提示用手指点一下  ◀────┼────────│  /capture 800×600    │        │  语音 / 计划（S04 未开始）    │
 └──────────────────────────┘        │  /still  1600×1200   │        └──────────────────────────┘
                                     │  /status  设备状态     │
                                     └──────────────────────┘
```

- 电脑**始终连接原来的 Wi‑Fi 和互联网**：开发板主动连接家里路由器（STA 主模式），
  电脑和开发板在同一个局域网里，通过开发板的局域网地址或 `http://phonebot.local/` 取图。
- 只有在**没有配网 / 连不上路由器**时，开发板才临时开一个 `PhoneBot-XXXX` 备用热点，
  用手机浏览器打开配网页填入家庭 Wi‑Fi 即可；配网成功后备用热点自动关闭。
- 固件里的家庭 Wi‑Fi 密码只存在开发板 NVS，不进源码、不进日志、不进本仓库。

## 三分钟上手（不用接开发板）

需要 Windows + Python 3.11。全部命令在仓库根目录的 PowerShell 里执行。

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1   # 建 .venv 并安装固定版本依赖（首次需联网）
.\tools\demo.ps1        # 无板演示：合成图上的普通手机屏幕检测 + 可视化调试页面
.\tools\test.ps1        # 全部自动化测试（不需要开发板、不需要实拍照片）
.\tools\build-firmware.ps1   # 只编译 eye_wifi 固件；本脚本永不烧录
```

- `demo.ps1` 只使用**公开合成图**（由 `host/tests/make_synthetic.py` 现场生成到 `.cache/`），
  不会读你的照片、不会连开发板、不会切换电脑 Wi‑Fi。它会在 `logs/demo/index.html`
  生成一个可视化调试页面：原始图、边缘、屏幕轮廓、四个角点、透视矫正图、屏幕中心、
  质量评分、耗时、是否成功、失败原因。
- **合成图只用于演示和自测，不代表实拍验收成绩。** 实拍成绩见 `reports/S02-calibration-v1.md`。
- `test.ps1` 在没有私人实拍样本的电脑上会如实**跳过** 2 个依赖本机实拍的用例，其余全部执行。

## 接上开发板（已配网的情况下）

1. 开发板通电，连上家里 2.4 GHz Wi‑Fi（首次配网见 [`docs/NETWORK.md`](docs/NETWORK.md)）。
2. 在电脑上找到地址（任选一种）：
   ```powershell
   .\.venv\Scripts\python.exe -m host.network.device            # mDNS / 上次地址 / 手动输入
   .\.venv\Scripts\python.exe -m host.network.device --help
   ```
3. 浏览器打开 `http://phonebot.local/`（或串口打印的局域网 IP）。
   页面会显示 800×600 实时预览、九点校准和「保存原图」。
4. 用 `.\tools\open-phonebot-serial.ps1` 只读查看串口日志（`--no-reset`，不烧录）。

> 串口默认 `COM5`；换电脑或端口变了，用 `$env:PHONEBOT_PORT` 指定。
> **烧录固件必须由用户明确确认**，仓库里的任何脚本都不会自动烧录或擦除 Flash。

接口一览（需要访问码的接口在请求头带 `X-PhoneBot-Token`）：

| 路径 | 内容 |
| --- | --- |
| `/` | 中文控制页面（预览、暂停、保存原图、九点测试、`/status` 轮询） |
| `/capture` | 800×600 JPEG 实时预览 |
| `/still` | 1600×1200 JPEG 独立高清原图 |
| `/status` | 设备状态 JSON（不含任何密码 / 访问码） |
| `/setup`、`POST /api/wifi` | 仅备用热点下可用的手机配网页 |

## 仓库结构

```
PhoneBot/
├─ eye_wifi/            固件工程（ESP-IDF v5.4.x，目标 esp32s3，当前板端版本 NET01-1.0.2）
│  ├─ main/             camera_main.c · phonebot_net.c/.h · index.html · setup.html
│  ├─ sdkconfig(.defaults) · CMakeLists.txt · dependencies.lock
│  └─ target.png        九点校准用的标记图（S02-A）
├─ host/                电脑端 Python 代码
│  ├─ network/          局域网设备发现、/status 探测、上传下载（统一绕过系统代理）
│  ├─ vision/           screen_detector（S02-B 屏幕检测）、coordinates、imageio
│  ├─ ocr/              S03 现状：预处理、OCR 引擎、目标搜索、验收（未验收）
│  ├─ ui/               调试台、人工标注、叠加显示、调试报告
│  ├─ tools/            S03 采集 / 评测工具、无板演示 screen_demo
│  └─ tests/            自动化测试 + 公开合成测试图 fixture
├─ tools/               一键脚本：setup · demo · test · build-firmware · init-idf
│                       · open-phonebot-serial · verify_calibration · phonebot_report
├─ docs/                DECISIONS（决策记录）· NETWORK（网络架构）· GIT_WORKFLOW
│                       · HANDOFF（换机交接）· MODELS（OCR 模型）· S02B-hardware-stability
├─ reports/             阶段验收报告（S01 · S02 · NET-01 · REPO-01）与模板
├─ AGENTS.md            给 AI 协作助手和开发者看的硬性规则（先读这个）
├─ PROJECT_STATUS.md    当前进度、实测数据、已知问题、下一步
├─ CHANGELOG.md         变更记录
└─ requirements.txt     固定的 Python 依赖版本（Python 3.11）
```

## 文档导航

| 想了解 | 看这里 |
| --- | --- |
| 现在做到哪、下一步做什么 | [`PROJECT_STATUS.md`](PROJECT_STATUS.md) |
| 协作规则、硬件边界、隐私红线 | [`AGENTS.md`](AGENTS.md)（AI/开发者必读） |
| 长期 Git 工作流（分支、提交、报告、发布） | [`docs/GIT_WORKFLOW.md`](docs/GIT_WORKFLOW.md) |
| 换一台电脑继续开发 | [`docs/HANDOFF.md`](docs/HANDOFF.md) |
| 网络架构、配网、mDNS、访问鉴权 | [`docs/NETWORK.md`](docs/NETWORK.md) |
| 为什么这么设计（D‑001 … D‑026） | [`docs/DECISIONS.md`](docs/DECISIONS.md) |
| OCR 模型名称、来源、许可、校验 | [`docs/MODELS.md`](docs/MODELS.md) |
| 阶段报告与验收证据 | [`reports/README.md`](reports/README.md) |
| 开发板意外重启排查记录 | [`docs/S02B-hardware-stability.md`](docs/S02B-hardware-stability.md) |

## 隐私与边界（重要）

**永远不进 Git、也不上传的东西**：真实手机实拍照片与人工标注、任何串口原始日志、
家庭 Wi‑Fi 名称与密码、热点密码、访问码（token）、Flash 整片备份与恢复说明、
上传回执、`.venv`、`build/`、`managed_components/`、OCR 模型文件、含个人路径的配置。
这些只保留在各自电脑的 `data/`、`logs/`、`backup/`、`.cache/` 里，均已被 `.gitignore` 忽略。

仓库里只有：源码、公开的测试图（`host/tests/fixtures/` 与程序现场生成的合成图）、
脱敏后的阶段报告和文档。**不要把摄像头服务开放到公网**；访问鉴权默认开启。

## 许可与第三方

- 固件依赖乐鑫 `esp32-camera` 2.1.4、`esp_jpeg` 1.3.2、`mdns` 1.16.1（见 `eye_wifi/dependencies.lock`）。
- OCR 使用 RapidOCR 1.4.4（Apache‑2.0）+ ONNX Runtime 1.20.1，模型随 wheel 分发，**不随本仓库分发**；
  详见 [`docs/MODELS.md`](docs/MODELS.md)。
