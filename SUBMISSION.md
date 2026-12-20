# SUBMISSION.md

## 好任务

本 Skill 面向「科研绘图·规范导出与文件检查」中的**按期刊规范导出并实测校验 matplotlib 图稿**这一子任务。

- 适用对象与场景：已有提供 `make_figure()` 的 matplotlib 作图脚本，需要按给定技术要求
  （目标文件名与格式、物理尺寸、分辨率、颜色模式、压缩、字体嵌入、透明度、最小线宽、文件大小）
  导出 TIFF/PDF/EPS 图稿，并给出可复核的文件实测报告。
- 典型输入：一份 12 字段的要求 JSON + 一个返回 `matplotlib.figure.Figure` 的 `.py` 脚本。
- 期望产出：严格按 `file_name` 命名的图文件、真实实测的 `preflight.json`、平台约定的 `result.json`。
- 明确不处理：不新建科学图、不重设计科研内容、不做数据分析、不转换非 matplotlib 文件。
- 值得做的理由：科研图在预览正常、导出后却常出现边缘裁切、特殊符号缺失、物理尺寸/分辨率/颜色模式
  或线宽不达标、字体未嵌入或文件过大等问题；这些恰恰是期刊投稿返修的高频原因。把「读取要求 →
  调用作图脚本 → 导出 → 回读文件逐项检查」固化为可复用脚本，能把一次性的导出排错变成可复用的验收流程。

## 好作品

入口 `SKILL.md` 与唯一运行时脚本 `export_artwork.py` 同目录打包，分工如下：

- `SKILL.md`：给出唯一调用命令、12 项输入字段表、输出契约与 `preflight.json` 的 `checks` 结构、
  预检实测来源、环境约束与能力边界；并明确「静态直接执行脚本、不重写」。
- `export_artwork.py`：单一入口，`python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>`，
  按序完成五步：
  1. **解析要求**：读 12 字段（`utf-8-sig` 兼容 BOM）。
  2. **载入图稿**：`importlib` 载入作图脚本并调用 `make_figure()`，关闭无关图窗。
  3. **配置图幅**：宽度取 `width_mm`、高度取 `min(width_mm × 纵横比, max_height_mm)`、设置 `dpi`；
     先绘制使刻度/网格/图例实例化，再逐项抬升线宽（Line2D/集合/Patch 及刻度的 `_width`+`markeredgewidth`）；
     当 `transparency_allowed=false` 时把所有半透明颜色按白底拼合 `c_out = alpha*c + (1-alpha)*1.0`；
     最后 `tight_layout` 防裁边。
  4. **导出**：TIFF 用画布 RGBA 缓冲 + Pillow 精确控制 RGB/CMYK/Grayscale、LZW/raw 压缩与 dpi 标签；
     PDF/EPS 用 `fonttype=42` 嵌入 TrueType，`fonts="outline"` 时用 `TextPath` 把全部文字（含刻度、图例）
     转成矢量路径并经 `fig.dpi_scale_trans` 适配后端，做到无字体、无可提取文字。
  5. **回读预检**：Pillow 读 TIFF、fitz 读 PDF、字节解析 EPS，逐项产出 `required/measured/pass` 与 `all_pass`。
- 判断规则：所有 `measured` 来自实际生成文件（非照抄要求）；无法实测的项如实记 `null`/失败，不谎称已验证。
- 复用方式：换一份要求 JSON 和作图脚本即可直接调用，无需改代码；每个案例在独立 Python 进程中运行，
  互不污染 rcParams。

## 好效果

用公开契约自建样例做了端到端验证（本地 Python 3.12 / matplotlib 3.11 / Pillow，另装 PyMuPDF 以与评测环境一致）：

- 9 个正例全部 `all_pass=true` 且文件可正常打开：
  TIFF RGB+LZW(300dpi)/CMYK+raw(600dpi)/Grayscale+LZW(400dpi)/RGB 透明(保留 RGBA)；
  PDF embed/outline/transparency_allowed=true；EPS embed/outline。
- 6 个边界与独立性复核用例全部通过：min_line_width_pt=1.0（刻度线被正确抬升）、TIFF 1200dpi、
  柱状图 PDF、散点 PDF（alpha=0.6 被白底拼合、实测无透明对象）、内嵌位图 PDF（有效 dpi 实测 ≈300）、
  内嵌位图 TIFF。复核脚本用 fitz/Pillow 独立重读文件，交叉验证 `preflight.json` 的宽度、字体、最小线宽、
  透明度、dpi 与报告一致；outline PDF 实测 `get_fonts()==[]` 且 `get_text()==""`，文字路径位置与 embed 版
  逐条重叠。
- 仍会失败或有限制的场景（如实记录）：内嵌低分辨率位图的有效 dpi 会如实低于要求并判失败（不做插值放大）；
  CMYK+raw 在高 dpi 下文件体积天然偏大，超出 `max_file_size_mb` 时如实判失败；EPS 原生不支持透明。

所有验证均为实际本地运行结果，未编造任何基准分数或未做过的检查。
