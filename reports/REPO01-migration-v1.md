# REPO01 产品级仓库改造与 Git 标准化工作流

**状态：通过**

- 项目：PhoneBot 智能手机物理操作机器人（非机械 MVP）
- 阶段：REPO-01 产品级 GitHub 仓库改造与 Git 标准化开发工作流建设
- 报告版本：v1
- 记录日期：2026-12-29
- 实际受测代码提交：`531728525081cda8d62960a1e20384ccf9370393`（以下称“受测提交”）
- 验证环境：Windows 11、本机独立干净克隆目录与 GitHub 远端克隆隔离目录、Python 3.11.7、ESP-IDF `v5.4.3-dirty`
- 证据来源：开发工作区实测、隔离目录本机干净克隆实测、命令退出码与产物校验；未使用模拟结果冒充实测

## 1. 目标与边界

REPO-01 的目标是结束“源码在本地原工程、正式报告在另一个 GitHub 报告克隆、单文件工具直接写 `main`”的分裂状态，建立一个可追溯、可换电脑、可自动验证的唯一 Git 开发工作区。

本轮严格限定为本地仓库工程化：

- 保留 S01、S02-A、S02-B、NET-01 的已验收源码、工具、报告与真实验收记录。
- 完整保留 S03 尚未验收的源码、工具、配置与测试，不把 S03 写成已通过。
- 保持板端已有 `NET01-1.0.2` 固件运行环境不变；本轮未连接 COM5、未烧录、未擦除 Flash、未修改 eFuse 或安全配置、未操作 SD 卡、未拍照、未切换电脑网络、未启动摄像头采集。
- 原工程 `D:\phonebot` 与旧报告工作副本 `D:\phonebot\phonebot-github` 原位保留，不删除、不改写；新开发只在独立的 `D:\PhoneBot-Dev` 进行。
- 本地迁移阶段不向 GitHub 推送源码、不创建远端分支、不打开 PR、不调用旧报告工具的 `--send`；用户审阅本地结果后另行明确授权推送工作分支并创建 PR（见第 10 节）；验收前保持 `main` 不变，验收后按授权合并。

本地迁移、获授权后的 GitHub 远端发布与远端克隆复验、用户验收与 PR #1 合并、合并后 `main` 核验均已完成；仅“第二台实体电脑验证”尚未发生。本报告状态因此升级为“通过”，第二台实体电脑验证仍作为遗留风险保留。

## 2. 环境与可复现依赖

| 项目 | 实际值 | 说明 |
| --- | --- | --- |
| 操作系统 | Windows 11 64 位 | 其他操作系统未验证 |
| Python | 3.11.7 | `.python-version` 固定 3.11；依赖安装到各工作区自己的 `.venv` |
| OpenCV | 5.1.0 | 来自 `requirements.txt` 的固定版本 |
| NumPy | 2.4.6 | 来自 `requirements.txt` 的固定版本 |
| ONNX Runtime | 1.20.1 | CPU 本地推理 |
| RapidOCR | 1.4.4 | 随 Python 依赖安装；模型不提交到仓库 |
| Pillow | 13.0.0 | 图像读写依赖 |
| ESP-IDF | `v5.4.3-dirty` | 原开发机工具链；目标 `esp32s3`，组件锁在 `eye_wifi/dependencies.lock` |
| 固件依赖 | `esp32-camera` 2.1.4、`esp_jpeg` 1.3.2、`mdns` 1.16.1 | 构建时由组件管理器解析，不提交依赖源码缓存 |

未使用新训练模型、云服务或收费 API。无板演示使用程序现场生成的公开合成图；私有实拍样本不进入仓库。复现所需的环境入口为 `tools/setup.ps1`，依赖版本以 `requirements.txt` 与 `eye_wifi/dependencies.lock` 为准。

## 3. 改造前后目录结构对比

改造前，实际工作成果分散在两处，源码目录还混有本机环境和私人数据：

