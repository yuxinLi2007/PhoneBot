# PhoneBot Git 工作流规范

> 适用范围：PhoneBot 仓库（`yuxinLi2007/PhoneBot`，Private）的全部开发，包括固件、电脑端代码、测试、工具、文档与阶段报告。
> 本文件是 `AGENTS.md` 第 13 节的完整版本。**每次开工先读 `AGENTS.md` 与 `PROJECT_STATUS.md`。**
> 建立于 REPO-01（2026-12-29），取代此前“报告工具直接向 `main` 上传单个 Markdown 文件”的旧做法。

---

## 1. 唯一工作区

- 仓库本身（`git rev-parse --show-toplevel` 指向的目录）是**唯一**开发工作区。
- 不再使用“工程目录 + 另开一个报告克隆”的双目录结构：源码、测试、文档、报告都在同一个工作树里，一次提交即可追溯到同一版本。
- 原工程目录与旧报告克隆 `phonebot-github` 只作为历史保留，不再写入，也不删除。
- 每次开工前：

```powershell
git status --short --branch      # 工作树是否干净、在哪个分支
git branch -vv                   # 本地分支与上游
git log -1 --oneline             # 最新提交
git fetch origin                 # 能联网时先同步远端引用
```

- 发现**未提交修改、未跟踪文件、分叉或他人改动**时：先保留双方内容，弄清来源再动手；不得 `git reset --hard`、`git checkout -- .`、`git clean -fd` 去“清理”别人的工作。
- 只在**工作区干净且可以快进**时更新主线：

```powershell
git switch main
git pull --ff-only
```

- 不得原地 `git init`、不得把内层 `.git`、`.venv`、`build/`、`managed_components/` 带进仓库。

## 2. 分支模型

| 分支 | 用途 | 说明 |
| --- | --- | --- |
| `main` | 稳定、可接手的版本 | 只接受经审查/测试的合并；**禁止直接在 `main` 上开发或提交** |
| `migration/reproducible-project` | REPO-01 仓库迁移 | 历史分支；已完成并通过验收，PR #1 已合并（merge commit `2db4015`）；本机与 GitHub 远端克隆复验通过，保留备查 |
| `feat/<名称>` | 新功能 | 当前下一步 S03：`feat/s03-ocr`（从 `main` 建立） |
| `fix/<名称>` | 缺陷修复 | 例如 `fix/network-proxy-bypass` |
| `test/<名称>` | 只补测试 | 例如 `test/s02b-negatives` |
| `docs/<名称>` | 只改文档/报告 | 例如 `docs/repo01-report` |
| `chore/<名称>` | 工程杂务 | 依赖升级、脚本、CI 等 |

规则：

- 一个分支只做一件事；从最新的目标分支切出：`git switch -c feat/s03-ocr main`。
- 分支名用小写英文、数字和短横线。
- **禁止**在 `main` 上直接开发；**禁止**强推（`--force` / `--force-with-lease`）；**禁止**改写已经共享的历史（`rebase`/`amend` 只用于自己尚未推送的本地提交）。
- 分支合并后可以删除本地/远端分支，但**不得删除历史提交与正式报告**。
- 同一时间只在一个分支上推进一个阶段；未合并的分支不要被“顺手”合并进别的分支。

## 3. 提交规范

### 3.1 提交信息

格式：

```
type(scope): 中文摘要
```

- `type` 取值：`feat`（新功能）、`fix`（修复）、`test`（测试）、`docs`（文档/报告）、`build`（构建/依赖/脚本）、`refactor`（重构）、`chore`（杂务）。
- `scope`：受影响的模块，如 `network`、`vision`、`ocr`、`firmware`、`reports`、`repo`。
- 摘要用中文、动宾结构、不超过约 40 字，说明“做了什么”。
- 例子：
  - `fix(network): 修复局域网请求受系统代理影响的问题`
  - `feat(vision): 增加深色界面候选掩膜`
  - `test(ocr): 补充目标不存在的拒绝用例`
  - `docs(reports): 添加 REPO-01 本地迁移报告`
  - `chore(repo): 导入 PhoneBot 工程并建立可移植工作区`

### 3.2 一次提交只做一件能说明白的事

- 不把“改功能 + 改文档 + 改格式”混进一个提交；不把无关文件混进来。
- 迁移已有成果时，提交名要描述“导入现状”，**不得伪造历史开发过程**（例如把 S01/S02/S03 的成果拆成若干“看起来像当时提交”的假提交）。
- 一个提交如果改了受测代码，测试结果必须对应这次提交（见第 5 节）。

