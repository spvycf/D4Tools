# 装备对比悬停识别

日期：2026-12-29

## 意图

打开「装备对比建议」后，读取背包悬停时左右两块装备提示框，按已锁定的自身贡献规则给出更换建议。

## 目标

- 使用 RapidOCR 3.10.1 默认 small 档：Det/Rec PP-OCRv6 small，Cls PP-OCRv4 mobile
- 模型放在仓库 `assets/ocr/`，运行时不联网下载
- 只在开关打开且右侧栏打开时识别
- 同一对提示框内容不变时不重复 OCR
- 建议画在浮窗上

## 非目标

- 不比较技能、巅峰、神符
- 不计入宝石和插槽
- 不恢复旧的 Windows OCR
- 不在本轮做完整 PyInstaller 重打包

## 约束

- 本机没有已下载的 RapidOCR 模型，改为从 RapidAI 魔搭官方地址下载并校验 SHA256
- 继续使用现有 `opencv-python`，不并行安装 `opencv-python-headless`
- 方法不超过 120 行；常量进模块常量；数据对象加中文注释
- 不主动新增测试类；不自动提交

## 方案

采用「定位两块提示框 + 本地 small OCR + 现有 gear_compare」。单框无法对比；全屏 OCR 过重。

## 设计

1. `tooltip_box.find_compare_tooltip_boxes`：先找光标旁提示框，再找其左侧另一块相近尺寸卡片。左为已装备，右为背包。
2. `tooltip_ocr.TooltipOcr`：加载仓库内三个 ONNX，裁切后识别，按从上到下返回文本行。
3. `overlay.work`：开关打开时调用上述能力，解析后 `compare_gear`，发布 `gear_compare` 标记。
4. 浮窗绘制建议横幅：建议更换 / 不建议更换，并带双方贡献值。

内容指纹变化才重新识别。识别失败时不画建议，并打日志。