```text
D:\phonebot\                         （旧工程目录，不是 Git 仓库根）
├─ eye_wifi\                       固件源码 + build\ + managed_components\ + .vscode\
├─ host\                           电脑端源码、工具与测试
├─ tools\                          PowerShell / BAT 脚本与报告上传工具
├─ docs\                           决策、网络与硬件稳定性文档
├─ reports\                        正式报告、历史草稿、上传回执
├─ eye_camera\                     早期空工程，仅作历史保留
├─ backup\                         本机 Flash 备份与恢复说明
├─ data\                           私人实拍照片、标注与运行状态缓存
├─ logs\                           日志、评测结果与调试输出
├─ .venv\                          原机器 Python 虚拟环境
├─ 产品展示\                       本机展示资料
└─ phonebot-github\                另一个 Git 克隆，只含历史报告

D:\phonebot\phonebot-github\        （旧报告仓库工作副本）
├─ .git\
├─ reports\
├─ tools\
├─ .clinerules\
└─ README.md
```

改造后，`D:\PhoneBot-Dev` 是唯一 Git 开发工作区；仓库根只有一个 `.git`，源码、测试、脚本、文档与报告同处一棵可追溯提交树：

```text
D:\PhoneBot-Dev\                    （仓库根；REPO-01 验收后稳定分支 main）
├─ .git\
├─ .gitattributes
├─ .gitignore
├─ .python-version
├─ AGENTS.md                       长期协作、硬件、隐私与 Git 规则
├─ README.md                       产品首页与三分钟上手
├─ PROJECT_STATUS.md               当前进度、实测结论与下一步
├─ CHANGELOG.md                    变更记录
├─ requirements.txt                固定 Python 依赖
├─ eye_wifi\                       NET01-1.0.2 固件源码、网页、配置与校准图
├─ host\                           network / vision / ocr / ui / tools / tests
├─ tools\                          setup / demo / test / build-firmware / 报告离线检查
├─ docs\                           GIT_WORKFLOW / HANDOFF / NETWORK / DECISIONS / MODELS 等
├─ reports\                        历史正式报告、模板与本报告
├─ .clinerules\                    历史协作规则兼容入口
├─ .cache\                         仅本机生成，被忽略
└─ logs\                           仅本机生成，被忽略
```

改造的关键不是“复制文件”，而是把可移植工程事实与只属于某台电脑的状态分开：源码、固定依赖、公开测试素材和脱敏文档进入 Git；虚拟环境、构建目录、私人照片、原始日志、备份和回执由 `.gitignore` 隔离。

## 4. 实施内容

### 4.1 单一工作区与历史保护

- 从已核对的私有远端 `main` 基线 `80a25de4963dd6b2dc04e4d67be50cabbf25529a` 创建 `migration/reproducible-project`。
- 在独立目录 `D:\PhoneBot-Dev` 导入工程现状；未在旧目录执行初始化、清理、重置或覆盖。
- S01、S02、NET-01 的历史正式报告按原文保留；S03 未验收源码与测试完整保留。
- 提交 `7dce47acece42a5e37c013a3bc4aa19aec429f61` 为可复现工作区导入提交；不伪造早期开发历史。

### 4.2 可移植依赖与运行入口

- 增加固定依赖文件、Python 版本文件和统一安装入口 `tools/setup.ps1`。
- 增加四个明确入口：`setup.ps1`、`demo.ps1`、`test.ps1`、`build-firmware.ps1`。
- `build-firmware.ps1` 只执行 `idf.py build`，不连接串口、不烧录、不擦除。
- 测试、演示和脚本中的个人目录硬编码改为仓库相对路径；设备地址、模型缓存和运行凭据改为机器级配置或环境变量。
- 两项依赖私人实拍照片的验收用例在缺失私人数据时如实 `skipped`，不伪装通过；公开合成演示另行标明“非实拍验收”。

### 4.3 产品级文档

- 重写 `README.md`：第一屏说明产品用途、已有能力与限制、当前阶段、无板演示、接板入口和隐私边界。
- 建立 `docs/GIT_WORKFLOW.md`：规定分支、逐路径暂存、提交格式、受测代码先提交、报告后提交、版本追溯、PR 同步与跨电脑交接。
- 建立 `docs/HANDOFF.md`：换电脑从零安装、演示、测试、只编译固件与私人数据隔离方法。
- 建立 `docs/MODELS.md`：OCR 模型名称、版本、来源、许可和校验方式。
- 更新 `AGENTS.md`、`PROJECT_STATUS.md`、`CHANGELOG.md`、`docs/DECISIONS.md`、`reports/README.md`，并协调旧 `.clinerules` 入口。
- `tools/phonebot_report.py` 增加 `REPO01`–`REPO99` 文件名支持，并停用直接向 `main` 写单文件的旧发布路径；只保留格式与敏感词离线检查。

