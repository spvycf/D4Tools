"""用仓库内 RapidOCR small 模型读取装备提示框文本。"""
from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np

# 提示框裁切时向内收缩的边框像素，避免把描边当文字。
TOOLTIP_CROP_INSET = 4
# 识别前按高度放大，提升小字可读性。
OCR_UPSCALE_MIN_HEIGHT = 280
OCR_UPSCALE_FACTOR = 2.0
OCR_THREAD_COUNT = 2
DET_MODEL_NAME = "PP-OCRv6_det_small.onnx"
REC_MODEL_NAME = "PP-OCRv6_rec_small.onnx"
CLS_MODEL_NAME = "ch_ppocr_mobile_v2.0_cls_mobile.onnx"


class TooltipOcr:
    """本地 small 档 OCR 引擎，模型缺失时保持不可用。"""

    def __init__(self, model_dir):
        self._engine = None
        self._model_dir = Path(model_dir)
        self._load()

    @property
    def ready(self):
        return self._engine is not None

    def _model_path(self, name):
        return self._model_dir / name

    def _load(self):
        det_path = self._model_path(DET_MODEL_NAME)
        rec_path = self._model_path(REC_MODEL_NAME)
        cls_path = self._model_path(CLS_MODEL_NAME)
        missing = [path.name for path in (det_path, rec_path, cls_path) if not path.is_file()]
        if missing:
            logging.warning("[D4Tools][GearCompare] OCR模型缺失 files=%s", ",".join(missing))
            return
        try:
            from rapidocr import RapidOCR
        except ImportError:
            logging.warning("[D4Tools][GearCompare] RapidOCR未安装，悬停识别不可用")
            return
        try:
            self._engine = RapidOCR(
                params={
                    "Global.log_level": "error",
                    "Det.model_path": str(det_path),
                    "Cls.model_path": str(cls_path),
                    "Rec.model_path": str(rec_path),
                    "EngineConfig.onnxruntime.intra_op_num_threads": OCR_THREAD_COUNT,
                    "EngineConfig.onnxruntime.inter_op_num_threads": OCR_THREAD_COUNT,
                }
            )
        except Exception:
            logging.exception("[D4Tools][GearCompare] OCR引擎加载失败")
            self._engine = None

    def read_lines(self, pixels, box):
        """识别一块提示框，按从上到下返回文本行。"""
        if not self.ready or pixels is None or box is None:
            return ()
        crop = _crop_tooltip(pixels, box)
        if crop is None:
            return ()
        try:
            result = self._engine(crop)
        except Exception:
            logging.exception("[D4Tools][GearCompare] 提示框识别失败")
            return ()
        return _result_lines(result)


def _crop_tooltip(pixels, box):
    """裁切提示框并在高度不足时放大。"""
    gx, gy, bw, bh = (int(v) for v in box)
    height, width = pixels.shape[:2]
    x0 = max(0, gx + TOOLTIP_CROP_INSET)
    y0 = max(0, gy + TOOLTIP_CROP_INSET)
    x1 = min(width, gx + bw - TOOLTIP_CROP_INSET)
    y1 = min(height, gy + bh - TOOLTIP_CROP_INSET)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = pixels[y0:y1, x0:x1]
    if crop.ndim == 3 and crop.shape[2] == 4:
        crop = cv2.cvtColor(crop, cv2.COLOR_BGRA2BGR)
    if crop.shape[0] < OCR_UPSCALE_MIN_HEIGHT:
        crop = cv2.resize(
            crop,
            None,
            fx=OCR_UPSCALE_FACTOR,
            fy=OCR_UPSCALE_FACTOR,
            interpolation=cv2.INTER_CUBIC,
        )
    return crop


def _result_lines(result):
    """把 RapidOCR 结果整理成从上到下的文本行。"""
    if result is None:
        return ()
    txts = getattr(result, "txts", None)
    boxes = getattr(result, "boxes", None)
    if not txts:
        return ()
    rows = []
    for index, text in enumerate(txts):
        line = str(text or "").strip()
        if not line:
            continue
        top = 0.0
        if boxes is not None and index < len(boxes):
            top = float(np.min(np.asarray(boxes[index])[:, 1]))
        rows.append((top, line))
    rows.sort(key=lambda item: item[0])
    return tuple(line for _top, line in rows)
