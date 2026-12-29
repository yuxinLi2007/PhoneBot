# 换一台电脑继续开发 PhoneBot（交接指南）

> 适用：换新电脑、重装系统，或第一次接手本项目的人。
> 目标：**只靠这个仓库**就能把电脑端环境装起来、跑通演示与测试，并知道去哪看进度和规则。
> 私人照片、日志、备份和模型**不在仓库里**，本文说明哪些需要自己拷、哪些可以不拷。

---

## 0. 需要准备什么

| 项目 | 说明 |
| --- | --- |
| 操作系统 | Windows 11（64 位）。其他系统未验证。 |
| Python | **3.11**（`python.org` 64 位安装包，安装时勾选 “Add python.exe to PATH”，或确保 `py -3.11` 可用） |
| Git | Git for Windows（自带 `git` 与 `git bash`） |
| 网络 | 首次安装 Python 依赖需要联网（PyPI）；之后 `demo` / `test` 完全离线 |
| ESP-IDF（可选） | 只有要**编译固件**才需要：ESP-IDF **v5.4.x**（本项目用 v5.4.3 开发）。不编译固件可以不装。 |
| 开发板（可选） | 只有要接板实测才需要：ESP32-S3-EYE V2.2 + USB 数据线。不接板也能跑 `demo` 与 `test`。 |

不需要：Node.js、Arduino、PlatformIO、Docker、任何云端账号。

## 1. 取到代码

```powershell
git clone https://github.com/yuxinLi2007/PhoneBot.git
cd PhoneBot
git branch -a
```

**重要：仓库是 Private，需要 GitHub 账号 `yuxinLi2007` 的访问权限。**

- `main` 现在已包含 REPO-01，是稳定基线；如果开发还在某个未合并的分支上，**必须检出那个分支**。恢复 S03 时从 `main` 新建 `feat/s03-ocr`：

```powershell
git switch main
git pull --ff-only
git switch -c feat/s03-ocr                  # S03 开发分支（当前下一步）
git log -1 --oneline                        # 记下当前提交
```

- 当前应该在哪个分支，先看 `PROJECT_STATUS.md` 顶部和最近一次交接说明。

## 2. 安装电脑端环境（一条命令）

在仓库根目录的 PowerShell 里：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1
```

它会：

1. 用 `py -3.11`（没有则用 `python`）在仓库内创建 `.venv`；
2. 安装 `requirements.txt` 里**固定版本**的依赖（NumPy、OpenCV、Pillow、ONNX Runtime、RapidOCR 等）；
3. 打印类似 `deps ok: python 3.11.x | opencv 5.1.0 | numpy 2.4.6 | onnxruntime 1.20.1` 的自检行。

- `.venv/` 被 `.gitignore` 忽略，不随 Git 走，每台电脑各建一套。
- 如果 `py -3.11` 不存在：`setup.ps1 -Python "C:\路径\python.exe"` 指定一个 Python 3.11。
- 安装失败先看网络是否能访问 PyPI；重跑同一条命令即可（不会重复建虚拟环境）。
- RapidOCR 的 ONNX 模型随 pip 包一起装进 `.venv`，**仓库里没有模型文件**；版本与校验方法见 [`docs/MODELS.md`](MODELS.md)。

## 3. 无板演示（不用开发板、不用照片）

```powershell
.\tools\demo.ps1
```

- 第一次会现场生成公开合成图到 `.cache/s02b/synthetic/`（约 45 MB，已被忽略，不入库）。
- 正常情况下看到 6 个样例（3 个正样本 + 3 个负样本）全部符合预期，
  并生成可视化页面 `logs\demo\index.html`（`.\\tools\\demo.ps1 -open` 可直接打开）。
- 这是**合成图自检**，只证明算法与调试链路能跑，不代表实拍验收成绩。

## 4. 自动化测试

```powershell
.\tools\test.ps1                                        # 全部
.\tools\test.ps1 -Pattern s02b_units                    # 只跑某个模块
```

等价于在仓库根目录：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s host/tests -v
```

预期基线（2026-12-29，提交见 `PROJECT_STATUS.md`）：**117 项，115 通过，2 跳过，0 失败**。

- 为什么有 2 项跳过：它们需要**本机私人实拍样本**（`data/s02b/eval12/…`），仓库按隐私规则不保存这些照片。
  没有这些照片的电脑上，这 2 项会明确显示 `skipped`，**这是预期行为，不是失败**。
- 想让它俩也跑起来：把原电脑的 `data/` 目录（含实拍照片）用 U 盘拷到新电脑的同名位置（见第 6 节）。
- 测试全程不接开发板、不访问摄像头、不联网、不改电脑 Wi‑Fi。

## 5. 编译固件（只在需要时；只编译不烧录）

1. 安装 ESP-IDF **v5.4.x**（官方安装器或 git 克隆均可），能用它的 `export.ps1`。
2. 告诉脚本 IDF 在哪（不设则默认 `C:\Espressif\frameworks\esp-idf-v5.4.3`）：

```powershell
$env:PHONEBOT_IDF_PATH = 'C:\Espressif\frameworks\esp-idf-v5.4.3'
.\tools\build-firmware.ps1
```