### 4.4 隐私与忽略规则

`.gitignore` 明确排除 `.venv/`、`data/`、`logs/`、`backup/`、`.cache/`、`reports/_drafts/`、`reports/_receipts/`、`eye_wifi/build/`、`eye_wifi/managed_components/`、`*.onnx`、二进制产物、缓存、临时文件和个人展示目录。规则按目录与文件类型精确忽略，没有笼统忽略全部图片、JSON 或 HTML，因此公开测试 fixture、源码网页和报告可以正常追踪。

## 5. 发现的问题、原因与解决

### 5.1 干净克隆首次测试偶发失败

- 现象：在首次干净克隆中，`test_preview_fetch_does_not_autorun_ocr` 偶尔出现 `'queued' != 'done'`。
- 已证实原因：调试台后台线程第一次启动需要加载 RapidOCR 模型；原测试只等待 20 秒，冷启动时把一次性预热时间计入任务超时，因此任务在断言时仍处于 `queued`。这不是预览任务错误进入 OCR，也不是产品状态机故障。
- 解决：在构造测试用 `DebugState` 前先调用 `warmup_inference()`，把一次性模型加载从任务时限中剥离；等待上限提高到 60 秒，同时仍严格断言最终状态为 `done`、图像为 800×600、没有自动进入 OCR、日志不含“识别完成”。
- 受测提交：`531728525081cda8d62960a1e20384ccf9370393`。
- 复测：开发工作区连续两次全量测试通过；重新从该提交做本机干净克隆后，连续两次全量测试通过。

### 5.2 固件目录说明与本机旧文档不一致

`eye_wifi/START.txt` 在原工程中仍偏 S01 纯 AP 阶段；迁移后的说明按已验收的 `NET01-1.0.2` 更新为 STA 主模式、AP 备用配网、局域网接口与安全边界。它只是使用说明，不改变固件 C 源码、网页、CMake、分区/配置或校准图。固件核心源码与配置已逐文件核对，与原工程对应内容一致。

## 6. 干净克隆与回归验证

### 6.1 方法

先从本地迁移分支做隔离克隆，确保不复制原工作区中的虚拟环境、私人数据、日志、缓存或构建目录：

```powershell
git clone --no-local --branch migration/reproducible-project D:\PhoneBot-Dev D:\PhoneBot-Dev-Clean-2
```

