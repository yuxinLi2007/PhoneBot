# -*- coding: utf-8 -*-
"""按需生成公开的 S02-B 合成测试图（只用于自动化测试，不是验收样本）。

合成图约 45 MB，仓库不保存它们。首次运行依赖合成图的测试时，本模块调用
``host/tests/make_synthetic.py`` 把它们确定性生成到 ``<仓库根>/.cache/s02b/synthetic``
（该目录被 .gitignore 忽略，不入库，也不会上传）。

这些图完全由公开代码合成：桌面 + 手机轮廓 + 屏幕内容 + 真值角点 ``_gt.json``，
不含任何真实拍摄照片、个人信息或设备凭据。
"""
from __future__ import annotations

import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SYN_DIR = ROOT / ".cache" / "s02b" / "synthetic"

# 目前测试实际读取的最小集合（整套生成器一次会产出 15 张图 + _gt.json）。
REQUIRED = (
    "_gt.json",
    "syn_01_white_page.png",
    "syn_02_settings_light.png",
    "syn_03_settings_dark.png",
    "neg_03_white_paper.png",
)

_lock = threading.Lock()


def ensure_synthetic() -> Path:
    """确保合成测试图存在；缺失时当场生成。返回目录路径。"""
    with _lock:
        if all((SYN_DIR / name).is_file() for name in REQUIRED):
            return SYN_DIR
        from host.tests import make_synthetic

        make_synthetic.OUT_DIR = SYN_DIR
        make_synthetic.main()
    missing = [name for name in REQUIRED if not (SYN_DIR / name).is_file()]
    if missing:
        raise RuntimeError("合成测试图生成不完整: " + ", ".join(missing))
    return SYN_DIR