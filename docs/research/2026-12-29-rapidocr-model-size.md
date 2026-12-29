# RapidOCR tiny、small 与 medium：装备对比 OCR 选型调研

日期：2026-12-29。对照的是 RapidOCR 3.10.1 可切换的 PP-OCRv6 三档 ONNX 模型，以及 Windows.Media.Ocr。PaddleOCR 完整运行时只用来核对模型指标来源，不作为第四方案。

功能对照在各节表格里。所有〔标记〕统一定义在文末 §8 来源表；表格内不设「出处」列或行。每张对比表后跟一句总结，归纳该表的胜负与代价。

## 1. 背景与对象

### 1.1 调研背景

装备对比建议已经能从两段提示框文本算出更换结论，下一步要把悬停画面读成这些文本。引擎和模型档位不定，就无法开始打包和识别。

| 项 | 现状 |
| --- | --- |
| 平台 / 运行时 | Windows 桌面浮窗；Python 打包为 `D4Tools.exe` |
| 已在用 | `opencv-python==4.12.0.88`；当前 exe 约 62 MB；悬停框定位已有，OCR 已移除 |
| 要解决的问题 | 读出左右两块装备提示框里的中文词缀、百分号、`x` / `[x]` 和数字 |
| 硬性约束 | 离线、免注入、数字读错会直接改更换建议；打包体积和游戏内 CPU 占用要可控 |
| 非目标 | 全屏文档 OCR、云端大模型、手写识别、多语言界面 |
| 决策维度 | 识别能力、打包体积、CPU 耗时、上手与维护 |

现状里最硬的约束是：伤害对比依赖精确数字，同时这是游戏内浮窗，不能为了再高一点的通用准确率把 medium 那种服务端模型打进去。

### 1.2 对象与版本

| 候选 | 本文取哪一代 | 依据 |
| --- | --- | --- |
| RapidOCR small | **rapidocr 3.10.1**（2026-12-08）；默认 Det/Rec PP-OCRv6 small + Cls PP-OCRv4 mobile | PyPI 当前版；`rapidocr>=3.9.0` 默认档〔RO-REL〕〔RO-DEF〕〔RO-390〕 |
| RapidOCR tiny | 同一 3.10.1，Det/Rec 改为 PP-OCRv6 tiny | 官方用法允许改 `ModelType.TINY`〔RO-USE〕 |
| RapidOCR medium | 同一 3.10.1，Det/Rec 改为 PP-OCRv6 medium | 官方用法允许改 `ModelType.MEDIUM`〔RO-USE〕 |
| Windows.Media.Ocr | Windows 10 起提供的系统 OCR | 微软 API 文档〔WIN-OCR〕 |

| 对象 | 形态与解决的问题 | 典型场景 / 谁在用 | 生态位 |
| --- | --- | --- | --- |
| RapidOCR | Python 库；把 PaddleOCR 模型转成 ONNX 后本地推理 | 离线桌面/服务端 OCR | 替代完整 PaddleOCR 运行时 |
| Windows.Media.Ocr | 系统 API；依赖本机已装 OCR 语言包 | UWP / Win32 截图识字 | 不打包模型，能力随系统语言包变化 |

RapidOCR 三档是同一库的模型规格差异；Windows OCR 是另一类系统组件。PaddleOCR 官方把 tiny / small / medium 分别标成边缘、移动/桌面、服务端〔PD-V6〕。

不把完整 PaddleOCR 列为候选：此前核对过其基础依赖体积明显大于当前浮窗，且本项目只需要本地识别裁切后的提示框。

## 2. 核心能力对比

### 2.1 能力有无

| 能力 | RapidOCR small | RapidOCR tiny | RapidOCR medium | Windows.Media.Ocr |
| --- | --- | --- | --- | --- |
| 离线中文识别 | 有。默认支持中英文〔RO-HOME〕 | 有。tiny 支持简体中文〔RO-LIST〕 | 有〔RO-LIST〕 | 有，但本机必须已装对应 OCR 语言包〔WIN-LANG〕 |
| 模型随包装走 | 有。whl 预置默认 small 三模型〔RO-INST〕 | 无。需另下 tiny 模型〔RO-LIST〕 | 无。需另下 medium 模型〔RO-LIST〕 | 有。不打包模型 |
| 输出文字框位置 | 有。检测+识别流水线 | 有 | 有 | 有。按行/词返回位置〔WIN-OCR〕 |
| 不依赖玩家系统语言设置 | 有 | 有 | 有 | 无。可用语言列表来自本机已装包〔WIN-LANG〕 |

这组能力里，RapidOCR 三档都能离线读中文；small 是唯一已经打进安装包的默认档。Windows OCR 体积最小，但识别是否可用取决于玩家机器上的语言包。