初始确认干净克隆 HEAD 为受测提交，且不存在 `.venv/`、`data/`、`logs/`、`backup/`、`.cache/`、`eye_wifi/build/`、`eye_wifi/managed_components/`。然后仅使用仓库内文档和脚本从零安装、演示、测试和编译：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1
.\tools\demo.ps1
.\tools\test.ps1
.\tools\build-firmware.ps1
```

### 6.2 实测结果

| 检查项 | 预期 | 实际结果 | 结论 |
| --- | --- | --- | --- |
| 本地隔离克隆 | HEAD 与受测提交一致，无本机环境或私人数据 | HEAD `531728525081cda8d62960a1e20384ccf9370393`；上述环境/数据/构建目录初始均不存在 | 通过 |
| 从零安装 | 新建 `.venv` 并安装固定依赖 | 退出码 0；132.5 秒；Python 3.11.7、OpenCV 5.1.0、NumPy 2.4.6、ONNX Runtime 1.20.1、RapidOCR 1.4.4 | 通过 |
| 无板合成演示 | 正样本检出、负样本拒识，生成可视化页 | 退出码 0；约 19.6 秒；3/3 正样本检出、3/3 负样本正确拒绝，合计 6/6 符合预期；生成 `logs/demo/index.html` | 通过（合成自测，非实拍验收） |
| 干净克隆全量自动化测试 | 稳定通过，私人数据用例如实跳过 | 连续两次均：`Ran 117 tests`、`OK (skipped=2)`；即 115 通过、2 跳过、0 失败；两次约 27.1 秒、21.8 秒 | 通过 |
| 跳过项原因 | 不泄露私人实拍照片 | `test_full_local_workflow`、`test_real_settings_pipeline_and_target_search` 因缺少本机私人实拍样本而跳过 | 符合隐私边界 |
| 固件干净构建 | 只编译，成功产出 `eye_wifi.bin`，不烧录 | 退出码 0；166.9 秒；1,101/1,101 步骤完成；0 警告、0 错误；目标 `esp32s3`、ESP-IDF `v5.4.3-dirty` | 通过（仅编译） |
| 固件产物 | 可核对大小与哈希 | `eye_wifi.bin` 1,008,272 字节；SHA-256 `3A61872CF891B253F2790FEA1F897044F8E02C85E5C1FC224B7EA46289AC9A67` | 已核对 |
| 演示后工作树 | 不产生意外已跟踪改动 | `git status` 干净；`.cache/`、`.venv/`、`logs/`、`eye_wifi/build/`、`eye_wifi/managed_components/` 均被忽略 | 通过 |

原开发机上的 NET-01 记录为 117/117 通过；隔离克隆不携带私人实拍照片，所以同样的 117 项中有 2 项按设计跳过。两种环境不能混写为同一条件：原机可运行全部用例，干净克隆为 115 通过、2 跳过、0 失败。

### 6.3 回归覆盖范围

自动化测试覆盖网络设备发现与禁止切网络、S02 屏幕检测、S03 OCR 预处理/目标搜索/调试接口/验收工具，以及固件相关的主机侧网络契约。测试运行期间未接开发板、未打开摄像头、未拍照、未切换电脑网络。固件构建只验证可编译性与产物生成，不代替板上功能验收；已有 S01、S02、NET-01 真机验收记录保持原样。

## 7. 追溯关系与现有阶段状态

| 阶段 | 当前状态 | 保留依据 |
| --- | --- | --- |
| S01 | 通过 | 历史正式报告与真机记录原样保留 |
| S02-A | 通过 | 三位置各 9/9，合计 27/27；平均误差 1.82 px；历史报告原样保留 |
| S02-B | 通过 | 12 张实拍全部检出，10/12 达 IoU ≥ 0.90，平均角点误差 25.75 px；历史报告原样保留 |
| NET-01 | 通过 | 板端 `NET01-1.0.2`；31.5 分钟稳定性 64/64；断电重启自动重连；历史报告原样保留 |
| REPO-01 | 通过 | 本地迁移、本机与 GitHub 远端克隆复验、PR #1 合并与 `main` 核验均完成；第二台实体电脑验证待做 |
| S03 | 开发中、未验收 | 源码、工具、配置和自动化测试完整保留；REPO-01 已通过并合并，下一步从 `main` 建立 `feat/s03-ocr` 恢复独立新实拍验收；S03 验收前不进入 S04 |

受测提交与验证证据的关系：

- 代码与工程导入：`7dce47acece42a5e37c013a3bc4aa19aec429f61`
- 受测代码（修复冷启动测试稳定性）：`531728525081cda8d62960a1e20384ccf9370393`
- 文档状态更新提交：见本报告提交后的本地 `git log`；不改变受测代码内容
- 本报告提交：由 Git 历史单列记录；报告正文不写入自身提交号，避免循环引用
- 首次推送 GitHub 时的分支顶端：`961b156a88df9c559316eab9b5785479d9b6e093`（含本报告 v1 原稿）；其后只追加文档与报告提交，受测代码内容不变
- 验收合并：PR #1 于 2026-12-29T11:35:13Z 以普通 merge 合并到 `main`，合并提交 `2db4015dca276993178e109fd0cbe9ce0ec326e5`

## 8. 未测范围与遗留风险

1. **尚未在第二台实体电脑上验证。** 本轮是同一台电脑上的全新隔离目录克隆验证，不能表述为“第二台电脑实测”。第二台电脑仍可能在 Python 安装路径、权限、操作系统版本、网络环境或 PowerShell 策略上存在差异。
2. **尚未用全新官方 ESP-IDF 验证。** 本轮使用原开发机的 `v5.4.3-dirty`（有 3 处与本工程构建路径无关的本地改动）。干净克隆验证证明仓库不依赖私有构建产物，但不等于全新官方 `v5.4.3` 已实编通过；换机首次编译需记录结果。
3. **合并后的维护依赖工作流执行。** PR #1 已合并到 `main`（`2db4015dca276993178e109fd0cbe9ce0ec326e5`）；今后若绕过分支直接修改 `main`、跳过测试或让报告与源码分离，仍可能重新造成追溯失效。必须继续按 `docs/GIT_WORKFLOW.md` 执行。
4. **历史正式报告按“不覆盖原文”原则保留。** 其中包含旧阶段当时的网络步骤与旧机器路径表述；这些是历史证据，不代表当前工作流。当前操作以 `README.md`、`docs/NETWORK.md` 与 `docs/GIT_WORKFLOW.md` 为准。
5. **S03 尚未验收。** 自动化测试通过不等于实拍 OCR 验收通过；仍需独立新实拍、人工标注和结果核对。
6. **板端真机状态未在本轮重新测试。** 本轮依要求不碰板、不烧录、不拍照；NET-01 通过结论来自此前已验收记录。现有板端 `NET01-1.0.2` 与新编译二进制的构建时间戳等差异不应当作源码不一致。
7. **本地迁移导入不重建历史开发过程。** 旧工程没有可追溯的完整 Git 历史，因此导入提交只描述迁移现状，不能声称恢复了早期逐次开发提交。
8. **同一台电脑上的远端克隆不等于第二台实体电脑验证。** 第 10 节的 GitHub 远端克隆验证仍在本机 Windows 11 上完成，只能证明“远端仓库内容自洽、可从零重建”，不能替代第二台实体电脑的换机验证。
9. **固件二进制不是逐字节可复现。** 两次干净构建大小同为 1,008,272 字节，但 SHA-256 不同（本机克隆 `3A6187…`，GitHub 远端克隆 `C79A16…`）；已确认二进制内嵌构建日期字符串，不同时间/目录编译会产生不同哈希。验收依据是“同源码同大小、构建成功、0 警告”，不把哈希一致当作可复现构建的证明。

## 9. 验收结论与下一步

**本地工程化验收证据已完成：** 单一 Git 工作区已建立，源码/测试/文档/报告同库追踪，固定依赖与四个一键入口可用，隔离目录可从零安装并完成演示、全量自动化测试与固件只编译，私人数据与凭据边界已落实，历史已验收成果与 S03 在研代码均保留。

**验收结论：通过。** 工作分支 `migration/reproducible-project` 已通过 PR #1 以普通 merge 合并到 `main`（合并提交 `2db4015dca276993178e109fd0cbe9ce0ec326e5`，合并时间 2026-12-29T11:35:13Z）；合并后远端 `main` 的 98 个已跟踪文件与本地 `main` 逐 blob 完全一致（0 差异），在全新隔离目录的远端克隆 `main` 上复跑 `tools\test.ps1` 为 117 项中 115 通过、2 跳过、0 失败，测试后工作树干净（第 10.3 节）。第二台实体电脑验证尚未发生，已在遗留风险中明确记录；不将同机远端克隆冒充第二台实体电脑实测。

已完成（2026-12-29）：① 用户审阅本地结果并明确授权上传范围（98 个文件）；② 向私有仓库仅推送工作分支 `migration/reproducible-project`，未强推、未改可见性、未推 `main`；③ `git ls-remote` 核对远端 SHA 一致，创建 PR #1；④ 在全新隔离目录直接从 GitHub 克隆并完成 setup/demo/test/build 复验（第 10 节）；⑤ 用户确认验收并同意合并 PR #1，已以普通 merge 合并到 `main`（`2db4015dca276993178e109fd0cbe9ce0ec326e5`）并完成远端 `main` 哈希、文件与回归核验（第 10.3 节）。

下一步：

1. 从合入后的稳定基线建立 `feat/s03-ocr`，恢复 S03 独立新实拍验收；S03 验收前不进入 S04。
2. 按 `docs/HANDOFF.md` 在第二台实体电脑上完成换机验证（尚未执行）。
3. 归档旧工作副本（`D:\phonebot` 与 `phonebot-github` 只保留、不删除、不在其中开发）。

## 10. GitHub 远端发布与远端克隆复验（2026-12-29）

用户审阅本地结果后明确授权：推送 `migration/reproducible-project` 工作分支、设置远端跟踪、创建以 `main` 为目标的 PR；禁止直接推送 `main`、禁止强推、禁止自动合并。下表记录首次推送与 PR 创建时的状态；验收合并后的最终状态见第 10.3 节。

| 项目 | 实际值 |
| --- | --- |
| 仓库 | `https://github.com/yuxinLi2007/PhoneBot`（Private，未修改可见性） |
| 远端工作分支 | `migration/reproducible-project`（已设置上游跟踪） |
| 推送前本地 HEAD / 推送后远端 SHA | `961b156a88df9c559316eab9b5785479d9b6e093`（`git ls-remote` 一致） |
| Pull Request（首次创建时） | `https://github.com/yuxinLi2007/PhoneBot/pull/1`（base `main`，状态 OPEN，MERGEABLE，未合并；最终已合并，见第 10.3 节） |
| 本次新增提交 | `7dce47a` 导入工程 → `5317285` 受测代码 → `bc32f30`、`961b156` 文档与报告 |
| 远端 `main`（首次推送时） | 仍为 `80a25de4963dd6b2dc04e4d67be50cabbf25529a`（未变动；最终已更新，见第 10.3 节） |
| 上传文件数量 | 98 个已跟踪文件（源码、脚本、文档、测试、公开合成 fixture、阶段报告） |

