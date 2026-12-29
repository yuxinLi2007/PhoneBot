"""PhoneBot S03：电脑端 OCR 文字识别、目标搜索与坐标定位（全部本地推理）。"""

from .mapping import ReadableScreenMapping, TargetPoint, MechanicalTransform  # noqa: F401
from .pipeline import PipelineConfig, ScreenOcrResult, ScreenTextLine, process_image, process_path  # noqa: F401
from .target_search import MatchConfig, TargetCandidate, TargetResult, search_target  # noqa: F401
from .ocr_engine import OcrConfig, OcrLine, OcrResult, recognize, warmup, warmup_inference  # noqa: F401