### 2.2 官方准确率与场景定位

PaddleOCR 在自建多场景集上的数字如下。该集不是暗黑 4 提示框，只能比较三档相对高低〔PD-V6〕。

| 项 | tiny | small | medium |
| --- | --- | --- | --- |
| 官方定位 | 边缘 / IoT〔PD-V6〕 | 移动 / 桌面〔PD-V6〕 | 服务端〔PD-V6〕 |
| 检测 Hmean | 80.6% | 84.1% | 86.2% |
| 识别加权准确率 | 73.5% | 81.3% | 83.2% |
| 印刷中文识别 | 86.7% | 90.5% | 91.5% |
| 屏幕文字识别 | 71.2% | 79.7% | 82.5% |
| 艺术字体识别 | 54.7% | 68.4% | 71.2% |
| 易混字符识别 | 52.3% | 64.1% | 64.9% |

small 相对 tiny，识别加权准确率高 7.8 个百分点，屏幕文字高 8.5 个百分点，艺术字体高 13.7 个百分点。medium 相对 small 只再高 1.9 / 2.8 / 2.8 个百分点。装备提示框更接近屏幕文字和艺术字体，这一维 small 已经吃到大部分收益。

Windows OCR 的微软文档没有给出与上表可比的准确率，本文也没有在暗黑 4 截图上实测，记为未验证。

### 2.3 体积与 CPU 耗时

RapidOCR 魔搭 ONNX 文件大小为本次打开仓库文件列表所得；PaddleOCR 文档里的 MB 是其推理模型标称体积〔MS-FILES〕〔PD-DET〕〔PD-REC〕。

| 项 | tiny | small | medium |
| --- | --- | --- | --- |
| 检测 ONNX | 1.74 MB | 9.47 MB | 59.24 MB |
| 识别 ONNX | 4.28 MB | 20.25 MB | 73.08 MB |
| 方向分类 ONNX | 默认可继续用 PP-OCRv4 mobile，0.56 MB | 同左 | 同左 |
| 三模型合计 | 约 6.58 MB | 约 30.28 MB | 约 132.88 MB |
| Intel Xeon 8350C + ONNX Runtime 端到端 | 0.22 s/图 | 0.61 s/图 | 3.31 s/图〔PD-V6〕 |

small 的模型合计大约是 tiny 的 4.6 倍，但仍是几十 MB；medium 超过 130 MB，且同一 CPU 基准上比 small 慢约 5 倍。浮窗只识别裁切后的两块提示框，实际耗时会低于整图基准，但三档相对快慢仍按这个比例看。Windows OCR 不增加模型文件；其本机耗时本文未测。

`rapidocr` 3.10.1 安装包为 27,292,350 字节〔RO-PYPI〕。`rapidocr>=2.0.6` 起需另装 `onnxruntime`〔RO-INST〕。打进现有 62 MB exe 后的最终增量，要等实际 PyInstaller 打包才能量准。

## 3. 上手复杂度

| 项 | RapidOCR small | RapidOCR tiny | RapidOCR medium | Windows.Media.Ocr |
| --- | --- | --- | --- | --- |
| 安装 / 获取 | `pip install rapidocr onnxruntime`〔RO-INST〕 | 同左，再指定 tiny 并下载模型 | 同左，再指定 medium 并下载模型 | 系统自带 API，另装语言包〔WIN-LANG〕 |
| 前置条件 | 保留现有 `opencv-python`，不要再装 headless 造成 cv2 冲突〔RO-INST〕 | 同左 | 同左 | 玩家机器已装中文 OCR 语言包 |
| 首次跑通 | 默认 `RapidOCR()` 即可〔RO-DEF〕 | 改两个 `model_type` | 改两个 `model_type` | 创建引擎并处理语言包缺失 |
| 日常操作 | 对裁切图调用一次 | 同左 | 同左 | 同左，但要处理语言包差异 |
| 额外要维护的组件 | onnxruntime + 预置模型 | onnxruntime + 另下模型 | onnxruntime + 另下大模型 | 语言包安装说明 |
| 迁移成本 | 以后改 tiny/medium 只改参数 | 可改回 small | 可改回 small | 换引擎要重写调用层 |

small 第一次跑通步骤最少，因为默认模型和配置已经在包里。tiny / medium 只多下载和改参数；Windows OCR 的额外成本在玩家环境，不在开发机。

## 4. 性价比与使用难度