### 3.3 暂存：逐路径，不用 `git add .`

```powershell
git add -- host/vision/screen_detector.py host/tests/test_s02b_units.py
git diff --cached --stat          # 都暂存了什么
git diff --cached --check         # 空白/冲突标记检查
git diff --cached                 # 完整看一遍暂存差异（必须看）
git commit -m "feat(vision): 中文摘要"
```

- **禁止** `git add .`、`git add -A`、`git add --all`、`git commit -a`。
- 二进制资源（图片 fixture、`target.png`）单独确认用途和大小，确认有分发许可。
- 提交前做敏感信息扫描（第 6 节）。

## 4. 禁止入库的内容

以下内容**永远不提交**（`.gitignore` 已覆盖大部分，但 `git add` 逐路径时仍要人工确认）：

- 真实手机实拍照片、屏幕截图、人工标注 GT、`.s03gt.json`、`data/**`；
- 原始串口日志、运行日志 `logs/**`、上传回执 `reports/_receipts/**`；
- 家庭 Wi-Fi 名称/密码、热点密码、访问码 `X-PhoneBot-Token`、令牌、私钥、API Key；
- Flash 整片备份、固件备份目录 `backup/**`、恢复说明；
- `.venv/`、`__pycache__/`、`eye_wifi/build/`、`eye_wifi/managed_components/`、`.cache/`；
- OCR 模型文件（`.onnx`）等第三方可再分发许可不明确的二进制；
- 含个人机器路径（例如用户主目录、带盘符的工程绝对路径）的配置与文档。

**只保留在本机**的目录：`data/`、`logs/`、`backup/`、`.cache/`、`reports/_receipts/`、`.venv/`。

## 5. 测试验证流程（每个阶段必须遵守）

顺序是固定的：**先提交受测代码 → 基于明确的提交做验证 → 再单独提交脱敏报告。**

1. **提交受测代码。** 工作树干净后记下代码提交 SHA：`git rev-parse --short HEAD`。
2. **基于该提交做验证。** 验证的环境、命令、结果都记录完整：
   - 依赖：`powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1`
   - 无板演示：`.\tools\demo.ps1`
   - 自动化测试：`.\tools\test.ps1`（或 `python -m unittest discover -s host/tests -v`）
   - 固件只编译：`.\tools\build-firmware.ps1`（永不烧录）
   - 需要真机/实拍的验收：单独记录，**不能用合成结果代替**；没有做的就写“未测/待验收”。
3. **报告单独提交。** 报告放在 `reports/`，先本地检查再提交：

```powershell
.\.venv\Scripts\python.exe .\tools\phonebot_report.py S03-ocr-v1.md    # 打印 LOCAL OK 才可提交
git add -- reports/S03-ocr-v1.md
git commit -m "docs(reports): 添加 S03 OCR 验收报告"
```

4. 报告里必须写：**受测代码的 Commit SHA**、环境（操作系统 / Python / ESP-IDF / 依赖版本）、
   样本来源与数量、验收标准、实际命令、实测结果（通过/失败/跳过）、失败项与原因、**未测范围**、下一步。
5. **代码再改就重测关联项**，并在报告的新版本里写明新的受测 SHA。不得用旧结果给新代码背书。
6. 报告自身的提交 SHA 在提交之后才能知道，**不复写进报告正文**（由交付说明或提交信息给出）。
7. 状态行三选一，单独一行：`**状态：通过**`、`**状态：待验收**`、`**状态：未通过**`。证据不足只能写“待验收”。
8. 测试的“跳过”不是“通过”：报告里分别写通过数、失败数、跳过数和跳过原因。

## 6. 提交前敏感信息检查

在每个提交之前，对**暂存的路径**做一次快速扫描（只报文件名与类型，不打印值）：

```powershell
git diff --cached --name-only | ForEach-Object {
  if (Test-Path -LiteralPath $_ -PathType Leaf) {
    Select-String -LiteralPath $_ -Pattern 'ghp_|github_pat_|sk-[A-Za-z0-9]{12}|BEGIN .*PRIVATE KEY|[A-Za-z]:\\' -Quiet
  }
}
```

- 命中 `ghp_`、`github_pat_`、`sk-`、私钥、真实 SSID/密码/访问码 → **停止提交**，删掉或改为示例值。
- 报告正文再按 `tools/phonebot_report.py` 的规则自检一次。
- 允许出现的示例值：`PhoneBot-XXXX`、`<开发板局域网IP>`、`<工作区>`、`127.0.0.1`。

## 7. 阶段报告、版本与追溯