### 10.1 推送前最终检查

- 唯一开发工作区 `D:\PhoneBot-Dev`；当前分支 `migration/reproducible-project`；远端 `yuxinLi2007/PhoneBot` 经 `gh repo view` 核对为 Private、默认分支 `main`。
- 对 `origin/main..HEAD` 的**全部 4 个提交**（不是只看当前工作树）逐 blob 扫描 103 个文件对象：私钥头、GitHub / OpenAI / AWS / Slack 令牌形态、`C:` 盘 `Users` 下带用户名的个人目录、`D:\phonebot` 旧绝对路径、硬编码口令字面量。
- 结果：未发现真实凭据或令牌；仅文档里有对旧工程目录 `D:\phonebot` 的历史叙述。源码、脚本、配置均不引用旧目录；`tools/init-idf.ps1` 中的 `C:\Espressif\frameworks\esp-idf-v5.4.3` 只是可被 `PHONEBOT_IDF_PATH` 覆盖的默认值。本机用户名串全仓 0 命中。
- `eye_wifi/sdkconfig`、`dependencies.lock`、`.clangd` 无本机绝对路径；`.clangd` 只有 3 行通用编译参数。
- 被跟踪的图片仅 4 个：`eye_wifi/target.png`（S02-A 标记图）与 `host/tests/fixtures/s03_acceptance_page/` 的 3 张由 `host/tools/s03_accept_page.py` 生成的公开合成测试页，均非私人实拍照片。
- `README.md` 能力表逐项区分“通过验收 / 开发中未验收 / 未开始”，并注明合成图成绩不等于实拍验收成绩。

