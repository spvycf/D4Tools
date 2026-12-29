# 装备对比悬停识别 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 打开装备对比建议后，用本地 RapidOCR small 读取左右提示框并给出更换建议。

**Architecture:** 复用现有提示框定位，补左右双框查找；OCR 只读仓库内 small 模型；解析与对比走现有 `gear_compare`；浮窗画建议横幅。

**Tech Stack:** RapidOCR 3.10.1、onnxruntime、现有 OpenCV / DXGI 截屏 / Tk 浮窗。

**Spec:** `docs/superpowers/specs/2026-12-29-gear-compare-hover-ocr-design.md`

## Global Constraints

- RapidOCR 3.10.1 默认 small：Det/Rec PP-OCRv6 small，Cls PP-OCRv4 mobile
- 模型放 `assets/ocr/`，运行时不下载
- 保留 `opencv-python==4.12.0.88`，不并行安装 headless
- 方法最多 120 行；禁止魔法数字；数据对象加中文注释
- 不主动生成测试类；不自动提交

## Review Focus

- 只出现一块提示框时不给更换建议
- OCR 把 `x` 认成 `×` 或漏空格时仍能解析
- 开关关闭时不跑 OCR
- 模型文件缺失时功能降级并打日志
- 同一画面不重复识别

---

### Task 1: 下载并校验模型

**Files:**
- Create: `assets/ocr/PP-OCRv6_det_small.onnx`
- Create: `assets/ocr/PP-OCRv6_rec_small.onnx`
- Create: `assets/ocr/ch_ppocr_mobile_v2.0_cls_mobile.onnx`

- [ ] 从 RapidAI 魔搭 v3.10.0 下载三文件并核对 SHA256

### Task 2: 双提示框与 OCR

**Files:**
- Modify: `src/tooltip_box.py`
- Create: `src/tooltip_ocr.py`

**Interfaces:**
- Produces: `find_compare_tooltip_boxes(pixels, cursor_x, cursor_y) -> tuple | None`
- Produces: `TooltipOcr.read_lines(pixels, box) -> tuple[str, ...]`

- [ ] 实现左右双框查找与本地 OCR 读行

### Task 3: 浮窗接入

**Files:**
- Modify: `src/overlay.py`
- Modify: `src/gear_compare.py`
- Modify: `src/translations.py`
- Modify: `requirements.txt`
- Modify: `D4Tools.spec`

- [ ] 开关打开时识别、对比、绘制建议；打包带上模型和 rapidocr/onnxruntime
