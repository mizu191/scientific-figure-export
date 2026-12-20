# Scientific Figure Export & Preflight

按给定规范导出 matplotlib 科研图稿（TIFF / PDF / EPS），并回读真实文件做预检。

## 调用

```bash
python3 -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

- `<要求.json>`：12 字段要求（见 `SKILL.md`）。
- `<作图脚本.py>`：定义 `make_figure()` 并返回 `matplotlib.figure.Figure`。
- `<输出目录>`：写出 `file_name` 图文件、`preflight.json`、`result.json`。

退出码：0 = 全部检查通过；1 = 存在未通过项（预检报告仍如实写出）；4 = 输入或执行异常（尽量留下结构化失败报告）。`file_name` 仅接受单个安全文件名，不允许目录穿越。

## 依赖

`matplotlib`、`numpy`、`Pillow`（必装）；`pymupdf`/`fitz`（强烈建议，用于 PDF 精确测量；
缺失时回退字节级解析）。不依赖 Ghostscript / Inkscape。

## 示例

```bash
python3 -X utf8 export_artwork.py tests/req_tiff_rgb.json tests/fig_example.py out/
```

详见 `SKILL.md`（字段与预检契约）与 `SUBMISSION.md`（设计与验证）。