### 10.2 GitHub 远端克隆验证（同一台电脑，全新隔离目录）

在全新目录 `D:\PhoneBot-Remote-Verify-01` 执行：

```powershell
git clone -b migration/reproducible-project https://github.com/yuxinLi2007/PhoneBot.git D:\PhoneBot-Remote-Verify-01
```

这是从 GitHub 远端克隆，不是复制本地工程。克隆后 HEAD = `961b156a88df9c559316eab9b5785479d9b6e093`，已跟踪文件 98 个；初始不存在 `.venv/`、`logs/`、`data/`、`backup/`、`.cache/`、`eye_wifi/build/`、`eye_wifi/managed_components/`，`*.onnx` 为 0 个。

| 检查项 | 预期 | 实际结果 | 结论 |
| --- | --- | --- | --- |
| 远端 SHA 与本地一致 | 一致 | 均为 `961b156a88df9c559316eab9b5785479d9b6e093` | 通过 |
| 环境初始化 `setup.ps1` | 从零建 `.venv`、装固定依赖 | 退出码 0，133.4 秒；Python 3.11.7、OpenCV 5.1.0、NumPy 2.4.6、ONNX Runtime 1.20.1、RapidOCR 1.4.4 | 通过 |
| OCR 模型可恢复 | 按文档自动恢复，不入库 | RapidOCR 1.4.4 wheel 自带 3 个 ONNX 模型（检测 4,745,517 B、识别 10,857,958 B、方向分类 585,532 B），由 `pip` 自动安装；仓库内无 `*.onnx` | 通过 |
| 无板演示 `demo.ps1` | 正样本检出、负样本拒识、生成调试页 | 退出码 0，13.4 秒；正样本 3/3、负样本 3/3，合计 6/6；生成 `logs/demo/index.html` 与 `demo_result.json` | 通过（合成自测，非实拍验收） |
| 自动化测试 `test.ps1` | 稳定通过、私人数据用例如实跳过 | 连续两次退出码 0：`Ran 117 tests`、`OK (skipped=2)`，即 115 通过 / 2 跳过 / 0 失败（15.042 秒） | 通过 |
| 跳过原因 | 仅缺私人实拍样本 | `test_full_local_workflow`、`test_real_settings_pipeline_and_target_search` 缺少 `data/s02b/eval12/B03_settings_1_3.jpg` | 符合隐私边界 |
| 固件编译 `build-firmware.ps1` | 只编译、0 警告 0 错误 | 退出码 0，167.5 秒；ESP-IDF `v5.4.3-dirty`、目标 `esp32s3`；构建日志 warning 0 行、error 0 行；`eye_wifi.bin` 1,008,272 字节 | 通过（仅编译，未烧录） |
| 固件产物哈希 | 可与上次对照 | SHA-256 `C79A16E94C9766A984517C78E6609460287C198A3AB29A277A3EC69A77DD6530`；与第 6 节本机克隆的 `3A6187…` 不同但大小相同，因二进制内嵌构建日期（见第 8 节第 9 条） | 已记录差异 |
| 是否依赖旧目录 `D:\phonebot` | 无隐式依赖 | 克隆内所有 `.py/.ps1/.c/.h/.html/.json/.txt/CMake` 文件搜索 `D:\phonebot` 0 命中；四个脚本全部在新目录内独立通过 | 通过 |
| 测试与编译后工作树 | 保持干净 | `git status --short --branch` 无改动；仅 `.venv/`、`.cache/`、`logs/`、`eye_wifi/build/`、`eye_wifi/managed_components/` 被 `.gitignore` 忽略 | 通过 |
| README 步骤可执行性 | 文档命令可直接照做 | 第 4 节四条命令按原样依次执行，均退出码 0 | 通过 |

