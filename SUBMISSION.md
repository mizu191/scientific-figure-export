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
     先绘制使刻度/网格/图例实例化，再逐项抬升线宽（Line2D、标记、误差棒端帽、集合、Patch、注释箭头及刻度）；
     当 `transparency_allowed=false` 时把半透明颜色与 RGBA 位图按白底拼合，同时保留不透明深色背景；
     清除矢量对象的栅格化标志，最后收紧排版。
  4. **导出**：TIFF 用 Agg 画布 RGBA 缓冲 + Pillow 精确控制 RGB/CMYK/Grayscale、LZW/raw 压缩与 dpi 标签；
     PDF/EPS 嵌入带字体程序的 Type42 TrueType。`fonts="outline"` 时按 matplotlib 原布局逐行转曲，覆盖刻度、
     图例标题、表格、偏移文本和带框旋转注释，并冻结图例与箭头几何，做到无字体、无可提取文字且画面等价。
     内嵌位图按原始像素量限制采样 dpi，低分辨率图不得通过插值放大虚假达标。
  5. **回读预检**：Pillow 读 TIFF、fitz 读 PDF、字节解析 EPS，逐项产出 `required/measured/pass` 与 `all_pass`。
- 判断规则：所有 `measured` 来自实际生成文件（非照抄要求）；无法实测的项如实记 `null`/失败，不谎称已验证。
- 复用方式：换一份要求 JSON 和作图脚本即可直接调用，无需改代码；每个案例在独立 Python 进程中运行，
  互不污染 rcParams。

## 好效果

按公开契约自建样例，在 Python 3.12 / matplotlib 3.11 / Pillow / PyMuPDF 1.26.6 环境中连续完成 3 轮完整验收，每轮均为 **36/36 通过**：

- 9 个主回归：TIFF RGB+LZW、CMYK+raw、Grayscale+LZW、允许透明的 RGBA；PDF embed/outline/允许透明；EPS embed/outline。
- 6 个独立复核：1.0 pt 最小线宽、1200 dpi TIFF、柱状图、半透明散点、内嵌位图 PDF/TIFF；用 fitz/Pillow 重读并交叉验证宽度、字体、线宽、透明度与 dpi。
- 17 个对抗用例：数学符号、图例标题、科学计数偏移、表格、多行/旋转/带框注释、RGBA 软蒙版、细标记和误差棒、干扰性 rcParams、直接构造 `Figure`、深色背景、主动栅格化矢量对象等。低分辨率位图负例按预期保留原始像素并判 `all_pass=false`。
- 4 个安全/失败报告用例：目录穿越、缺字段、作图脚本异常、合法含空格文件名。异常路径留下结构化失败结果，恶意文件名未在输出目录外创建文件。
- 对普通图、复杂文字图和带框旋转注释分别渲染 embed/outline 对照图，检查文字位置、图例布局、箭头、背景框和裁剪范围；outline PDF 同时满足 `get_fonts()==[]` 与 `get_text()==""`。

无法实测的属性记为 `null` 且检查失败；超出文件大小上限或位图原生分辨率不足时不伪报通过。所有验证均为实际本地运行结果。
