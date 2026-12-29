"""悬停对比时定位左右提示框、识别文本并给出更换建议。"""
from __future__ import annotations

import hashlib
import logging

import cv2

from gear_compare import compare_gear, format_output_delta, parse_gear_piece
from tooltip_box import find_compare_tooltip_boxes
from tooltip_ocr import TooltipOcr

# 提示框指纹缩放后的边长，用来判断画面是否变化。
FINGERPRINT_SIZE = 32
# 建议文字大小，随分辨率由调用方再缩放。
ADVICE_BASE_SIZE = 16
# 建议横幅相对画面高度的纵向位置。
ADVICE_TOP_FRAC = 0.08


class GearCompareScanner:
    """缓存最近一次对比结果，画面不变时不重复 OCR。"""

    def __init__(self, model_dir):
        self._ocr = TooltipOcr(model_dir)
        self._fingerprint = None
        self._marker = None
        self._last_reason = None

    def reset(self):
        self._fingerprint = None
        self._marker = None
        self._last_reason = None

    def update(self, pixels, cursor_xy, english=False):
        """返回浮窗标记；无法对比时返回 None。"""
        if not self._ocr.ready or pixels is None or cursor_xy is None:
            return None
        cursor_x, cursor_y = cursor_xy
        boxes = find_compare_tooltip_boxes(pixels, cursor_x, cursor_y)
        if boxes is None:
            if self._marker is not None:
                logging.info("[D4Tools][GearCompare] 对比提示框消失，清除建议")
            self.reset()
            return None
        fingerprint = _pair_fingerprint(pixels, boxes)
        if fingerprint == self._fingerprint:
            return self._marker
        equipped_box, bag_box = boxes
        equipped_lines = self._ocr.read_lines(pixels, equipped_box)
        bag_lines = self._ocr.read_lines(pixels, bag_box)
        marker = _build_marker(pixels, bag_box, equipped_lines, bag_lines, english)
        self._fingerprint = fingerprint
        self._marker = marker
        self._log_advice(marker)
        return marker

    def _log_advice(self, marker):
        reason = None if marker is None else marker[3][1]
        if reason == self._last_reason:
            return
        logging.info(
            "[D4Tools][GearCompare] 更换建议更新 previous=%s current=%s",
            self._last_reason,
            reason,
        )
        self._last_reason = reason


def _pair_fingerprint(pixels, boxes):
    """用左右提示框缩略图生成内容指纹。"""
    digest = hashlib.sha1()
    for box in boxes:
        gx, gy, bw, bh = (int(v) for v in box)
        crop = pixels[gy:gy + bh, gx:gx + bw, :3]
        if crop.size == 0:
            digest.update(b"empty")
            continue
        small = cv2.resize(crop, (FINGERPRINT_SIZE, FINGERPRINT_SIZE), interpolation=cv2.INTER_AREA)
        digest.update(small.tobytes())
    return digest.hexdigest()


def _build_marker(pixels, bag_box, equipped_lines, bag_lines, english):
    """解析两段文本并生成建议标记。"""
    if not equipped_lines or not bag_lines:
        logging.info("[D4Tools][GearCompare] 识别文本为空，跳过建议")
        return None
    equipped = parse_gear_piece(equipped_lines[0], equipped_lines)
    bag = parse_gear_piece(bag_lines[0], bag_lines)
    if equipped.hit_max <= 0.0 and bag.hit_max <= 0.0:
        logging.info("[D4Tools][GearCompare] 未读到命中伤害，跳过建议")
        return None
    advice = compare_gear(equipped, bag)
    height, width = pixels.shape[:2]
    text = _advice_text(advice, english)
    x = round(width * 0.5)
    y = round(height * ADVICE_TOP_FRAC)
    return (x, y, ADVICE_BASE_SIZE, ("gear_compare", text, advice.recommend_replace))


def _advice_text(advice, english):
    """按界面语言生成建议文案，并带上输出升降百分比。"""
    delta_text = format_output_delta(advice.output_delta_ratio, english=english)
    if english:
        action = "Replace" if advice.recommend_replace else "Keep"
        return f"{action}: {delta_text}"
    action = "建议更换" if advice.recommend_replace else "不建议更换"
    return f"{action}：{delta_text}"