- 报告文件名：`<阶段>-<主题>-v<版本>.md`，例如 `S02-calibration-v1.md`、`NET01-network-v1.md`、`REPO01-migration-v1.md`。
  `tools/phonebot_report.py` 接受 `S01..S05`、`NET01..NET99`、`REPO01..REPO99`。
- **保留历史原文**：正式报告一旦提交就不再改写；勘误或补充另发 `-v2`、`-v3`，并在新版本里说明改了哪里。
- 草稿（`*-draft*.md`）只作历史记录，不能当验收结论。
- 每个阶段要能回答三件事：**这份结论对应哪一笔源码提交（SHA）**、**在什么环境用什么命令测的**、**哪份报告写了结果**。
- 追溯方法：

```powershell
git log --oneline -- reports/S02-calibration-v1.md   # 报告是哪次提交加的
git show <commit> --stat                              # 那次提交改了什么
```

## 8. GitHub 同步（获得授权之后）

**没有用户明确授权，不得 `git push`。** 报告上传的旧许可**不**等于源码发布许可。

获授权后的标准流程：

1. 确认范围：只推送用户确认过的分支到 `yuxinLi2007/PhoneBot`（Private）。目标远端先核对：`git remote -v`（含凭据的 URL 不打印）。
2. 推送**工作分支**（不直接推 `main`）：
   ```powershell
   git push -u origin migration/reproducible-project
   ```
3. 核验远端：
   ```powershell
   git ls-remote origin refs/heads/migration/reproducible-project   # 与本地 git rev-parse HEAD 对比
   git fetch origin
   git diff --stat HEAD origin/migration/reproducible-project        # 应为空
   ```
   用 GitHub API / 网页再核对关键文件大小或内容。
4. 按授权创建 PR（`gh pr create --base main --head <branch>`）并说明：改了哪些文件、测试结果、报告链接、受测代码 SHA。是否合并、何时合并由用户决定。
5. 同步失败或未完成时，必须写清“**本地已提交、远端未同步**”，不得说“已上传”。

**禁止**：`git push --force`、向 `main` 强推、删除远端分支/历史、修改仓库可见性、修改全局代理或关闭 TLS 校验、上传到公共位置或其他账号。

## 9. 报告工具

- `tools/phonebot_report.py <文件名>`：只做**离线检查**（文件名、阶段标题、唯一状态行、大小、敏感词），打印 `LOCAL OK`。
- 旧的 `--send` / `--ensure-repo` 单文件上传入口**自 REPO-01 起停用**，调用会直接报错。原因：它会绕过分支直接往 `main` 写文件，导致 `main` 与开发分支分裂，也无法与源码提交对应。
- 报告随 Git 分支提交、随 PR 合并；不再有“单独上传一份 Markdown”的路径。

## 10. 跨电脑交接

1. 在新电脑上克隆：`git clone https://github.com/yuxinLi2007/PhoneBot.git`。
2. **检出实际工作分支**（未合并时不要只拉 `main`）：当前 `main` 已是 REPO-01 后的稳定基线；恢复 S03 时从 `main` 新建 `feat/s03-ocr`。
3. 按 [`docs/HANDOFF.md`](HANDOFF.md) 安装依赖、跑 `demo` / `test` / `build-firmware`。
4. 私人数据（`data/`、`logs/`、`backup/`）与 `.venv` **不随 Git 迁移**，需要时从原电脑经 U 盘等物理方式自行拷贝；
   没有这些数据时，依赖它们的测试会如实 `skipped`。
5. 交接说明至少包含：仓库、分支、最新提交 SHA、测试情况、报告链接、下一条该执行的命令。

## 11. 常见错误与处理

| 现象 | 处理 |
| --- | --- |
| `git status` 里有不该提交的文件 | 不要 `git add` 它；把规则补进 `.gitignore` 并单独提交 `chore(repo): …` |
| 提交信息写错/漏了文件 | 还没推送：`git commit --amend`；已推送：追加一个新提交，不改写共享历史 |
| `git pull` 报分叉 | 先看 `git log --graph --oneline --all -20`，保留双方内容，必要时开分支合并；不要硬重置 |
| 误把敏感文件提交了 | **不要推送**。若未推送，改写本地提交把文件去掉；若已推送，立即告知用户并按用户指示处理（轮换凭据、清理历史需单独授权） |
| 验证时改了代码 | 提交新代码 → 重新验证 → 在报告新版本里写新的受测 SHA |
| 远端推送被拒（non-fast-forward） | 先 `git fetch`，基于最新远端提交整合后再推；**不得强推** |
