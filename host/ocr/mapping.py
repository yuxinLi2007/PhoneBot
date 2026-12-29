"""PhoneBot S03：三套坐标之间的映射（复用 S02 的 ScreenMapping）。

背景（见 docs/DECISIONS.md D-016）：
  eye_wifi 固件为了传感器安装方向，设置了 `set_vflip(s, 1)`，摄像头输出画面左右镜像。
  S02 的 `ScreenMapping` 以“摄像头画面里看到的四边形”为基准，得到的矫正图方向与摄像头画面一致，
  也就是说矫正图上的文字是左右反的，直接 OCR 识别率很差。S03 在 OCR 前把矫正图水平翻转成
  “可读方向矫正图”，本模块负责把这三套坐标统一起来：

    1. 摄像头原始像素坐标   camera_px   (1600x1200 原图，左上角为原点)
    2. 可读矫正图像素坐标   rect_px     (水平翻转后、人正常阅读方向的矫正图，W x H)
    3. 手机屏幕归一化坐标   screen_norm (u, v) ∈ [0,1]²，u 向右、v 向下，(0,0)=手机屏幕左上角

  翻转关系：可读矫正图 (x_f, y_f)  ←→  未翻转矫正图 (W-1-x_f, y_f)
  归一化坐标按“可读方向”定义：u = x_f/(W-1)，v = y_f/(H-1)，因此也等于手机真实界面上的相对位置，
  后续机械坐标转换（S05）只需要使用 (u, v)。

只读复用 S02 的 ScreenMapping，不修改其算法。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol, Sequence

import numpy as np

from ..vision.coordinates import ScreenMapping
from ..vision.screen_detector import ScreenDetection


@dataclass
class TargetPoint:
    """一个目标点在三套坐标系里的位置。"""

    camera_px: tuple
    rect_px: tuple
    screen_norm: tuple

    def to_json(self) -> dict:
        return {
            "camera_px": [round(float(self.camera_px[0]), 2), round(float(self.camera_px[1]), 2)],
            "rect_px": [round(float(self.rect_px[0]), 2), round(float(self.rect_px[1]), 2)],
            "screen_norm": [round(float(self.screen_norm[0]), 5), round(float(self.screen_norm[1]), 5)],
        }


class MechanicalTransform(Protocol):
    """S05 机械坐标转换的标准接口（当前阶段只用模拟点击坐标，不实现机械控制）。

    约定：输入手机屏幕归一化坐标 (u, v) ∈ [0,1]²（可读方向），输出机械坐标（例如毫米）。
    """

    def screen_to_machine(self, u: float, v: float) -> tuple:
        ...  # pragma: no cover - 接口定义


class ReadableScreenMapping:
    """在 S02 `ScreenMapping` 之上加一层“矫正图水平翻转”的坐标映射。

    flip_horizontal=False 时退化成 ScreenMapping 本身的方向（用于非镜像图源 / 单元测试对照）。
    """

    def __init__(self, mapping: ScreenMapping, flip_horizontal: bool = True):
        self.base = mapping
        self.flip_horizontal = bool(flip_horizontal)
        self.width = int(mapping.width)
        self.height = int(mapping.height)

    # ---- 构造 ----
    @classmethod
    def from_detection(cls, det: ScreenDetection, flip_horizontal: bool = True) -> "ReadableScreenMapping":
        return cls(ScreenMapping.from_detection(det), flip_horizontal=flip_horizontal)

    @classmethod
    def from_corners(cls, corners, rectified_size, homography, flip_horizontal: bool = True) -> "ReadableScreenMapping":
        return cls(ScreenMapping(corners, rectified_size, homography), flip_horizontal=flip_horizontal)

    # ---- 可读矫正图 <-> 未翻转矫正图（纯翻转） ----
    def readable_to_raw(self, x: float, y: float) -> tuple:
        if self.flip_horizontal:
            return (self.width - 1 - float(x), float(y))
        return (float(x), float(y))

    def raw_to_readable(self, x: float, y: float) -> tuple:
        return self.readable_to_raw(x, y)   # 翻转是自反的

    # ---- 可读矫正图像素 -> 摄像头像素 ----
    def rect_to_camera(self, x: float, y: float) -> tuple:
        rx, ry = self.readable_to_raw(x, y)
        return self.base.rect_to_camera(rx, ry)

    # ---- 摄像头像素 -> 可读矫正图像素 ----
    def camera_to_rect(self, x: float, y: float) -> tuple:
        rx, ry = self.base.camera_to_rect(x, y)
        return self.raw_to_readable(rx, ry)

    # ---- 可读矫正图像素 <-> 屏幕归一化 ----
    def rect_to_norm(self, x: float, y: float) -> tuple:
        return (float(x) / (self.width - 1), float(y) / (self.height - 1))

    def norm_to_rect(self, u: float, v: float) -> tuple:
        return (float(u) * (self.width - 1), float(v) * (self.height - 1))

    # ---- 屏幕归一化 <-> 摄像头像素 ----
    def norm_to_camera(self, u: float, v: float) -> tuple:
        return self.rect_to_camera(*self.norm_to_rect(u, v))

    def camera_to_norm(self, x: float, y: float) -> tuple:
        return self.rect_to_norm(*self.camera_to_rect(x, y))

    # ---- 便捷：从可读矫正图坐标生成三套坐标 ----
    def make_point(self, rect_x: float, rect_y: float) -> TargetPoint:
        cx, cy = self.rect_to_camera(rect_x, rect_y)
        u, v = self.rect_to_norm(rect_x, rect_y)
        return TargetPoint(camera_px=(cx, cy), rect_px=(float(rect_x), float(rect_y)),
                           screen_norm=(u, v))

    # ---- 后续机械坐标的标准出口（S05 使用） ----
    def to_mechanical(self, point: TargetPoint, transform: MechanicalTransform) -> tuple:
        u, v = point.screen_norm
        return transform.screen_to_machine(u, v)

    def info(self) -> dict:
        return {
            "rectified_size": [self.width, self.height],
            "flip_horizontal": self.flip_horizontal,
            "corners_camera_px": [[round(float(x), 2), round(float(y), 2)] for x, y in self.base.corners],
            "center_camera_px": [round(float(c), 2) for c in self.norm_to_camera(0.5, 0.5)],
            "center_screen_norm": [0.5, 0.5],
        }


def roundtrip_report(mapping: ReadableScreenMapping,
                     rect_points: Optional[Sequence[Sequence[float]]] = None) -> dict:
    """正→反 与 反→正 往返误差统计（单元测试与报告用）。"""
    if rect_points is None:
        w, h = mapping.width, mapping.height
        rect_points = [(0, 0), (w - 1, 0), (w - 1, h - 1), (0, h - 1),
                       (w / 2.0, h / 2.0), (w * 0.25, h * 0.75), (w * 0.8, h * 0.2)]
    err_rc = []   # 矫正图 -> 摄像头 -> 矫正图
    err_cn = []   # 摄像头 -> 归一化 -> 摄像头
    for (x, y) in rect_points:
        cx, cy = mapping.rect_to_camera(x, y)
        x2, y2 = mapping.camera_to_rect(cx, cy)
        err_rc.append(float(np.hypot(x2 - x, y2 - y)))
        u, v = mapping.rect_to_norm(x, y)
        cx2, cy2 = mapping.norm_to_camera(u, v)
        err_cn.append(float(np.hypot(cx2 - cx, cy2 - cy)))
    return {
        "n": len(rect_points),
        "rect_to_camera_to_rect_max_px": round(max(err_rc), 6),
        "norm_to_camera_to_norm_max_px": round(max(err_cn), 6),
    }
