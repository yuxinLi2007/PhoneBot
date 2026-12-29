"""PhoneBot S02-B：摄像头坐标 <-> 屏幕归一化坐标映射，以及位置变化 / 校准失效检测。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from .screen_detector import ScreenDetection, quad_diag, quad_tilt_deg


# ----------------------------------------------------------------------------
# 坐标映射
# ----------------------------------------------------------------------------

class ScreenMapping:
    """由屏幕四边形和单应性矩阵建立三套坐标之间的映射：

    - 摄像头像素坐标 (x, y)（1600x1200 原图）
    - 矫正图像素坐标 (x', y')（rectified_size = W x H）
    - 屏幕归一化坐标 (u, v)，u,v ∈ [0,1]，(0,0)=屏幕左上，(1,1)=屏幕右下

    说明：屏幕的“上/左”以摄像头画面中看到的四边形上边为准，算法不做自动旋转；
    手机倒置或横屏时，矫正图内容会按摄像头画面方向保留。
    """

    def __init__(self, corners: np.ndarray, rectified_size: tuple, homography: np.ndarray):
        self.corners = np.asarray(corners, dtype=np.float32).reshape(4, 2)
        self.width, self.height = int(rectified_size[0]), int(rectified_size[1])
        self.H = np.asarray(homography, dtype=np.float64).reshape(3, 3)
        self.H_inv = np.linalg.inv(self.H)

    @classmethod
    def from_detection(cls, det: ScreenDetection) -> "ScreenMapping":
        if not det.ok or det.corners is None or det.homography is None or det.rectified_size is None:
            raise ValueError("检测未成功，无法建立坐标映射")
        return cls(det.corners, det.rectified_size, det.homography)

    def _apply(self, M: np.ndarray, x: float, y: float) -> tuple:
        p = M @ np.array([x, y, 1.0], dtype=np.float64)
        if abs(p[2]) < 1e-12:
            return (float("nan"), float("nan"))
        return (float(p[0] / p[2]), float(p[1] / p[2]))

    # 摄像头像素 -> 矫正图像素
    def camera_to_rect(self, x: float, y: float) -> tuple:
        return self._apply(self.H, x, y)

    # 矫正图像素 -> 摄像头像素
    def rect_to_camera(self, x: float, y: float) -> tuple:
        return self._apply(self.H_inv, x, y)

    # 摄像头像素 -> 归一化屏幕坐标
    def camera_to_normalized(self, x: float, y: float) -> tuple:
        rx, ry = self.camera_to_rect(x, y)
        return (rx / (self.width - 1), ry / (self.height - 1))

    # 归一化屏幕坐标 -> 摄像头像素
    def normalized_to_camera(self, u: float, v: float) -> tuple:
        return self.rect_to_camera(u * (self.width - 1), v * (self.height - 1))

    # 归一化屏幕坐标 -> 矫正图像素
    def normalized_to_rect(self, u: float, v: float) -> tuple:
        return (u * (self.width - 1), v * (self.height - 1))

    def info(self) -> dict:
        return {
            "rectified_size": [self.width, self.height],
            "center_normalized": [0.5, 0.5],
            "center_camera_px": [round(v, 2) for v in self.normalized_to_camera(0.5, 0.5)],
            "corners_camera_px": [[round(float(x), 2), round(float(y), 2)] for x, y in self.corners],
            "corner_norm": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
        }


# ----------------------------------------------------------------------------
# 位置变化 / 校准失效检测
# ----------------------------------------------------------------------------

@dataclass
class MotionReport:
    detection_ok: bool
    status: str                 # 稳定 / 位置变化 / 检测丢失
    recalibrate_required: bool
    corner_shift_px: float = 0.0      # 最大角点位移（摄像头像素）
    corner_shift_ratio: float = 0.0   # 位移 / 参考四边形对角线
    angle_change_deg: float = 0.0
    scale_change_ratio: float = 0.0
    tolerance: dict = field(default_factory=dict)
    message: str = ""

    def to_json(self) -> dict:
        return {
            "detection_ok": self.detection_ok,
            "status": self.status,
            "recalibrate_required": self.recalibrate_required,
            "corner_shift_px": round(self.corner_shift_px, 3),
            "corner_shift_ratio": round(self.corner_shift_ratio, 5),
            "angle_change_deg": round(self.angle_change_deg, 3),
            "scale_change_ratio": round(self.scale_change_ratio, 5),
            "tolerance": self.tolerance,
            "message": self.message,
        }


class ScreenTracker:
    """保存一次“已校准”的屏幕四边形作为参考，后续检测与参考比较，
    判断手机是否移动：超过阈值则标记需要重新校准（校准失效）。

    默认容差（可在构造时修改）：
      - 角点最大位移 ≤ 对角线 3%
      - 旋转角变化 ≤ 2.0°
      - 尺度（边长）变化 ≤ 3%
    """

    def __init__(self, shift_tolerance_ratio: float = 0.03,
                 angle_tolerance_deg: float = 2.0,
                 scale_tolerance: float = 0.03):
        self.shift_tolerance_ratio = float(shift_tolerance_ratio)
        self.angle_tolerance_deg = float(angle_tolerance_deg)
        self.scale_tolerance = float(scale_tolerance)
        self.ref_corners: Optional[np.ndarray] = None
        self.ref_diag: float = 0.0
        self.ref_tilt: float = 0.0
        self.ref_side: float = 0.0

    @property
    def has_reference(self) -> bool:
        return self.ref_corners is not None

    def set_reference(self, det: ScreenDetection) -> None:
        if not det.ok or det.corners is None:
            raise ValueError("检测未成功，不能设为参考")
        self.ref_corners = det.corners.astype(np.float32).copy()
        self.ref_diag = quad_diag(self.ref_corners)
        self.ref_tilt = quad_tilt_deg(self.ref_corners)
        s = self.ref_corners
        self.ref_side = 0.25 * (float(np.linalg.norm(s[1] - s[0]))
                                + float(np.linalg.norm(s[2] - s[1]))
                                + float(np.linalg.norm(s[3] - s[2]))
                                + float(np.linalg.norm(s[0] - s[3])))

    def clear(self) -> None:
        self.ref_corners = None
        self.ref_diag = 0.0
        self.ref_tilt = 0.0
        self.ref_side = 0.0

    def update(self, det: ScreenDetection) -> MotionReport:
        tol = {
            "shift_tolerance_ratio": self.shift_tolerance_ratio,
            "angle_tolerance_deg": self.angle_tolerance_deg,
            "scale_tolerance": self.scale_tolerance,
        }
        if not det.ok or det.corners is None:
            return MotionReport(
                detection_ok=False,
                status="检测丢失",
                recalibrate_required=True,
                tolerance=tol,
                message="当前帧没有检测到手机屏幕，参考校准可能已失效，请重新检测。",
            )
        if self.ref_corners is None:
            self.set_reference(det)
            return MotionReport(
                detection_ok=True,
                status="已建立参考",
                recalibrate_required=False,
                tolerance=tol,
                message="已把当前屏幕位置保存为参考位置。",
            )

        shifts = np.linalg.norm(det.corners.astype(np.float32) - self.ref_corners, axis=1)
        max_shift = float(shifts.max())
        shift_ratio = max_shift / max(self.ref_diag, 1e-6)

        tilt = quad_tilt_deg(det.corners)
        d_angle = tilt - self.ref_tilt
        while d_angle > 90.0:
            d_angle -= 180.0
        while d_angle < -90.0:
            d_angle += 180.0
        d_angle = abs(d_angle)

        s = det.corners
        cur_side = 0.25 * (float(np.linalg.norm(s[1] - s[0]))
                           + float(np.linalg.norm(s[2] - s[1]))
                           + float(np.linalg.norm(s[3] - s[2]))
                           + float(np.linalg.norm(s[0] - s[3])))
        scale_change = abs(cur_side - self.ref_side) / max(self.ref_side, 1e-6)

        moved = (shift_ratio > self.shift_tolerance_ratio
                 or d_angle > self.angle_tolerance_deg
                 or scale_change > self.scale_tolerance)
        if moved:
            return MotionReport(
                detection_ok=True,
                status="位置变化",
                recalibrate_required=True,
                corner_shift_px=max_shift,
                corner_shift_ratio=shift_ratio,
                angle_change_deg=d_angle,
                scale_change_ratio=scale_change,
                tolerance=tol,
                message="手机位置/角度/距离已超出容差，旧坐标系失效，需要重新检测并建立参考。",
            )
        return MotionReport(
            detection_ok=True,
            status="稳定",
            recalibrate_required=False,
            corner_shift_px=max_shift,
            corner_shift_ratio=shift_ratio,
            angle_change_deg=d_angle,
            scale_change_ratio=scale_change,
            tolerance=tol,
            message="屏幕位置与参考一致，可沿用当前坐标映射。",
        )