- 脚本只做 `idf.py build`，**永不烧录、永不擦除**。成功后打印 `BUILD OK: …\eye_wifi\build\eye_wifi.bin (大小)`。
- 首次构建会联网从 components.espressif.com 拉取组件（`esp32-camera 2.1.4`、`esp_jpeg 1.3.2`、`mdns 1.16.1`，见 `eye_wifi/dependencies.lock`），生成 `eye_wifi/managed_components/` 与 `eye_wifi/build/`（都被忽略，不入库）。
- **关于原开发机的 ESP-IDF `v5.4.3-dirty`**：原机器上的 IDF 是浅克隆（`git describe` 为 `v5.4.3`，HEAD `ea1c174c1cbb7348bd8ba0ff1eb306246938dd80`），工作树有 3 处本地改动：
  `components/bt/host/nimble/nimble`（子模块指针）、`examples/peripherals/lcd/spi_lcd_touch/...`（示例文件）、`sdkconfig.rename`（删除 27 行）。
  这些都不在 `eye_wifi` 的构建路径上，但**“全新官方 ESP-IDF v5.4.3 也能编过”尚未实测**，第一次在新电脑编译时请把结果写进进度文档。
- **烧录是另一回事**：必须用户明确确认，并先说明现有固件、目标固件、端口和命令。见 `AGENTS.md` 第 3、9 节。

## 6. 本机专属的东西（不随 Git 走）

| 路径 | 内容 | 新电脑要不要拷 |
| --- | --- | --- |
| `data/` | 真实手机实拍照片、人工标注 GT、网络状态缓存 | 需要跑实拍评测才拷（走 U 盘，不经 GitHub） |
| `logs/` | 运行日志、调试页面输出、演示输出 | 不用拷，重新生成 |
| `backup/` | Flash 整片备份与恢复说明、旧固件快照 | 只有要恢复旧固件才拷；**绝不入库** |
| `.cache/` | 合成测试图缓存 | 不用拷，自动重新生成 |
| `.venv/` | Python 虚拟环境 | **不要拷**，在新电脑重新 `setup.ps1` |
| `eye_wifi/build/`、`managed_components/` | 固件构建产物与组件 | **不要拷**，重新编译 |
| `reports/_receipts/` | 旧版上传工具的回执（历史） | 不用拷 |

本机配置一律用**环境变量**，不写进仓库：

| 环境变量 | 作用 | 默认 |
| --- | --- | --- |
| `PHONEBOT_PORT` | 开发板串口 | `COM5` |
| `PHONEBOT_TOKEN` | 访问 `/capture`、`/still` 的访问码（在开发板串口用 `phonebot-token` 查看） | 无 |
| `PHONEBOT_DEVICE_STATE` | 上次成功连接的设备地址缓存 | `data/network/device.json` |
| `PHONEBOT_IDF_PATH` | ESP-IDF 安装位置 | `C:\Espressif\frameworks\esp-idf-v5.4.3` |

> 访问码、Wi‑Fi 密码、热点密码**不要**写进任何文件、聊天记录或报告；需要时从开发板串口用命令现场读取。

## 7. 接板与配网（需要时）

1. 按 [`docs/NETWORK.md`](NETWORK.md)：开发板连家里 2.4 GHz Wi‑Fi（STA 主模式）；首次用手机连备用热点 `PhoneBot-XXXX` 打开配网页填写。
2. 电脑**不用切 Wi‑Fi**：`python -m host.network.device` 会发现 `phonebot.local` 或上次成功地址，也可以 `--url http://<局域网IP>` 手动指定。
3. 串口只读监控：`.\tools\open-phonebot-serial.ps1`（内部 `monitor --no-reset`，不会主动复位；只读，不烧录）。

## 8. 下一步该做什么

- 看 `PROJECT_STATUS.md` 顶部的“当前阶段 / 下一步”。
- 遵守 `AGENTS.md` 与 `docs/GIT_WORKFLOW.md`：从 `main` 切功能分支 → 改代码 → 逐路径提交 → 跑测试 → 写报告 → 本地检查 → 获授权后推送分支并开 PR。

## 9. 常见问题（换机）

| 现象 | 原因 / 处理 |
| --- | --- |
| `setup.ps1` 报找不到 `py`/`python` | 未安装 Python 3.11 或没加到 PATH；重装时勾选 “Add python.exe to PATH” |
| pip 安装超时 | 检查网络 / 代理；重跑 `setup.ps1` |
| `.\tools\test.ps1` 显示 2 个 skipped | 正常：缺私人实拍样本，见第 4 节 |
| `build-firmware.ps1` 报找不到 `export.ps1` | 设 `$env:PHONEBOT_IDF_PATH` 指向你的 ESP-IDF v5.4.x |
| 终端里中文乱码 | 脚本已设 `PYTHONUTF8=1`；请用 Windows Terminal 或 PowerShell 7 |
| `git switch` 后看不到 S03 代码 | 你可能在 `main` 上；S03 在 `feat/s03-ocr` 这类未合并分支里 |
