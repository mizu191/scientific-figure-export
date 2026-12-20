---
name: scientific-figure-export
description: >-
  Export a matplotlib figure to TIFF / PDF / EPS exactly per a requirements JSON
  (file_name, format, width_mm, max_height_mm, dpi, color_mode, compression,
  transparency_allowed, fonts, min_line_width_pt, max_file_size_mb) and run a
  truthful real-file preflight that writes preflight.json and result.json. Use
  when given a requirements JSON plus a plotting script defining make_figure()
  and asked to export and verify a scientific figure. NOT for creating new
  figures, data analysis, or non-matplotlib formats.
---

# Scientific Figure Export & Preflight（规范导出与文件检查）

本 Skill 打包一个确定性脚本 `export_artwork.py`，与本 `SKILL.md` 位于同一目录。
评测器会**静态直接执行该脚本**，不会在运行时调用 AI 现写代码，因此不要重写、
不要重新实现、不要修改作图脚本。

## 立即执行（唯一命令，执行一次）

```bash
python3 -X utf8 <SKILL_DIR>/export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

- `<要求.json>`：12 项技术要求配置（见下）。
- `<作图脚本.py>`：定义 `make_figure()` 并返回 `matplotlib.figure.Figure` 的脚本。
- `<输出目录>`：脚本会自动创建，并写入图文件、`preflight.json`、`result.json`。

完成标志：命令退出码 0（`preflight.json` 的 `all_pass == true`）；退 1 表示存在未通过项
（预检报告仍已写出且如实记录失败项）；退 4 表示输入或执行异常，并尽量留下结构化失败报告。

## 输入契约（`<要求.json>` 精确 12 字段）

| 字段 | 取值与含义 |
| --- | --- |
| `journal` | 期刊名称（备注，不参与导出） |
| `file_name` | 目标导出文件名（含扩展名，仅单个安全文件名，禁止目录穿越） |
| `format` | `"TIFF"` / `"PDF"` / `"EPS"`（单页；PDF/EPS 矢量不栅格化） |
| `width_mm` | 目标宽度 mm（实测误差 ≤ ±0.5 mm，内容不裁边） |
| `max_height_mm` | 高度上限 mm（尽量保持原图纵横比） |
| `dpi` | 300–1200；TIFF 按该 dpi 真实渲染并写 dpi 标签；PDF/EPS 内嵌位图有效分辨率 ≥ 该值 |
| `color_mode` | 仅 TIFF：`"RGB"` / `"CMYK"` / `"Grayscale"` |
| `compression` | 仅 TIFF：`"LZW"` 或 `null`（null = 无压缩 raw） |
| `transparency_allowed` | 布尔；`false` 时不含半透明对象/软蒙版/Alpha，半透明按白底拼合 `c_out = alpha*c + (1-alpha)*1.0` |
| `fonts` | 仅 PDF/EPS：`"embed"`（嵌入可编辑非 Type3 字体，文字可提取）或 `"outline"`（全部转曲，无字体、无可提取文字）；TIFF 为 `null` |
| `min_line_width_pt` | 仅 PDF/EPS：每条描边（坐标轴/刻度/网格/误差棒/图例框/柱边/等高线）线宽 ≥ 该值（pt）；TIFF 为 `null` |
| `max_file_size_mb` | 文件大小上限（1 MB = 1024×1024 字节） |

## 输出契约

`<输出目录>` 下写出：

1. **图文件**：名称严格等于 `file_name`。
2. **`preflight.json`**：真实文件实测报告，结构如下（`required`/`measured`/`pass` + 顶层 `all_pass`）：

```json
{
  "file": "Fig2.pdf",
  "checks": {
    "format":            {"required": "PDF",   "measured": "PDF",   "pass": true},
    "width_mm":          {"required": 89,      "measured": 88.98,   "pass": true},
    "height_mm":         {"required": "<= 240","measured": 66.7,    "pass": true},
    "fonts":             {"required": "embed", "measured": "TrueType", "pass": true},
    "min_line_width_pt": {"required": ">= 0.5","measured": 0.525,   "pass": true},
    "transparency":      {"required": "none",  "measured": "none",  "pass": true},
    "file_size_mb":      {"required": "<= 5",  "measured": 0.041,   "pass": true}
  },
  "all_pass": true
}
```

必填 `checks` 键名：
- 所有格式必含 `format`、`width_mm`、`height_mm`、`file_size_mb`；
- TIFF 必含 `dpi`、`color_mode`；`compression == "LZW"` 时还含 `compression`；
- PDF/EPS 必含 `fonts`、`min_line_width_pt`；PDF 含内嵌位图时还含 `dpi`；
- `transparency_allowed == false` 时必含 `transparency`。

3. **`result.json`**：平台统一约定的结果信封（`status`/`success`/`all_pass`/`file`/`outputs`）。

## 预检实测来源（全部回读真实文件，绝不伪造）

- TIFF：Pillow 读像素尺寸/DPI 标签/色彩模式/压缩标签(259)/Alpha；尺寸 = 像素 ÷ dpi × 25.4。
- PDF：PyMuPDF(fitz) 读 `MediaBox`、逐字体 `extract_font()`、`get_drawings()`、`get_images()`/`get_image_rects()` 与 `get_text()`；另检查 `/SMask`、非 1 的 `/ca`/`/CA`、透明组和透明页面背景。位图 dpi 由实际像素量与页面尺寸反算，导出前还按原始像素量禁止低分辨率图上采样冒充达标。
- EPS：优先解析 `%%HiResBoundingBox`（回退 `%%BoundingBox`）、Type42 字体程序（`sfnts`/`FontFile2`）、`glyphshow` 与实际 `setlinewidth`。

## 环境约束与限制

- 仅使用预装的 `matplotlib`、`numpy`、`Pillow`、`pymupdf`(fitz, 可选)、`pypdf`(可选)；
  不依赖 Ghostscript / Inkscape 等外部程序。
- 单案例 120 秒、无外网。
- 内嵌低分辨率位图如实报告有效 dpi（不插值放大谎称高分辨率）；EPS 原生不支持透明，
  如需透明会如实报告而非伪造。
- 只做导出与检查，不新建科学内容、不分析数据、不转换非 matplotlib 文件。
