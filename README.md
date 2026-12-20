# Scientific Figure Export & Preflight

按 12 字段规范导出 matplotlib 科研图稿（TIFF / PDF / EPS），并回读最终文件做真实预检。

## 调用

```bash
python3 -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

- `<要求.json>`：12 字段要求（见 `SKILL.md`）。
- `<作图脚本.py>`：定义 `make_figure()` 并返回 `matplotlib.figure.Figure`。
- `<输出目录>`：写出 `file_name` 图文件、`preflight.json`、`result.json`。

有效调用完成并写出报告时退出 0；是否存在未通过项由 `preflight.json` / `result.json` 的 `all_pass` 表示。退出 2 表示参数不足，退出 4 表示输入或执行异常并尽量留下结构化失败报告。`file_name` 仅接受单个安全文件名，不允许目录穿越。

## 实现要点

- 显式汇总所有 artist 边界，将完整中间稿等比放入固定物理页面，避免轴外内容裁切和高图拉伸。
- TIFF 最终像素页精确控制颜色、压缩和 dpi；PDF 保持矢量/字体并重排页面；EPS 保留原始资源并外加等比 CTM。
- 线宽缩放补偿、原生位图 dpi 限制、精确一次 Alpha 拼合、PDF 残余软蒙版修复。
- 最终文件原子发布后重新回读；所有 pass 由未舍入实测值决定。

## 依赖

`matplotlib`、`numpy`、`Pillow`；PDF 固定页面重排、软蒙版修复和精确预检需要 `pymupdf`/`fitz`。不依赖 Ghostscript / Inkscape。

## 验证

v4 连续三轮完整本地验收均为 49/49：9 主回归、6 独立复核、23 对抗与负例、7 固定页面专项、4 失败与安全用例。详见 `SKILL.md`（调用与契约）和 `SUBMISSION.md`（设计与实测范围）。
