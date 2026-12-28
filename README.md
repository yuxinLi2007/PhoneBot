# PhoneBot

用 ESP32-S3-EYE 采集手机画面，先验证中文语音指令能否在实拍画面里定位正确的按钮。首版由人点按，再用新画面验证页面变化。

[阶段报告](reports/) · [工期与验收步骤](reports/README.md) · [S01 首次串口记录](reports/S01-camera-draft.md) · [报告模板](reports/TEMPLATE.md)

## 怎么读进度

报告按阶段编号和版本存放。标为 draft 的文件保留当时的观察记录，不能当作验收通过。请以该阶段最新的正式报告为准。

| 阶段 | 验证目标 |
| --- | --- |
| S01 | 观察实时画面，保存 JPEG |
| S02 | 用九点图验证手机坐标定位 |
| S03 | 根据中文按钮文字在照片上标点 |
| S04 | 通过电脑麦克风说出目标名称 |
| S05 | 语音、定位、手动点击和页面复核联测 |

## 在 VS Code 里继续工作

本仓库用来保存脱敏的测试记录和记录工具。板上固件工程仍保留在本地。请让 Cline 把本仓库中的 `.clinerules/phonebot-reports.md`、`reports/` 和 `tools/phonebot_report.py` 放进当前 PhoneBot 工作区，已有同名文件先比对差异，保留本地内容。无需替换工程或改动现有 Git 远程地址。

每阶段实测后，请让 Cline 按[记录规则](.clinerules/phonebot-reports.md)生成报告、核对隐私、上传单个文件并验证远端内容。发布工具需要 Python 3.8 或更高版本和已登录的 GitHub CLI。网络不可用时先在本地保存，恢复联网后再同步。提交号与报告链接用于确认同步是否完成。