说明：以上仍是在**同一台 Windows 11 电脑**上、用**不同目录**完成的“远端克隆验证”，只能证明远端仓库内容自洽、可从零重建；它不是第二台实体电脑的换机验证。全程未连接 COM5、未烧录、未操作 SD 卡、未切换电脑 Wi-Fi、未启动摄像头采集。

### 10.3 验收、PR #1 合并与 main 核验（2026-12-29）

用户明确回复“确认验收 REPO-01，同意合并 PR #1”后，执行以下合并与核验：

| 检查项 | 实际结果 | 结论 |
| --- | --- | --- |
| Pull Request | PR #1 以普通 merge 合并到 `main`（未 squash、未强推、未改写共享历史、未修改仓库可见性） | 通过 |
| PR 状态与合并时间 | MERGED；2026-12-29T11:35:13Z | 通过 |
| 合并提交 | `2db4015dca276993178e109fd0cbe9ce0ec326e5` | 通过 |
| 远端 `main` SHA | `git ls-remote origin refs/heads/main` 返回与本地 `main` 相同的 `2db4015dca276993178e109fd0cbe9ce0ec326e5` | 通过 |
| 文件一致性 | 远端 `main` 与本地 `main` 均为 98 个已跟踪文件，逐 blob 比对 0 差异 | 通过 |
| 合并后回归 | 在同一台电脑的隔离远端克隆目录切到 `main`，`tools\test.ps1` 退出码 0；`Ran 117 tests`，`OK (skipped=2)`，即 115 通过 / 2 跳过 / 0 失败 | 通过 |
| 跳过原因 | 仍仅缺不入库的私人实拍样本 `data/s02b/eval12/B03_settings_1_3.jpg` | 符合隐私边界 |
| 测试后工作树 | `git status --short` 无改动（忽略目录除外） | 通过 |
| 第二台实体电脑验证 | 未执行；本次仍为同一台电脑上的 GitHub 远端克隆验证 | 未测，保留风险 |

说明：合并后的 `main` 已成为 PhoneBot 稳定基线；后续从 `main` 建立 `feat/s03-ocr` 恢复 S03。全程未连接 COM5、未烧录、未操作 SD 卡、未切换电脑网络、未启动摄像头采集。此次验收文档状态更新不改变受测源码内容。