| 项 | RapidOCR small | RapidOCR tiny | RapidOCR medium | Windows.Media.Ocr |
| --- | --- | --- | --- | --- |
| 许可 / 价格 | Apache-2.0；模型版权归百度〔RO-HOME〕 | 同左 | 同左 | 系统 API，无单独模型许可费 |
| 隐藏成本 | 打包体积增加；需处理 opencv 包冲突 | 体积更小，准确率下降 | 体积和 CPU 都明显上升 | 部分玩家缺语言包，功能直接不可用 |
| 日常步骤数 | 悬停稳定后识别一次 | 同左 | 同左，单次更慢 | 同左 |
| 心智负担 | 低。跟官方默认一致 | 中。要接受更高误读风险 | 中。要接受更大包和更慢推理 | 高。要解释语言包 |
| 维护频率 | 跟 rapidocr 版本 | 同左，且 tiny 不在默认包内 | 同左 | 跟 Windows 语言包策略 |
| 折算结论 | 无法定价。替代指标：默认包 27.2 MB + 另装 onnxruntime | 无法定价。替代指标：模型约 6.6 MB | 无法定价。替代指标：模型约 132.9 MB | 无法定价。替代指标：不增加模型文件 |

一年下来，small 贵在多几十 MB 安装包；tiny 省体积，但数字误读会让更换建议反复不可信；medium 贵在包体和战斗中的 CPU。Windows OCR 开发侧最省，玩家侧环境不一致最贵。本项目 F-06 已因 Windows OCR 与悬停截屏维护成本移除过一次〔PRD-F06〕。

## 5. 优缺点

| 点 | RapidOCR small | RapidOCR tiny | RapidOCR medium | Windows.Media.Ocr |
| --- | --- | --- | --- | --- |
| 数字和符号要稳 | 判定：优先。官方屏幕/艺术字体明显高于 tiny | 判定：不优先。屏幕 71.2%、艺术字体 54.7% | 判定：略优于 small，幅度小于 tiny 到 small | 判定：未验证。旧方案已因维护成本移除 |
| 浮窗体积 | 判定：可接受。默认模型约 30 MB | 判定：最省 | 判定：偏大。检测+识别已超 130 MB | 判定：最省 |
| 游戏内 CPU | 判定：可接受。官方 CPU 基准 0.61 s/整图 | 判定：最快 | 判定：不适合。同基准 3.31 s/整图 | 判定：未验证 |
| 离线可复现 | 判定：满足。模型随包装走 | 判定：满足，但要另带模型 | 判定：满足，但要另带大模型 | 判定：不完全满足。依赖本机语言包 |
| 与现有工程衔接 | 判定：可接。已有 opencv-python | 判定：可接 | 判定：可接 | 判定：可接，但 F-06 已删除旧实现 |

按这些约束，small 最贴合：准确率明显高于 tiny，体积和耗时又明显低于 medium。剩下的代价是安装包变大，以及必须避免 `opencv-python-headless` 与现有 `opencv-python` 同时安装。

## 6. 风险与影响

| 风险 | RapidOCR small | RapidOCR tiny | RapidOCR medium | Windows.Media.Ocr |
| --- | --- | --- | --- | --- |
| 合规 / ToS | 未发现。本地 OCR，不读内存 | 同左 | 同左 | 同左 |
| 安全与凭据 | 未发现。无云端调用 | 同左 | 同左 | 同左 |
| 供应链 | 依赖 PyPI 的 rapidocr / onnxruntime；模型来自 RapidAI 魔搭托管〔RO-LIST〕 | 同左 | 同左 | 依赖 Windows 组件 |
| 锁定与迁移 | 低。三档只改参数 | 低 | 低 | 中。换引擎要重写 |
| 维护与停更 | 3.10.1 为当前 PyPI 版〔RO-PYPI〕 | 同左 | 同左 | 系统 API，文档仍在〔WIN-OCR〕 |
| 对现有流程的影响 | exe 变大；需改打包收集模型和 onnxruntime | 同左，增量更小 | 同左，增量和 CPU 更大 | 需恢复语言包检测和失败提示 |

真正会咬人的风险有两条：一是还没在暗黑 4 提示框上实测，官方通用集不能代替游戏字体；二是打包时若同时装入 `opencv-python` 和 `opencv-python-headless`，官方明确说会有 cv2 冲突〔RO-INST〕。这两条都可在接入时验证和规避。

## 7. 综合结论

small 在“装备对比需要的识别能力”上明显优于 tiny，在体积和 CPU 上明显优于 medium；Windows OCR 体积最好，但语言包依赖和旧方案维护成本不适合作为第一版主引擎。

| 维度 | 胜者 | 依据 |
| --- | --- | --- |
| 核心能力 | RapidOCR small | 屏幕/艺术字体准确率明显高于 tiny，接近 medium〔PD-V6〕 |
| 上手复杂度 | RapidOCR small | 默认模型已打进 whl〔RO-INST〕 |
| 性价比与使用难度 | RapidOCR small | 桌面档定位；体积和 CPU 仍适合浮窗〔PD-V6〕〔PD-DET〕 |
| 优缺点 | RapidOCR small | 同时满足离线、数字稳定、包体可控 |
| 风险与影响 | RapidOCR small | 风险主要是未实测和 opencv 打包，可验证 |

