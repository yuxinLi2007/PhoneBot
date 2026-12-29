"""PhoneBot S02-B：无标记普通手机屏幕自动检测（OpenCV 传统视觉）。

不依赖 target.png，也不依赖任何彩色标记。输入一张摄像头拍摄的 BGR 图像，
输出：屏幕四边形角点、倾斜角、宽高比、透视矫正图、单应性矩阵、质量评分、
检测失败原因和耗时。

算法流程：
  1. 缩放到工作分辨率，灰度化 + 高斯滤波；
  2. 生成多路候选掩膜：Otsu 亮度阈值、分位数亮度阈值、自适应阈值、Canny 边缘闭运算；
  3. 轮廓 -> 凸包 -> approxPolyDP 得到四边形候选；
  4. 对每个候选做几何/图像评分：
     宽高比、角点角度、边缘支持度、内外亮度对比、面积先验、内部内容密度；
  5. 选最高分候选；在原分辨率上用“边线采样 + 鲁棒直线拟合 + 交点”细化角点；
  6. 计算单应性、透视矫正图、倾斜角、质量评分；不满足阈值时明确返回失败原因。

所有阈值集中在 DetectConfig，便于按实测效果调参并记录到报告。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

import cv2
import numpy as np


# ----------------------------------------------------------------------------
# 配置
# ----------------------------------------------------------------------------

@dataclass
class DetectConfig:
    """检测参数（可通过 CLI/JSON 覆盖，修改需记录到报告）。"""

    # 工作分辨率
    work_width: int = 800

    # 几何约束
    min_area_ratio: float = 0.080      # 屏幕四边形面积 / 整幅图像面积 的下限（固定机位，手机占画面 8% 以上）
    area_full_ratio: float = 0.30      # 面积先验满分点（达到该面积比例记满分）
    max_area_ratio: float = 0.90       # 上限（接近整图的框通常是背景）
    aspect_min: float = 1.50           # 长边/短边 下限（4:3 平板≈1.33、A4 纸≈1.41 会被拒绝）
    aspect_max: float = 2.50           # 长边/短边 上限（21:9 手机 ≈2.33）
    aspect_ideal_lo: float = 1.60      # 常见手机屏幕宽高比范围（打分满分区间）
    aspect_ideal_hi: float = 2.35
    corner_angle_min: float = 48.0     # 允许的透视内角范围（度）
    corner_angle_max: float = 132.0
    angle_ideal_dev: float = 35.0      # 内角偏离 90° 的容忍（打分归一化用）

    # 评分权重（总和 1.0）
    w_aspect: float = 0.22
    w_angle: float = 0.14
    w_edge: float = 0.24
    w_contrast: float = 0.12
    w_area: float = 0.14
    w_content: float = 0.14

    # 阈值
    min_score: float = 0.55            # 低于该分数判为检测失败
    min_edge_support: float = 0.15     # 边缘支持度硬下限
    contrast_norm: float = 60.0        # |内外亮度差| 达到该值记满分
    content_norm: float = 0.010        # 内部边缘像素密度达到该值记满分
    min_content_density: float = 0.002 # 内部边缘密度低于该值视为空白/息屏，判失败
    border_margin_ratio: float = 0.012 # 候选边贴图像边界的判罚距离（相对短边）
    border_factor: float = 0.80        # （兼容保留）旧的单一贴边罚分系数
    border_top_factor: float = 0.85    # 仅上边贴画幅的罚分（允许手机顶部部分出画）
    border_side_factor: float = 0.70   # 左/右/下任一边贴画幅的罚分（逐边累乘）
    big_area_ratio: float = 0.85       # 超过该面积比例再乘罚分
    big_area_factor: float = 0.85
    # 对边长度失衡罚分：手机俯拍轻度倾斜时，对边长度应大致接近；
    # 若某组对边相差超过 15%，通常是候选被桌面暗区或背景边拉成明显梯形。
    quad_balance_start: float = 1.15   # 对边长度比（长边/短边）开始罚分的阈值
    quad_balance_slope: float = 1.60   # 超过阈值后每 1.0 比值减少的系数
    quad_balance_floor: float = 0.50   # 罚分下限

    # 轮廓近似
    eps_list: tuple = (0.008, 0.012, 0.018, 0.025, 0.035, 0.05)

    # 直边直线拟合候选（minAreaRect 分区 + 逐边 fitLine + 相邻求交）
    # 圆角机身用 approxPolyDP 只能得到“切角线”，该策略改为拟合每条直边的延长线。
    use_linefit_candidates: bool = True
    linefit_band_frac: float = 0.03       # 边带厚度（相对 minAreaRect 长边）
    linefit_corner_cut_frac: float = 0.10  # 每条边两端排除比例（避开圆角弧段）
    # linefit 候选本身就是“直边延长线交点”（与人工标注口径一致），
    # 默认不再做角点细化/RANSAC，避免角点被更强的机身外缘/圆角弧吸走。
    refine_linefit: bool = False

    # 角点细化
    refine: bool = True
    refine_edge_min: float = 18.0      # 方向梯度幅值下限
    refine_max_shift_ratio: float = 0.06  # 细化后角点相对对角线的最大允许位移
    refine_max_off_ratio: float = 0.025     # 角点细化法向搜索半径（相对边长）
    refine_max_off_lo: float = 6.0
    refine_max_off_hi: float = 22.0
    refine_max_off_ratio_display: float = 0.010  # 已做显示区细化时的搜索半径（更保守）
    refine_max_off_hi_display: float = 9.0

    # 角点细化（第二级）：RANSAC 直线拟合
    # 在每条边法向 +-R 内收集全部梯度局部峰，用 RANSAC 拟合“支持度最高的直线”，
    # 再求相邻直线交点（即“直边延长线交点”，与人工标注口径一致，可消除圆角切角偏差）。
    refine_ransac: bool = True
    refine_ransac_r_ratio: float = 0.05   # 搜索半径相对边长比例
    refine_ransac_r_lo: float = 25.0      # 搜索半径下限（原图像素）
    refine_ransac_r_hi: float = 70.0      # 搜索半径上限（原图像素）
    refine_ransac_min_grad: float = 14.0  # 梯度幅值下限（Sobel 3x3）
    refine_ransac_tol: float = 1.25       # 内点容差（原图像素）
    refine_ransac_span: float = 0.45      # 内点沿边方向的最小跨度（相对边长）
    refine_ransac_iters: int = 300        # RANSAC 迭代次数
    refine_ransac_seed: int = 12345       # 固定随机种子（保证可复现）
    refine_ransac_max_shift_ratio: float = 0.12  # 细化后角点最大位移（相对对角线）

    # 显示区细化（区分手机外壳与真实显示区域）
    refine_display: bool = False   # 默认关闭：候选即显示区，内缩搜索易被内容边吸走
    display_max_inset: float = 0.14     # 单侧边框最大允许内缩比例（相对画布边长）
    display_min_ratio: float = 0.60     # 显示区宽/高相对外壳的最小比例
    display_line_rel: float = 0.30      # 内层边界梯度峰值相对搜索区最大值的比例下限
    display_line_min: float = 6.0       # 内层边界梯度峰值绝对下限（Sobel 3x3）
    display_line_support: float = 0.55  # 边界线沿整条边的一致度下限
    display_ring_bright_tol: float = 25.0  # 边框环带平均亮度不得比屏幕内部高太多
    display_ring_edge_max: float = 0.20    # 边框环带内边缘像素密度上限

    # 透视矫正
    rectified_short_side: int = 720    # 矫正图短边像素（长边按实测宽高比计算）

    def to_dict(self) -> dict:
        d = asdict(self)
        d["eps_list"] = list(self.eps_list)
        return d


# ----------------------------------------------------------------------------
# 数据结构
# ----------------------------------------------------------------------------

@dataclass
class QuadCandidate:
    quad: np.ndarray          # 4x2 float32，工作分辨率坐标，顺序 TL,TR,BR,BL
    score: float
    parts: dict
    strategy: str
    area_ratio: float
    aspect: float
    angles: list


@dataclass
class ScreenDetection:
    ok: bool
    reason_code: str
    reason_text: str
    quality: float = 0.0
    quality_level: str = "无"
    elapsed_ms: float = 0.0
    corners: Optional[np.ndarray] = None       # 4x2 float32，原图坐标，TL,TR,BR,BL
    center: Optional[tuple] = None             # 原图坐标 (x, y)
    tilt_deg: float = 0.0                      # 屏幕在图像中的旋转角（度，顺时针为正）
    aspect: float = 0.0                        # 长边/短边
    area_ratio: float = 0.0
    rectified_size: Optional[tuple] = None     # (w, h)
    homography: Optional[np.ndarray] = None    # 3x3，原图坐标 -> 矫正图像素坐标
    rectified: Optional[np.ndarray] = None     # BGR 矫正图（可选返回）
    debug_edges: Optional[np.ndarray] = None   # 工作分辨率边缘图（仅调试用，不写 JSON）
    candidates: list = field(default_factory=list)   # 调试用候选（dict）
    diagnostics: dict = field(default_factory=dict)
    config: Optional[dict] = None

    # ---- 便捷属性 ----
    @property
    def center_normalized(self) -> tuple:
        return (0.5, 0.5) if self.ok else (None, None)

    def corners_list(self) -> Optional[list]:
        if self.corners is None:
            return None
        return [[float(x), float(y)] for x, y in self.corners]

    def to_json(self) -> dict:
        """结构化结果（不含图像数组，可写入本地 JSON 日志）。"""
        return {
            "ok": self.ok,
            "reason_code": self.reason_code,
            "reason_text": self.reason_text,
            "quality": round(self.quality, 2),
            "quality_level": self.quality_level,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "corners": self.corners_list(),
            "center": None if self.center is None else [float(self.center[0]), float(self.center[1])],
            "center_normalized": list(self.center_normalized),
            "tilt_deg": round(self.tilt_deg, 3),
            "aspect": round(self.aspect, 4),
            "area_ratio": round(self.area_ratio, 4),
            "rectified_size": None if self.rectified_size is None else list(self.rectified_size),
            "homography": None if self.homography is None else self.homography.tolist(),
            "diagnostics": self.diagnostics,
        }


FAIL_TEXT = {
    "OK": "检测成功",
    "INVALID_IMAGE": "输入图像无效或无法读取",
    "NO_CANDIDATE": "未找到任何四边形候选（画面中可能没有手机屏幕）",
    "ASPECT_REJECTED": "候选四边形的宽高比都不像手机屏幕",
    "ANGLE_REJECTED": "候选四边形的角点角度都不像矩形屏幕",
    "AREA_REJECTED": "候选四边形面积过小或过大",
    "LOW_SCORE": "存在候选区域，但综合评分低于阈值，拒绝输出坐标",
    "WEAK_EDGE": "候选区域边缘支持度不足，拒绝输出坐标",
    "BLANK_REJECTED": "候选区域内部没有文字/图标等内容（可能是息屏或空白矩形），拒绝输出坐标",
}


# ----------------------------------------------------------------------------
# 几何工具
# ----------------------------------------------------------------------------

def polygon_area(pts: np.ndarray) -> float:
    x = pts[:, 0].astype(np.float64)
    y = pts[:, 1].astype(np.float64)
    return float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def order_quad(points: np.ndarray) -> np.ndarray:
    """把 4 个点排成 TL, TR, BR, BL（以图像中所见为准，顺时针）。"""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    c = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    pts = pts[np.argsort(ang)]          # y 轴向下时，角度升序 = 顺时针
    start = int(np.argmin(pts[:, 0] + pts[:, 1]))
    pts = np.roll(pts, -start, axis=0)
    return pts.astype(np.float32)


def is_convex_quad(q: np.ndarray) -> bool:
    crosses = []
    for i in range(4):
        a, b, c = q[i], q[(i + 1) % 4], q[(i + 2) % 4]
        v1 = b - a
        v2 = c - b
        crosses.append(float(v1[0] * v2[1] - v1[1] * v2[0]))
    pos = sum(1 for c in crosses if c > 0)
    neg = sum(1 for c in crosses if c < 0)
    if not (pos == 4 or neg == 4):
        return False
    return min(abs(c) for c in crosses) > 1e-3


def interior_angles(q: np.ndarray) -> list:
    out = []
    for i in range(4):
        p0 = q[(i - 1) % 4]
        p1 = q[i]
        p2 = q[(i + 1) % 4]
        v1 = p0 - p1
        v2 = p2 - p1
        n1 = float(np.linalg.norm(v1))
        n2 = float(np.linalg.norm(v2))
        if n1 < 1e-6 or n2 < 1e-6:
            return [0.0, 0.0, 0.0, 0.0]
        cos = float(np.dot(v1, v2) / (n1 * n2))
        out.append(math.degrees(math.acos(max(-1.0, min(1.0, cos)))))
    return out


def quad_side_lengths(q: np.ndarray) -> dict:
    top = float(np.linalg.norm(q[1] - q[0]))
    right = float(np.linalg.norm(q[2] - q[1]))
    bottom = float(np.linalg.norm(q[3] - q[2]))
    left = float(np.linalg.norm(q[0] - q[3]))
    return {"top": top, "right": right, "bottom": bottom, "left": left}


def quad_aspect(q: np.ndarray) -> float:
    s = quad_side_lengths(q)
    horiz = 0.5 * (s["top"] + s["bottom"])
    vert = 0.5 * (s["left"] + s["right"])
    if min(horiz, vert) < 1e-6:
        return 0.0
    return max(horiz, vert) / min(horiz, vert)


def quad_tilt_deg(q: np.ndarray) -> float:
    """屏幕在图像平面内的旋转角（度）：上/下边平均方向相对水平线的角度。"""
    d_top = q[1] - q[0]
    d_bot = q[2] - q[3]
    a1 = math.degrees(math.atan2(float(d_top[1]), float(d_top[0])))
    a2 = math.degrees(math.atan2(float(d_bot[1]), float(d_bot[0])))
    # 两条边方向都取从左到右，做圆周平均
    ang = 0.5 * (a1 + a2)
    while ang > 90.0:
        ang -= 180.0
    while ang < -90.0:
        ang += 180.0
    return ang


def quad_diag(q: np.ndarray) -> float:
    return float(np.linalg.norm(q[2] - q[0]))


def _line_intersection(l1, l2) -> Optional[np.ndarray]:
    """l = ((x0,y0), (dx,dy))。返回交点或 None（平行）。"""
    (x1, y1), (dx1, dy1) = l1
    (x2, y2), (dx2, dy2) = l2
    cross = dx1 * dy2 - dy1 * dx2
    if abs(cross) < 1e-8:
        return None
    t = ((x2 - x1) * dy2 - (y2 - y1) * dx2) / cross
    return np.array([x1 + t * dx1, y1 + t * dy1], dtype=np.float64)




def _fit_line_huber(pts: np.ndarray):
    """对二维点集做稳健直线拟合（Huber），返回 ((x0,y0), (dx,dy)) 或 None。"""
    if len(pts) < 3:
        return None
    vx, vy, x0, y0 = cv2.fitLine(pts.astype(np.float32).reshape(-1, 1, 2),
                                 cv2.DIST_HUBER, 0, 0.01, 0.01).reshape(4)
    d = np.array([float(vx), float(vy)], dtype=np.float64)
    n = float(np.hypot(d[0], d[1]))
    if n < 1e-9:
        return None
    return (np.array([float(x0), float(y0)], dtype=np.float64), d / n)


def _quad_from_minrect_linefit(contour: np.ndarray, band_frac: float,
                               cut_frac: float) -> Optional[np.ndarray]:
    """minAreaRect 分区 + 逐边稳健直线拟合 + 相邻求交（直边延长线的交点）。

    圆角手机的轮廓在圆角处会被“切角”，approxPolyDP 只能拟合切角线。
    这里先用 minAreaRect 建立旋转坐标系，把轮廓点按到四条边的距离分带
    （每条边两端按 cut_frac 排除圆角弧段），逐边 fitLine，再求相邻直线交点。
    失败（点不够/退化/非凸）返回 None，由调用方忽略。
    """
    pts = contour.reshape(-1, 2).astype(np.float32)
    if len(pts) < 12:
        return None
    (cx, cy), (rw, rh), ang = cv2.minAreaRect(pts)
    if rw < 8.0 or rh < 8.0:
        return None
    a = math.radians(ang)
    c, s = math.cos(a), math.sin(a)
    R = np.array([[c, s], [-s, c]], dtype=np.float32)
    q = (pts - np.array([cx, cy], dtype=np.float32)) @ R.T
    hw, hh = rw / 2.0, rh / 2.0
    band = max(2.0, band_frac * max(rw, rh))
    cut_x = hw * (1.0 - cut_frac)
    cut_y = hh * (1.0 - cut_frac)
    sel = {
        "t": np.where((q[:, 1] + hh <= band) & (np.abs(q[:, 0]) <= cut_x))[0],
        "b": np.where((hh - q[:, 1] <= band) & (np.abs(q[:, 0]) <= cut_x))[0],
        "l": np.where((q[:, 0] + hw <= band) & (np.abs(q[:, 1]) <= cut_y))[0],
        "r": np.where((hw - q[:, 0] <= band) & (np.abs(q[:, 1]) <= cut_y))[0],
    }
    if any(len(v) < 3 for v in sel.values()):
        return None
    lines = {}
    for k, v in sel.items():
        ln = _fit_line_huber(pts[v])
        if ln is None:
            return None
        lines[k] = ln
    corners = [_line_intersection(lines["t"], lines["l"]),
               _line_intersection(lines["t"], lines["r"]),
               _line_intersection(lines["b"], lines["r"]),
               _line_intersection(lines["b"], lines["l"])]
    if any(p is None for p in corners):
        return None
    quad = order_quad(np.array(corners, dtype=np.float32))
    if not is_convex_quad(quad):
        return None
    return quad


def _is_nested_similar(outer: np.ndarray, inner: np.ndarray) -> bool:
    """判断 inner 是否是 outer 内部“同心、同朝向、同比宽高比”的内层矩形（用于机身 vs 显示区）。"""
    o = outer.reshape(-1, 1, 2).astype(np.float32)
    for p in inner:
        if cv2.pointPolygonTest(o, (float(p[0]), float(p[1])), False) < 0:
            return False
    ao = polygon_area(outer)
    ai = polygon_area(inner)
    if ai >= ao * 0.985 or ai < ao * 0.45:
        return False
    co, ci = outer.mean(axis=0), inner.mean(axis=0)
    if float(np.linalg.norm(co - ci)) > 0.04 * quad_diag(outer):
        return False
    aspo, aspi = quad_aspect(outer), quad_aspect(inner)
    if aspo <= 0 or abs(aspo - aspi) / aspo > 0.08:
        return False
    d = quad_tilt_deg(inner) - quad_tilt_deg(outer)
    while d > 90.0:
        d -= 180.0
    while d < -90.0:
        d += 180.0
    if abs(d) > 5.0:
        return False
    return True


# ----------------------------------------------------------------------------
# 评分
# ----------------------------------------------------------------------------

def _score_quad(quad: np.ndarray, gray: np.ndarray, edge_mask: np.ndarray,
                edge_dist: np.ndarray, img_area: float, cfg: DetectConfig):
    """对工作分辨率下的候选四边形打分。

    返回 (valid, score, parts, reason_code)。valid=False 时 reason_code 给出拒绝原因。
    """
    h, w = gray.shape[:2]
    if not is_convex_quad(quad):
        return False, 0.0, {}, "ANGLE_REJECTED"

    area = polygon_area(quad)
    area_ratio = area / img_area
    if area_ratio < cfg.min_area_ratio or area_ratio > cfg.max_area_ratio:
        return False, 0.0, {"area_ratio": area_ratio}, "AREA_REJECTED"

    aspect = quad_aspect(quad)
    if aspect < cfg.aspect_min or aspect > cfg.aspect_max:
        return False, 0.0, {"aspect": aspect}, "ASPECT_REJECTED"

    angles = interior_angles(quad)
    if any(a < cfg.corner_angle_min or a > cfg.corner_angle_max for a in angles):
        return False, 0.0, {"angles": angles}, "ANGLE_REJECTED"

    # --- 边缘支持度：沿四边形四条边采样，看附近是否有 Canny 边缘 ---
    n_per_side = 40
    t = np.linspace(0.05, 0.95, n_per_side, dtype=np.float32)
    sample_pts = []
    for i in range(4):
        p0 = quad[i]
        p1 = quad[(i + 1) % 4]
        sample_pts.append(p0[None, :] + (p1 - p0)[None, :] * t[:, None])
    sample_pts = np.vstack(sample_pts)
    xs = np.clip(np.round(sample_pts[:, 0]).astype(int), 0, w - 1)
    ys = np.clip(np.round(sample_pts[:, 1]).astype(int), 0, h - 1)
    edge_tol = max(3.0, 0.009 * min(h, w))   # 距边缘像素的容差（工作分辨率约 5px）
    edge_support = float((edge_dist[ys, xs] <= edge_tol).mean())
    if edge_support < cfg.min_edge_support:
        return False, 0.0, {"edge_support": edge_support}, "WEAK_EDGE"

    # --- 内外亮度对比 ---
    quad_i = np.round(quad).astype(np.int32).reshape(-1, 1, 2)
    mask_in = np.zeros((h, w), dtype=np.uint8)
    cv2.fillConvexPoly(mask_in, quad_i, 255)
    inner_pixels = gray[mask_in > 0]
    if inner_pixels.size == 0:
        return False, 0.0, {}, "AREA_REJECTED"
    in_mean = float(inner_pixels.mean())

    # 外环：四边形外扩一小圈减掉内部
    pad = max(4, int(round(0.02 * min(w, h))))
    kernel = np.ones((pad * 2 + 1, pad * 2 + 1), np.uint8)
    mask_out = cv2.dilate(mask_in, kernel, iterations=1)
    ring = (mask_out > 0) & (mask_in == 0)
    if ring.sum() > 0:
        out_mean = float(gray[ring].mean())
    else:
        out_mean = in_mean
    contrast = min(1.0, abs(in_mean - out_mean) / cfg.contrast_norm)

    # --- 内部内容密度：屏幕内部应有文字/图标等边缘；手机外壳/桌面通常没有 ---
    # 用四边形向内收缩（按外接框尺寸的比例）构造内部区域，排除边界本身
    bx0, by0 = quad[:, 0].min(), quad[:, 1].min()
    bx1, by1 = quad[:, 0].max(), quad[:, 1].max()
    bw, bh = bx1 - bx0, by1 - by0
    shrink = 0.08 * min(bw, bh)
    center = quad.mean(axis=0)
    inner_q = center + (quad - center) * max(0.2, 1.0 - 2.0 * shrink / max(1.0, max(bw, bh)))
    mask_core = np.zeros((h, w), dtype=np.uint8)
    cv2.fillConvexPoly(mask_core, np.round(inner_q).astype(np.int32).reshape(-1, 1, 2), 255)
    core_px = int((mask_core > 0).sum())
    if core_px > 100:
        edge_inside = int(((edge_mask > 0) & (mask_core > 0)).sum())
        content_density = edge_inside / float(core_px)
    else:
        content_density = 0.0
    if content_density < cfg.min_content_density:
        return False, 0.0, {"content_density": round(content_density, 5)}, "BLANK_REJECTED"
    content = min(1.0, content_density / cfg.content_norm)

    # --- 几何打分 ---
    if cfg.aspect_ideal_lo <= aspect <= cfg.aspect_ideal_hi:
        aspect_score = 1.0
    elif aspect < cfg.aspect_ideal_lo:
        aspect_score = (aspect - cfg.aspect_min) / (cfg.aspect_ideal_lo - cfg.aspect_min)
    else:
        aspect_score = (cfg.aspect_max - aspect) / (cfg.aspect_max - cfg.aspect_ideal_hi)
    aspect_score = float(np.clip(aspect_score, 0.0, 1.0))

    mean_dev = float(np.mean([abs(a - 90.0) for a in angles]))
    angle_score = float(np.clip(1.0 - mean_dev / cfg.angle_ideal_dev, 0.0, 1.0))

    # 面积先验：越大越像屏幕，对数压缩后在 area_full_ratio 处记满分
    a_min = cfg.min_area_ratio
    a_ref = max(cfg.area_full_ratio, a_min * 1.05)
    area_score = math.log(max(area_ratio, a_min) / a_min) / math.log(a_ref / a_min)
    area_score = float(np.clip(area_score, 0.0, 1.0))

    score = (cfg.w_aspect * aspect_score
             + cfg.w_angle * angle_score
             + cfg.w_edge * edge_support
             + cfg.w_contrast * contrast
             + cfg.w_area * area_score
             + cfg.w_content * content)

    # 贴边罚分：候选贴着画幅边界往往是背景/被裁切区域。
    # 按边分别判断并逐边累乘：上边允许被裁切（手机可能部分出画，仅轻罚），
    # 左/右/下贴边重罚（同时贴多条边的多半是桌面、笔记本等背景结构）。
    margin = cfg.border_margin_ratio * min(w, h)
    touch_top = bool(quad[:, 1].min() < margin)
    touch_left = bool(quad[:, 0].min() < margin)
    touch_right = bool(quad[:, 0].max() > w - margin)
    touch_bottom = bool(quad[:, 1].max() > h - margin)
    if touch_top:
        score *= cfg.border_top_factor
    if touch_left:
        score *= cfg.border_side_factor
    if touch_right:
        score *= cfg.border_side_factor
    if touch_bottom:
        score *= cfg.border_side_factor
    if area_ratio > cfg.big_area_ratio:
        score *= cfg.big_area_factor

    # 对边长度失衡罚分。真实手机的轻微俯拍、旋转和倾斜通常不会造成
    # 某组对边相差超过 15%；超过时说明四边形可能被背景结构拉偏。
    side_lens = quad_side_lengths(quad)
    tb_ratio = max(side_lens["top"], side_lens["bottom"]) / max(1e-6, min(side_lens["top"], side_lens["bottom"]))
    lr_ratio = max(side_lens["left"], side_lens["right"]) / max(1e-6, min(side_lens["left"], side_lens["right"]))
    opposite_ratio = max(tb_ratio, lr_ratio)
    balance_factor = 1.0
    if opposite_ratio > cfg.quad_balance_start:
        balance_factor = 1.0 - cfg.quad_balance_slope * (opposite_ratio - cfg.quad_balance_start)
        balance_factor = float(np.clip(balance_factor, cfg.quad_balance_floor, 1.0))
        score *= balance_factor

    parts = {
        "aspect_score": round(aspect_score, 3),
        "angle_score": round(angle_score, 3),
        "edge_support": round(edge_support, 3),
        "contrast": round(contrast, 3),
        "area_score": round(area_score, 3),
        "content": round(content, 3),
        "in_mean": round(in_mean, 1),
        "out_mean": round(out_mean, 1),
        "content_density": round(content_density, 5),
        "mean_angle_dev": round(mean_dev, 2),
        "opposite_ratio": round(opposite_ratio, 3),
        "balance_factor": round(balance_factor, 3),
        "border_touch": int(touch_top) + 2 * int(touch_left) + 4 * int(touch_right) + 8 * int(touch_bottom),
    }
    return True, float(score), parts, "OK"


# ----------------------------------------------------------------------------
# 角点细化（全分辨率）
# ----------------------------------------------------------------------------

def _refine_corners(gray_full: np.ndarray, quad: np.ndarray, cfg: DetectConfig,
                    max_off_ratio: Optional[float] = None,
                    max_off_lo: Optional[float] = None,
                    max_off_hi: Optional[float] = None):
    """沿四条边采样方向梯度，鲁棒拟合直线，再求相邻直线交点。

    返回 (refined_quad, refined_ok)。细化失败时原样返回初始四边形。
    """
    if not cfg.refine:
        return quad, False
    h, w = gray_full.shape[:2]
    blur = cv2.GaussianBlur(gray_full, (5, 5), 0).astype(np.float32)
    gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, ksize=3)

    lines = []
    for i in range(4):
        p0 = quad[i].astype(np.float64)
        p1 = quad[(i + 1) % 4].astype(np.float64)
        d = p1 - p0
        L = float(np.linalg.norm(d))
        if L < 20:
            return quad, False
        u = d / L
        n = np.array([-u[1], u[0]])
        _ratio = cfg.refine_max_off_ratio if max_off_ratio is None else max_off_ratio
        _lo = cfg.refine_max_off_lo if max_off_lo is None else max_off_lo
        _hi = cfg.refine_max_off_hi if max_off_hi is None else max_off_hi
        max_off = float(np.clip(_ratio * L, _lo, _hi))
        offsets = np.arange(-max_off, max_off + 1e-6, 0.5)
        ts = np.linspace(0.07, 0.93, 80)
        pts = []
        for tt in ts:
            base = p0 + d * tt
            xs = base[0] + offsets * n[0]
            ys = base[1] + offsets * n[1]
            xi = np.clip(np.round(xs).astype(int), 0, w - 1)
            yi = np.clip(np.round(ys).astype(int), 0, h - 1)
            dd = np.abs(gx[yi, xi] * n[0] + gy[yi, xi] * n[1])
            k = int(np.argmax(dd))
            if dd[k] < cfg.refine_edge_min:
                continue
            if 0 < k < len(offsets) - 1:
                v0, v1, v2 = float(dd[k - 1]), float(dd[k]), float(dd[k + 1])
                den = v0 - 2.0 * v1 + v2
                delta = 0.5 * (v0 - v2) / den if abs(den) > 1e-6 else 0.0
                delta = float(np.clip(delta, -1.0, 1.0))
                off = offsets[k] + delta * 0.5
            elif k == 0:
                # 峰值在搜索边界之外：向外再探一点，避免把边吸到内测
                off = offsets[k]
            else:
                off = offsets[k]
            pts.append(base + off * n)

        if len(pts) < 12:
            return quad, False
        pts_arr = np.array(pts, dtype=np.float32)
        vx, vy, x0, y0 = cv2.fitLine(pts_arr, cv2.DIST_HUBER, 0, 0.01, 0.01).reshape(4)
        ln = float(math.hypot(vx, vy))
        if ln < 1e-6:
            return quad, False
        lines.append(((float(x0), float(y0)), (float(vx) / ln, float(vy) / ln)))

    refined = []
    for i in range(4):
        p = _line_intersection(lines[(i - 1) % 4], lines[i])
        if p is None:
            return quad, False
        refined.append(p)
    refined = np.array(refined, dtype=np.float32)

    if not is_convex_quad(refined):
        return quad, False
    ang = interior_angles(refined)
    if any(a < cfg.corner_angle_min or a > cfg.corner_angle_max for a in ang):
        return quad, False
    max_shift = cfg.refine_max_shift_ratio * quad_diag(quad)
    if max(float(np.linalg.norm(refined[i] - quad[i])) for i in range(4)) > max_shift:
        return quad, False
    return refined, True


# ----------------------------------------------------------------------------
# 角点细化（第二级）：RANSAC 直线拟合
# ----------------------------------------------------------------------------

def _refine_corners_ransac(gray_full: np.ndarray, quad: np.ndarray, cfg: DetectConfig):
    """沿四条边法向收集梯度局部峰，RANSAC 拟合直线后求相邻直线交点。

    与旧的 _refine_corners（每条边取单个最大梯度）相比，这里对“每条边的候选直线”
    做全局一致性投票：同一条直线要被尽可能多的采样列同时支持，因此对圆角切角、
    局部反光/文字干扰更稳；求交后得到的是“直边延长线交点”，与人工 GT 口径一致。

    返回 (refined_quad, ok)。失败（峰太少、直线支持不足、几何非法）时返回 (None, False)。
    """
    h, w = gray_full.shape[:2]
    b = cv2.GaussianBlur(gray_full.astype(np.float32), (5, 5), 0)
    gx = cv2.Sobel(b, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(b, cv2.CV_32F, 0, 1, ksize=3)
    rng = np.random.default_rng(cfg.refine_ransac_seed)
    n_t = 80
    per_edge = []          # [(a, c)] 偏移模型 offset(t) = a*t + c
    for i in range(4):
        p0 = quad[i].astype(np.float64)
        p1 = quad[(i + 1) % 4].astype(np.float64)
        d = p1 - p0
        L = float(np.linalg.norm(d))
        if L < 60.0:
            return None, False
        u = d / L
        n = np.array([u[1], -u[0]])       # 外法向（TL,TR,BR,BL 顺时针排列时指向外侧）
        R = float(np.clip(cfg.refine_ransac_r_ratio * L, cfg.refine_ransac_r_lo,
                          cfg.refine_ransac_r_hi))
        ts = np.linspace(0.10, 0.90, n_t)
        offs = np.arange(-R, R + 1e-6, 0.5)
        ct = []
        co = []
        for tt in ts:
            base = p0 + d * tt
            xi = np.clip(np.round(base[0] + offs * n[0]).astype(int), 0, w - 1)
            yi = np.clip(np.round(base[1] + offs * n[1]).astype(int), 0, h - 1)
            ag = np.abs(gx[yi, xi] * n[0] + gy[yi, xi] * n[1])
            mx = float(ag.max())
            if mx < cfg.refine_ransac_min_grad:
                continue
            thr = max(cfg.refine_ransac_min_grad, 0.35 * mx)
            for k in range(1, len(ag) - 1):
                v = float(ag[k])
                if v >= thr and v >= ag[k - 1] and v >= ag[k + 1]:
                    ct.append(tt)
                    co.append(float(offs[k]))
        if len(ct) < 12:
            return None, False
        ct_arr = np.asarray(ct, dtype=np.float64)
        co_arr = np.asarray(co, dtype=np.float64)
        N = len(ct_arr)
        best = None      # (n_inliers, mask)
        for _ in range(cfg.refine_ransac_iters):
            i1, i2 = rng.integers(0, N, 2)
            dt = ct_arr[i2] - ct_arr[i1]
            if abs(dt) < 0.25:
                continue
            a = (co_arr[i2] - co_arr[i1]) / dt
            c = co_arr[i1] - a * ct_arr[i1]
            inl = np.abs(co_arr - (a * ct_arr + c)) <= cfg.refine_ransac_tol
            ni = int(inl.sum())
            if ni < 8:
                continue
            if float(ct_arr[inl].max() - ct_arr[inl].min()) < cfg.refine_ransac_span:
                continue
            if best is None or ni > best[0]:
                best = (ni, inl)
        if best is None:
            return None, False
        inl = best[1]
        A = np.vstack([ct_arr[inl], np.ones(int(inl.sum()))]).T
        sol, *_ = np.linalg.lstsq(A, co_arr[inl], rcond=None)
        a, c = float(sol[0]), float(sol[1])
        for _ in range(2):      # 用内点做最小二乘再精化两轮
            inl = np.abs(co_arr - (a * ct_arr + c)) <= cfg.refine_ransac_tol
            if int(inl.sum()) < 8:
                return None, False
            A = np.vstack([ct_arr[inl], np.ones(int(inl.sum()))]).T
            sol, *_ = np.linalg.lstsq(A, co_arr[inl], rcond=None)
            a, c = float(sol[0]), float(sol[1])
        per_edge.append((a, c))

    # 把偏移直线转回全局坐标：offset(t) = a*t + c，t=0 在 p0、t=1 在 p1
    lines = []
    for i, (a, c) in enumerate(per_edge):
        p0 = quad[i].astype(np.float64)
        p1 = quad[(i + 1) % 4].astype(np.float64)
        d = p1 - p0
        L = float(np.linalg.norm(d))
        u = d / L
        n = np.array([u[1], -u[0]])
        pa = p0 + c * n                       # t = 0 处
        pb = p0 + d + (a + c) * n             # t = 1 处
        dd = pb - pa
        ln = float(np.linalg.norm(dd))
        if ln < 1e-6:
            return None, False
        lines.append(((float(pa[0]), float(pa[1])), (float(dd[0] / ln), float(dd[1] / ln))))

    refined = []
    for i in range(4):
        pnt = _line_intersection(lines[(i - 1) % 4], lines[i])
        if pnt is None:
            return None, False
        refined.append(pnt)
    refined = np.array(refined, dtype=np.float32)
    if not is_convex_quad(refined):
        return None, False
    ang = interior_angles(refined)
    if any(a_ < 45.0 or a_ > 135.0 for a_ in ang):
        return None, False
    if max(float(np.linalg.norm(refined[i] - quad[i])) for i in range(4)) > \
            cfg.refine_ransac_max_shift_ratio * quad_diag(quad):
        return None, False
    return refined, True


# ----------------------------------------------------------------------------
# 显示区细化（外壳 -> 显示区）
# ----------------------------------------------------------------------------

def _scan_peaks_from_outside(prof, n, start_frac, end_frac, reverse, abs_min):
    """沿一条边从外侧向内侧扫描梯度轮廓，返回从外到内的局部强峰列表。

    prof: 一维平均梯度轮廓（长度约 n）；start_frac/end_frac: 搜索区间（相对 0..n-1）。
    reverse=True 表示从高索引往低索引方向扫描（右/下边）。
    返回 [(位置 float, 峰值 float, 区间最大值 float), ...]，按从外到内排序。
    """
    if reverse:
        lo = int(round((1.0 - end_frac) * (n - 1)))
        hi = int(round((1.0 - start_frac) * (n - 1)))
        lo, hi = max(0, lo), min(n - 1, hi)
        seg = prof[lo:hi + 1][::-1].astype(np.float32)
        base, step = hi, -1
    else:
        lo = int(round(start_frac * (n - 1)))
        hi = int(round(end_frac * (n - 1)))
        lo, hi = max(0, lo), min(n - 1, hi)
        seg = prof[lo:hi + 1].astype(np.float32)
        base, step = lo, 1
    if seg.size < 5:
        return []
    pmax = float(seg.max())
    out = []
    for i in range(1, seg.size - 1):
        v = float(seg[i])
        if v >= abs_min and v >= seg[i - 1] and v >= seg[i + 1]:
            v0, v2 = float(seg[i - 1]), float(seg[i + 1])
            den = v0 - 2.0 * v + v2
            d = 0.5 * (v0 - v2) / den if abs(den) > 1e-6 else 0.0
            d = float(np.clip(d, -1.0, 1.0))
            out.append((float(base + step * (i + d)), v, pmax))
    return out


def _refine_display_quad(gray, outer, cfg):
    """在最佳候选（可能是手机外壳）内部寻找“实际显示区域”的边界。

    把 outer 四边形透视展开成轴对齐矩形，从四条边向内扫描梯度轮廓，
    取最外侧的强直线（边框 -> 屏幕 的过渡线），再做“环带是否像边框”的检查，
    通过后映射回原坐标。找不到可信内层边界时返回 (None, info)。
    """
    info = {"applied": False}
    q = outer.astype(np.float32)
    s = quad_side_lengths(q)
    horiz = 0.5 * (s["top"] + s["bottom"])
    vert = 0.5 * (s["left"] + s["right"])
    if min(horiz, vert) < 40:
        return None, info
    long_side = 560
    if horiz >= vert:
        W = long_side
        H = max(64, int(round(long_side * vert / horiz)))
    else:
        H = long_side
        W = max(64, int(round(long_side * horiz / vert)))
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype=np.float32)
    Hm = cv2.getPerspectiveTransform(q, dst)
    R = cv2.warpPerspective(gray, Hm, (W, H), flags=cv2.INTER_LINEAR).astype(np.float32)
    R = cv2.GaussianBlur(R, (3, 3), 0)
    gx = np.abs(cv2.Sobel(R, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(R, cv2.CV_32F, 0, 1, ksize=3))

    bx0, bx1 = int(W * 0.10), int(W * 0.90)
    by0, by1 = int(H * 0.10), int(H * 0.90)
    prof_lr = gx[by0:by1, :].mean(axis=0)   # 垂直边：按列平均
    prof_tb = gy[:, bx0:bx1].mean(axis=1)   # 水平边：按行平均

    start_frac = 0.006
    end_frac = cfg.display_max_inset
    peaks = {
        "L": _scan_peaks_from_outside(prof_lr, W, start_frac, end_frac, False,
                                      cfg.display_line_min),
        "R": _scan_peaks_from_outside(prof_lr, W, start_frac, end_frac, True,
                                      cfg.display_line_min),
        "T": _scan_peaks_from_outside(prof_tb, H, start_frac, end_frac, False,
                                      cfg.display_line_min),
        "B": _scan_peaks_from_outside(prof_tb, H, start_frac, end_frac, True,
                                      cfg.display_line_min),
    }

    def support_x(xi, peak):
        xi = int(np.clip(round(xi), 2, W - 3))
        col = gx[by0:by1, xi - 2:xi + 3].max(axis=1)
        return float((col > 0.30 * peak).mean())

    def support_y(yi, peak):
        yi = int(np.clip(round(yi), 2, H - 3))
        row = gy[yi - 2:yi + 3, bx0:bx1].max(axis=0)
        return float((row > 0.30 * peak).mean())

    chosen = {}
    sup = {}
    for key, cand in peaks.items():
        best = None
        for (pos, val, _pmax) in cand:          # 从外到内，取第一个“贯穿整条边”的强线
            s = support_x(pos, val) if key in ("L", "R") else support_y(pos, val)
            if s >= cfg.display_line_support:
                best = (pos, val, s)
                break
        if best is None:
            info["reason"] = "no_inner_line"
            info["peaks"] = {k: len(v) for k, v in peaks.items()}
            return None, info
        chosen[key] = best
        sup[key] = round(best[2], 3)
    info["support"] = sup

    xL = chosen["L"][0]
    xR = chosen["R"][0]
    yT = chosen["T"][0]
    yB = chosen["B"][0]

    fl, fr = xL / (W - 1), 1.0 - xR / (W - 1)
    ft, fb = yT / (H - 1), 1.0 - yB / (H - 1)
    ratio_w = (xR - xL) / (W - 1)
    ratio_h = (yB - yT) / (H - 1)
    info["inset"] = [round(float(v), 4) for v in (fl, fr, ft, fb)]
    info["ratio_wh"] = [round(float(ratio_w), 4), round(float(ratio_h), 4)]
    if (min(fl, fr, ft, fb) < 0.004 or max(fl, fr, ft, fb) > cfg.display_max_inset
            or ratio_w < cfg.display_min_ratio or ratio_h < cfg.display_min_ratio):
        info["reason"] = "inset_out_of_range"
        return None, info

    ix0, ix1 = int(round(xL)), int(round(xR))
    iy0, iy1 = int(round(yT)), int(round(yB))
    if ix1 - ix0 < 16 or iy1 - iy0 < 16:
        info["reason"] = "too_small"
        return None, info

    inner_mean = float(R[iy0 + 2:iy1 - 1, ix0 + 2:ix1 - 1].mean())
    ring_mask = np.ones((H, W), dtype=bool)
    ring_mask[iy0 + 5:iy1 - 4, ix0 + 5:ix1 - 4] = False
    ring_mask[:3, :] = False
    ring_mask[-3:, :] = False
    ring_mask[:, :3] = False
    ring_mask[:, -3:] = False
    ring_mean = float(R[ring_mask].mean()) if ring_mask.any() else inner_mean
    e = cv2.Canny(R.astype(np.uint8), 40, 120) > 0
    ring_edge = float((e & ring_mask).sum()) / max(1, int(ring_mask.sum()))
    info["ring_mean"] = round(ring_mean, 1)
    info["inner_mean"] = round(inner_mean, 1)
    info["ring_edge"] = round(ring_edge, 4)
    if ring_mean > inner_mean + cfg.display_ring_bright_tol or ring_edge > cfg.display_ring_edge_max:
        info["reason"] = "ring_not_bezel"
        return None, info

    pts = np.array([[xL, yT], [xR, yT], [xR, yB], [xL, yB]], dtype=np.float32).reshape(-1, 1, 2)
    back = cv2.perspectiveTransform(pts, np.linalg.inv(Hm)).reshape(4, 2)
    back = order_quad(back)
    if not is_convex_quad(back):
        info["reason"] = "not_convex"
        return None, info
    inner_area = polygon_area(back)
    outer_area = polygon_area(q)
    if inner_area / outer_area < cfg.display_min_ratio ** 2:
        info["reason"] = "area_too_small"
        return None, info
    asp = quad_aspect(back)
    if not (cfg.aspect_min <= asp <= cfg.aspect_max):
        info["reason"] = "aspect"
        return None, info
    info["applied"] = True
    info["inner_aspect"] = round(asp, 3)
    return back, info


# ----------------------------------------------------------------------------
# 透视矫正
# ----------------------------------------------------------------------------

def compute_rectification(image_bgr: np.ndarray, quad: np.ndarray, aspect: float,
                          short_side: int):
    """返回 (homography, (W,H), rectified_image)。"""
    s = quad_side_lengths(quad)
    horiz = 0.5 * (s["top"] + s["bottom"])
    vert = 0.5 * (s["left"] + s["right"])
    long_px = int(round(short_side * aspect))
    if vert >= horiz:      # 竖屏：短边当宽度
        W, H = short_side, long_px
    else:                  # 横屏：短边当高度
        W, H = long_px, short_side
    W = max(16, W)
    H = max(16, H)
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype=np.float32)
    Hm = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
    rect = cv2.warpPerspective(image_bgr, Hm, (W, H), flags=cv2.INTER_LINEAR)
    return Hm, (W, H), rect


# ----------------------------------------------------------------------------
# 主入口
# ----------------------------------------------------------------------------

def _fail(code: str, elapsed_ms: float, diagnostics: Optional[dict] = None,
          candidates: Optional[list] = None, cfg: Optional[DetectConfig] = None) -> ScreenDetection:
    return ScreenDetection(
        ok=False,
        reason_code=code,
        reason_text=FAIL_TEXT.get(code, code),
        quality=0.0,
        quality_level="无",
        elapsed_ms=elapsed_ms,
        diagnostics=diagnostics or {},
        candidates=candidates or [],
        config=cfg.to_dict() if cfg is not None else None,
    )


def detect_screen(image_bgr: np.ndarray, cfg: Optional[DetectConfig] = None,
                  want_rectified: bool = True, keep_candidates: bool = True,
                  want_debug: bool = False) -> ScreenDetection:
    """检测普通手机屏幕。返回 ScreenDetection（ok=False 时给出失败原因）。"""
    cfg = cfg or DetectConfig()
    t0 = time.perf_counter()
    if image_bgr is None or not hasattr(image_bgr, "size") or image_bgr.size == 0:
        return _fail("INVALID_IMAGE", (time.perf_counter() - t0) * 1000.0, cfg=cfg)
    if image_bgr.ndim == 2:
        image_bgr = cv2.cvtColor(image_bgr, cv2.COLOR_GRAY2BGR)
    if image_bgr.ndim != 3 or image_bgr.shape[2] < 3:
        return _fail("INVALID_IMAGE", (time.perf_counter() - t0) * 1000.0, cfg=cfg)
    image_bgr = image_bgr[:, :, :3]

    h, w = image_bgr.shape[:2]
    if min(h, w) < 64:
        return _fail("INVALID_IMAGE", (time.perf_counter() - t0) * 1000.0, cfg=cfg)

    scale = (cfg.work_width / float(w)) if w > cfg.work_width else 1.0
    if scale < 1.0:
        work = cv2.resize(image_bgr, (int(round(w * scale)), int(round(h * scale))),
                          interpolation=cv2.INTER_AREA)
    else:
        work = image_bgr
    gh, gw = work.shape[:2]
    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    img_area = float(gw * gh)

    # 边缘图（用于评分与调试可视化）
    med = float(np.median(blur))
    lo = int(max(0, 0.55 * med))
    hi = int(min(255, max(lo + 25, 1.4 * med)))
    edge = cv2.Canny(blur, lo, hi)
    edge_dist = cv2.distanceTransform(255 - edge, cv2.DIST_L2, 3)
    debug_edges = cv2.cvtColor(edge, cv2.COLOR_GRAY2BGR) if want_debug else None

    # ---- 生成候选掩膜 ----
    k3 = np.ones((3, 3), np.uint8)
    k5 = np.ones((5, 5), np.uint8)
    k7 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    masks = []

    t_otsu, m_otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    masks.append(("bright_otsu", cv2.morphologyEx(m_otsu, cv2.MORPH_CLOSE, k7, iterations=2)))
    # 深色界面：屏幕比桌面暗，需要反向（暗区）掩膜，否则完全找不到候选
    masks.append(("dark_otsu", cv2.morphologyEx(255 - m_otsu, cv2.MORPH_CLOSE, k7, iterations=2)))

    for pct in (75, 90):
        t_p = float(np.percentile(blur, pct))
        _, m_p = cv2.threshold(blur, t_p, 255, cv2.THRESH_BINARY)
        masks.append((f"bright_p{pct}", cv2.morphologyEx(m_p, cv2.MORPH_CLOSE, k7, iterations=2)))

    for pct in (25, 10):
        t_p = float(np.percentile(blur, pct))
        _, m_p = cv2.threshold(blur, t_p, 255, cv2.THRESH_BINARY_INV)
        masks.append((f"dark_p{pct}", cv2.morphologyEx(m_p, cv2.MORPH_CLOSE, k7, iterations=2)))

    ad = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                               cv2.THRESH_BINARY, 61, -6)
    masks.append(("adaptive", cv2.morphologyEx(ad, cv2.MORPH_CLOSE, k7, iterations=2)))

    ec = cv2.morphologyEx(edge, cv2.MORPH_CLOSE, k5, iterations=2)
    ec = cv2.dilate(ec, k3, iterations=1)
    masks.append(("edge_canny", ec))

    # ---- 轮廓 -> 四边形候选 ----
    stats = {"contours": 0, "quads_raw": 0, "reject": {}}

    def bump(code: str):
        stats["reject"][code] = stats["reject"].get(code, 0) + 1

    candidates: list = []
    for name, mask in masks:
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            c_area = cv2.contourArea(cnt)
            if c_area < img_area * cfg.min_area_ratio * 0.5 or c_area > img_area * 0.96:
                continue
            stats["contours"] += 1
            hull = cv2.convexHull(cnt)
            peri = cv2.arcLength(hull, True)
            if peri < 40:
                continue
            quad_list = []
            for eps in cfg.eps_list:
                appr = cv2.approxPolyDP(hull, eps * peri, True)
                if len(appr) == 4:
                    quad_list.append((name, order_quad(appr.reshape(4, 2).astype(np.float32))))
                    break
            if cfg.use_linefit_candidates:
                qlf = _quad_from_minrect_linefit(cnt, cfg.linefit_band_frac,
                                                 cfg.linefit_corner_cut_frac)
                if qlf is not None:
                    quad_list.append((name + "_linefit", qlf))
            if not quad_list:
                continue
            for strat, quad_work in quad_list:
                stats["quads_raw"] += 1
                valid, score, parts, rcode = _score_quad(quad_work, gray, edge, edge_dist, img_area, cfg)
                if not valid:
                    bump(rcode)
                    continue
                candidates.append(QuadCandidate(quad=quad_work, score=score, parts=parts,
                                                strategy=strat,
                                                area_ratio=float(polygon_area(quad_work) / img_area),
                                                aspect=quad_aspect(quad_work),
                                                angles=interior_angles(quad_work)))

    # 去重：几乎重合的四边形保留分数更高者
    candidates.sort(key=lambda c: c.score, reverse=True)
    dedup: list = []
    for c in candidates:
        dup = False
        for d in dedup:
            if float(np.max(np.abs(c.quad - d.quad))) < 6.0:
                dup = True
                break
        if not dup:
            dedup.append(c)
    candidates = dedup
    # 内层优先：如果存在与最佳候选同心、同朝向、同比宽高比的内层有效候选
    # （典型情况：手机外壳轮廓包着实际显示区域），优先选内层“显示区域”。
    promoted = 0
    if candidates:
        best0 = candidates[0]
        changed = True
        while changed:
            changed = False
            for c in candidates:
                if c is best0:
                    continue
                if c.score < max(cfg.min_score, best0.score - 0.10):
                    continue
                if _is_nested_similar(best0.quad, c.quad):
                    best0 = c
                    promoted += 1
                    changed = True
                    break
        if promoted:
            candidates = [best0] + [c for c in candidates if c is not best0]
    stats["nested_promoted"] = promoted
    stats["candidates_valid"] = len(candidates)

    diag = {
        "work_size": [gw, gh],
        "scale": round(scale, 4),
        "otsu_threshold": float(t_otsu),
        "canny": [lo, hi],
        "stats": stats,
    }

    if not candidates:
        # 给出最有可能的失败原因
        rej = stats["reject"]
        if rej:
            code = max(rej.items(), key=lambda kv: kv[1])[0]
            if code not in FAIL_TEXT:
                code = "NO_CANDIDATE"
        else:
            code = "NO_CANDIDATE"
        d = _fail(code, (time.perf_counter() - t0) * 1000.0, diagnostics=diag,
                  candidates=[], cfg=cfg)
        d.debug_edges = debug_edges
        return d

    best = candidates[0]
    cand_out = []
    if keep_candidates:
        for c in candidates[:8]:
            cand_out.append({
                "quad": [[float(x) / scale, float(y) / scale] for x, y in c.quad],
                "score": round(c.score, 3),
                "strategy": c.strategy,
                "aspect": round(c.aspect, 3),
                "area_ratio": round(c.area_ratio, 4),
                "parts": c.parts,
            })
    diag["best_strategy"] = best.strategy
    diag["best_parts"] = best.parts
    diag["best_score_raw"] = round(best.score, 4)

    if best.score < cfg.min_score:
        d = _fail("LOW_SCORE", (time.perf_counter() - t0) * 1000.0, diagnostics=diag,
                  candidates=cand_out, cfg=cfg)
        d.debug_edges = debug_edges
        return d

    # linefit 候选 = 直边延长线交点，已落在实际显示区边界上（且已过“内层优先”提升），
    # 默认不再做显示区内缩 / 角点细化 / RANSAC，避免二次内缩或被机身外缘吸走。
    best_is_linefit = str(best.strategy).endswith("_linefit")
    skip_refine = best_is_linefit and not cfg.refine_linefit

    # ---- 显示区细化：若最佳候选是“机身/外壳”，向内寻找实际显示区域边界 ----
    work_quad = best.quad
    disp_applied = False
    if skip_refine and cfg.refine_display:
        diag["display_refine"] = {"applied": False, "reason": "linefit_candidate"}
    elif cfg.refine_display:
        dq, disp_info = _refine_display_quad(gray, best.quad, cfg)
        diag["display_refine"] = disp_info
        if dq is not None:
            work_quad = dq
            disp_applied = True
    else:
        diag["display_refine"] = {"applied": False, "reason": "disabled"}

    # ---- 映射回全分辨率并细化角点 ----
    quad_full = (work_quad / scale).astype(np.float32)
    gray_full = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    diag["refine_skipped"] = ("linefit_candidate" if skip_refine else None)
    if skip_refine:
        # linefit 候选已由“逐边直线拟合 + 相邻求交”得到，角点即直边延长线交点，
        # 再做角点细化只会被更强的机身外缘/圆角弧吸走，故直接保留。
        refined, refined_ok = quad_full, False
    elif cfg.refine_display and disp_applied:
        # 显示区内边界已定位，只做小范围微调，避免被更强的机身外缘/内容边吸走
        refined, refined_ok = _refine_corners(
            gray_full, quad_full, cfg,
            max_off_ratio=cfg.refine_max_off_ratio_display,
            max_off_lo=3.0, max_off_hi=cfg.refine_max_off_hi_display)
    else:
        refined, refined_ok = _refine_corners(gray_full, quad_full, cfg)
    if refined_ok:
        quad_full = order_quad(refined)

    # 第二级细化：RANSAC 直线拟合（直边延长线交点），消除圆角切角/局部内容干扰
    if skip_refine:
        diag["refine_ransac"] = {"applied": False, "reason": "linefit_candidate"}
    elif cfg.refine_ransac and not (cfg.refine_display and disp_applied):
        rq, rq_ok = _refine_corners_ransac(gray_full, quad_full, cfg)
        if rq_ok:
            quad_full = order_quad(rq)
        diag["refine_ransac"] = {"applied": bool(rq_ok)}
    else:
        diag["refine_ransac"] = {"applied": False, "reason": "disabled"}

    aspect = quad_aspect(quad_full)
    angles_final = interior_angles(quad_full)
    area_ratio = polygon_area(quad_full) / float(w * h)
    tilt = quad_tilt_deg(quad_full)

    # 细化后若几何变形超出合理范围（极少见），保持初始四边形
    if not (cfg.aspect_min - 0.05 <= aspect <= cfg.aspect_max + 0.05):
        quad_full = (work_quad / scale).astype(np.float32)
        aspect = quad_aspect(quad_full)
        angles_final = interior_angles(quad_full)
        area_ratio = polygon_area(quad_full) / float(w * h)
        tilt = quad_tilt_deg(quad_full)
        refined_ok = False
        diag["refine_reverted"] = True

    Hm, rect_size, rect = compute_rectification(image_bgr, quad_full, aspect,
                                                cfg.rectified_short_side)
    # 归一化屏幕中心 (0.5, 0.5) 按单应性矩阵反映射到摄像头像素坐标。
    # 透视四边形的“对角线交点”比四顶点算术平均更符合屏幕坐标中心。
    rect_center = np.array([[[(rect_size[0] - 1) / 2.0, (rect_size[1] - 1) / 2.0]]],
                           dtype=np.float32)
    center = cv2.perspectiveTransform(rect_center, np.linalg.inv(Hm).astype(np.float32))[0, 0]
    diag["center_method"] = "homography_center"

    quality = float(np.clip(best.score * 100.0, 0.0, 100.0))
    if quality >= 75.0:
        level = "高"
    elif quality >= 60.0:
        level = "中"
    else:
        level = "低"

    diag["refined"] = bool(refined_ok)
    diag["final_angles"] = [round(a, 2) for a in angles_final]
    diag["final_aspect"] = round(aspect, 4)
    diag["final_area_ratio"] = round(area_ratio, 4)
    diag["final_tilt_deg"] = round(tilt, 3)

    elapsed = (time.perf_counter() - t0) * 1000.0
    return ScreenDetection(
        ok=True,
        reason_code="OK",
        reason_text="检测成功",
        quality=quality,
        quality_level=level,
        elapsed_ms=elapsed,
        corners=quad_full.astype(np.float32),
        center=(float(center[0]), float(center[1])),
        tilt_deg=tilt,
        aspect=aspect,
        area_ratio=area_ratio,
        rectified_size=rect_size,
        homography=Hm,
        rectified=rect if want_rectified else None,
        candidates=cand_out,
        diagnostics=diag,
        config=cfg.to_dict(),
        debug_edges=debug_edges,
    )
