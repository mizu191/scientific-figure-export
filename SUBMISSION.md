# SUBMISSION — 科研绘图·规范导出与文件检查

## 好任务

本 Skill 面向「规范导出与文件检查」中**从已有 matplotlib 图稿出发、按技术规范导出并预检交付文件**这一类任务。

- **适用对象与场景**：投稿前把科研图按期刊/机构规范交付为 TIFF、PDF 或 EPS 的流程；输入是「技术要求配置文件（JSON）」与「提供 `make_figure()` 的 matplotlib 作图脚本」，期望产出是符合规范的图文件、一份逐项实测的 `preflight.json` 和平台约定的 `result.json`。
- **典型输入**：`requirements.json`（目标文件名 `file_name`、格式、物理尺寸、分辨率、颜色模式、压缩方式、字体、透明度、线宽、文件大小上限）与 `plotting_script.py`（`make_figure()` 返回 `Figure`）。
- **期望产出**：按 `file_name` 命名的图文件；`preflight.json`（每项含 `required`/`measured`/`pass`，顶层 `all_pass`）；`result.json`。
- **明确不处理**：不新增或重新设计科研内容、不做数据分析、不转换非 matplotlib 图稿、不处理题面之外的格式；对「没有在外部软件中实际验证过」的兼容性，绝不在报告中声称已验证。
- **为什么值得做**：作图中预览正常而导出后边缘裁切、特殊符号缺失、色彩/DPI/字体不符合要求是真实且高频的交付事故；把这些判断固化为可复用的「读取要求→调用脚本→导出→逐项实测→汇总」流程，能让 AI 稳定复现规范交付，而不是依赖临场猜测。

## 好作品

Skill 入口为 `SKILL.md`（含 `name`、`description` YAML frontmatter），工作脚本为同目录的 `export_artwork.py`，两者构成最小可用包；说明文档为 `README.md` 与本文档。

- **入口与脚本分工**：`SKILL.md` 给出单命令调用方式、输入定位顺序、输出目录约定、可接受的 requirements 字段表、预检口径与已知限制；`export_artwork.py` 负责解析要求、装载并配置 `make_figure()` 的图、导出目标格式、回读文件做预检并写 `preflight.json`/`result.json`。
- **主要步骤**：(1) 解析 requirements（大小写/标点不敏感，兼容常见同义字段与 inch/cm/mm/pt/px 单位）；(2) 设 `MPLCONFIGDIR` 后装载 `make_figure()`；(3) 配置图尺寸、DPI、字体、最小线宽、透明背景并做 `tight_layout` 防裁切；(4) 按格式导出——TIFF 经 Pillow 控制 RGB/CMYK/Gray、LZW/deflate/packbits 等压缩与 dpi 标签；PDF 用 `fonttype=42` 嵌入字体，并对 CMYK/Gray 做色彩算子后处理；EPS 用 `ps.fonttype=42` 嵌入 TrueType，并对 CMYK/Gray 做 `setcmykcolor`/`setgray` 后处理；(5) 回读文件实测各项并如实写报告。
- **判断规则**：每个检查项的 `pass` 由「实测值 vs 要求值」的比较得出，无法测量的项记为 `null` 且不臆造；`all_pass` 为各检查项的合取；导出失败时仍写一个 `success:false` 的 `result.json` 供评测读取。
- **复用方式**：新案例只需换一个 requirements JSON 与作图脚本，仍以 `export_artwork.py <要求.json> <作图脚本.py> <输出目录>` 调用；脚本在缺少参数时还能按内容自动发现输入。

## 好效果

我在本地对脚本做了真实执行验证，覆盖 11 个正例（非宣称）：

- **TIFF**：RGB/LZW（5×4 in, 300 dpi）、CMYK/deflate（8.5×11 cm, 600 dpi）、Grayscale/packbits（90×60 mm, 150 dpi）、透明 RGB（5×4 in, 200 dpi, alpha 通道）——文件可用 Pillow 正常打开，dpi 标签、颜色模式、压缩标签（tag 259）、物理尺寸均与要求一致。
- **PDF**：RGB、透明背景、Grayscale、CMYK 四例；`fonttype=42` 下字体以 `FontFile2` 嵌入；CMYK/Gray 后处理后的文件用外部渲染器（poppler `pdftoppm`）**无结构错误地渲染成功**，色彩空间由流内 `/DeviceGray`/`/DeviceCMYK` 声明测得。
- **EPS**：RGB、Grayscale、CMYK 三例；`ps.fonttype=42` 下内嵌 Type 42 TrueType；色彩算子替换为 `setgray`/`setcmykcolor` 后实测色彩空间正确。
- **预检真实性**：`preflight.json` 的 `measured` 值全部来自对真实文件的回读（Pillow 读 TIFF、字节级解析 PDF/EPS），并实测了最小线宽（PDF `w`、EPS `setlinewidth`）与 PDF 不透明背景是否存在的透明性判定。

仍会失败或受限的情况：EPS 无原生透明（如实报 `pass:false` 而不伪造）；PDF/EPS 的 CMYK/Gray 后处理若无法通过可解析性校验会自动回退为有效 RGB 文件并如实标记色彩不匹配；栅格输出的最小线宽以「图对象实测值（点）」报告，而非逐像素重测；脚本不负责绘图内容本身的科学正确性。