没有一边全胜：tiny 和 Windows OCR 更小，medium 通用准确率略高。胜负由“数字读错会改建议”和“游戏浮窗不能上服务端模型”这两条约束决定。

**条件推荐**：

- 如果目标是第一版装备对比建议，选 RapidOCR 3.10.1 默认 small。代价是安装包增加几十 MB，并要另带 onnxruntime。
- 如果后续用真实提示框截图证明 tiny 的数字和 `x` / `[x]` 足够稳，再换成 tiny 以缩小包体。代价是官方屏幕和艺术字体指标明显更低。
- 如果 small 在真实提示框上仍频繁读错艺术字体或易混字符，再升 medium。代价是模型超过 130 MB，CPU 基准约为 small 的 5 倍。
- 如果必须零模型打包，且能接受玩家先装中文 OCR 语言包，才考虑 Windows.Media.Ocr。代价是环境不一致，且本项目已经因此移除过悬停识别。

未验证项：本文没有在暗黑 4 提示框截图上跑 tiny / small / medium，也没有实测 Windows OCR 对 `x[26-50]%` 这类行的识别结果；打包后 exe 增量也还没有用 PyInstaller 量过。

## 8. 来源

下列页面和源码文件均在本次调研中打开。版本号与日期只来自这些页面。

| 标记 | 说明 | URL |
| --- | --- | --- |
| RO-REL | PyPI rapidocr 3.10.1，上传时间 2026-12-08 | https://pypi.org/project/rapidocr/ |
| RO-PYPI | rapidocr 3.10.1 wheel 大小 27292350 字节 | https://pypi.org/pypi/rapidocr/3.10.1/json |
| RO-HOME | RapidOCR 简介、默认中英文、Apache 2.0、模型版权归百度 | https://rapidai.github.io/RapidOCRDocs/ |
| RO-DEF | `rapidocr>=3.9.0` 默认 Det/Rec PP-OCRv6 small + Cls PP-OCRv4 mobile；whl 预置默认模型 | https://rapidai.github.io/RapidOCRDocs/v3.10.0/en/model_list/ |
| RO-USE | 可用 `ModelType.TINY` / `MEDIUM` 切换档位 | https://rapidai.github.io/RapidOCRDocs/v3.10.0/en/install_usage/rapidocr/usage/ |
| RO-390 | v3.9.0 将 PP-OCRv6 small 设为默认，whl 从约 15 MB 增至约 29 MB | https://rapidai.github.io/RapidOCRDocs/v3.10.0/changelog/v3.9.0/ |
| RO-INST | 安装需另装 onnxruntime；包约 27.2M 且含三个默认模型；不要同时装 opencv-python 与 headless | https://rapidai.github.io/RapidOCRDocs/v3.10.0/install_usage/rapidocr/install/ |
| RO-LIST | PP-OCRv6 tiny/small/medium 路由与语言覆盖 | https://rapidai.github.io/RapidOCRDocs/v3.10.0/en/model_list/ |
| MS-FILES | RapidAI/RapidOCR 魔搭 ONNX 文件大小 | https://www.modelscope.cn/api/v1/models/RapidAI/RapidOCR/repo/files?Recursive=true |
| PD-V6 | PP-OCRv6 三档定位、检测/识别准确率、CPU 端到端耗时 | https://www.paddleocr.ai/latest/en/version3.x/algorithm/PP-OCRv6/PP-OCRv6.html |
| PD-DET | PP-OCRv6 检测模型标称体积与场景说明 | https://github.com/paddlepaddle/paddleocr/blob/main/docs/version3.x/module_usage/text_detection.en.md |
| PD-REC | PP-OCRv6 识别模型标称体积与准确率 | https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/module_usage/text_recognition.en.md |
| WIN-OCR | Windows.Media.Ocr.OcrEngine 能力说明 | https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine |
| WIN-LANG | 使用某语言前必须在本机安装对应 OCR 语言包 | https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine.availablerecognizerlanguages?view=winrt-28000 |
| PRD-F06 | D4Tools 曾因 Windows OCR 与悬停截屏维护成本移除 F-06 | docs/PRD.md |

本文没有做的事：没有在暗黑 4 截图上实测三档 RapidOCR 或 Windows OCR；没有重新打包 D4Tools.exe。PaddleOCR 检测/识别模块页是 GitHub 文档镜像，指标与 paddleocr.ai 正文一致。
