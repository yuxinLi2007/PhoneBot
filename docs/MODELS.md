# PhoneBot OCR 模型说明（S03 现状）

> 适用范围：`host/ocr/ocr_engine.py` 使用的本地中文 OCR。
> 模型文件**不在本仓库里**，也不随 Git 分发；它们由 Python 包 `rapidocr-onnxruntime==1.4.4` 随 wheel 一起安装到 `.venv`。

## 1. 用的是哪套模型

| 名称 | 角色 | 大小（字节） | SHA-256（大写） |
| --- | --- | ---: | --- |
| `ch_PP-OCRv4_det_infer.onnx` | 文本检测（DB） | 4,745,517 | `D2A7720D45A54257208B1E13E36A8479894CB74155A5EFE29462512D42F49DA9` |
| `ch_PP-OCRv4_rec_infer.onnx` | 文本识别（中文） | 10,857,958 | `48FC40F24F6D2A207A2B1091D3437EB3CC3EB6B676DC3EF9C37384005483683B` |
| `ch_ppocr_mobile_v2.0_cls_infer.onnx` | 文本方向分类 | 585,532 | `E47ACEDF663230F8863FF1AB0E64DD2D82B838FCEB5957146DAB185A89D6215C` |

合计 16,189,007 字节；文件互相独立，随包固定。以上数值来自开发机 `.venv` 中实际安装的这三个文件的 `Get-FileHash -Algorithm SHA256` 结果（2026-12-29）。

## 2. 来源、版本、许可

| 项目 | 内容 |
| --- | --- |
| 运行库 | `rapidocr-onnxruntime` **1.4.4**（PyPI 分发；项目主页 <https://github.com/RapidAI/RapidOCR>；文档 <https://rapidai.github.io/RapidOCRDocs>） |
| 运行库许可 | 包元数据声明 `License: Apache-2.0`（见 `.venv/Lib/site-packages/rapidocr_onnxruntime-1.4.4.dist-info/METADATA`） |
| 推理后端 | `onnxruntime` **1.20.1**（CPU）；**必须锁定**，1.32.0 在本机 `import` 时直接崩溃（0xC0000005），见 `docs/DECISIONS.md` D-017 |
| 模型族 | 百度 PaddleOCR **PP-OCRv4**（检测 / 识别）与 PP-OCR mobile **v2.0** 方向分类器，由 RapidOCR 转换并**内置于 wheel**（见该包 `RECORD` 中 `rapidocr_onnxruntime/models/…` 三行） |
| 模型许可 | 随 RapidOCR 包分发，受该包的分发条款约束（元数据声明 Apache-2.0）；上游 PaddleOCR 亦为 Apache-2.0 |

> 结论：因为模型已随 pip 包安装，**本仓库不需要、也不应该再保存 `.onnx` 文件**。
> 仓库 `.gitignore` 已忽略 `*.onnx`；任何人不得把模型拷贝进仓库提交。

## 3. 怎么获取（新电脑）

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1
```

`setup.ps1` 会按 `requirements.txt` 安装 `rapidocr-onnxruntime==1.4.4` 与 `onnxruntime==1.20.1`，模型随包落到：

```
.venv\Lib\site-packages\rapidocr_onnxruntime\models\
```

如果只想单独装这一个包：`.\.venv\Scripts\python.exe -m pip install rapidocr-onnxruntime==1.4.4 onnxruntime==1.20.1`。

## 4. 怎么校验（装完先核对一次）

```powershell
$m = '.\.venv\Lib\site-packages\rapidocr_onnxruntime\models'
Get-ChildItem $m -Filter *.onnx | ForEach-Object {
    "{0}`t{1}`t{2}" -f $_.Name, $_.Length, (Get-FileHash $_.FullName -Algorithm SHA256).Hash
}
```

逐行与第 1 节的「大小」「SHA-256」对照，三项全部一致才算装对。
也可以直接看包里自带的校验清单（不区分大小写，base64 形式 SHA-256）：

```powershell
Select-String -Path '.\.venv\Lib\site-packages\rapidocr_onnxruntime-1.4.4.dist-info\RECORD' -Pattern 'models/'
```

## 5. 在 PhoneBot 里怎么用

- 入口：`host/ocr/ocr_engine.py` → `get_engine()` 延迟 `from rapidocr_onnxruntime import RapidOCR`，按参数缓存引擎。
- 关键参数（`OcrConfig`）：`det_limit_side_len=960`、`det_limit_type="min"`、`det_box_thresh=0.5`、`det_unclip_ratio=1.6`、`rec_batch_num=16`；文字置信度低于 **0.55** 时目标搜索会拒绝输出坐标（`low_confidence_rejected`）。
- 全程 **CPU 本地推理**，不上传图片、不调用云端 API。
- 开发机实测（调试集，非验收）：单张端到端耗时均值约 2.29 s、中位 2.10 s、最大 4.61 s（见 `PROJECT_STATUS.md` 6.5）；S03 **尚未正式验收**。

## 6. 换模型或升级时

1. 先在 `docs/DECISIONS.md` 记一条决策（为什么换、换成什么、怎么验证）。
2. 更新 `requirements.txt` 的版本锁，并重跑 `tools/setup.ps1`。
3. 用第 4 节重新记录三个文件的大小与 SHA-256，更新本文件。
4. 跑 `.\tools\test.ps1`，并在真实流水线上抽测（不能只看单元测试）。
5. 模型文件永远不入库；报告里只写模型名称、版本与许可，不贴二进制。
