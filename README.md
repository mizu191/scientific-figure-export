# scientific-figure-export

一个可复用的 Agent Skill：按技术要求 JSON 把 matplotlib 图稿导出为 TIFF / PDF /
EPS，并回读真实文件做预检，产出 `preflight.json` 与 `result.json`。

## 文件

- `SKILL.md` — Skill 入口（含 `name` / `description` YAML frontmatter）。
- `export_artwork.py` — 唯一的运行时脚本。
- `SUBMISSION.md` — 提交说明（好任务 / 好作品 / 好效果）。

## 调用

```bash
python3 export_artwork.py <requirements.json> <plotting_script.py> <output_dir>
```

- `requirements.json`：目标文件名、格式、物理尺寸、分辨率、颜色模式、压缩、
  字体、透明度、线宽、文件大小上限（字段名大小写/标点不敏感，兼容常见同义词）。
- `plotting_script.py`：定义 `make_figure()`，返回 matplotlib `Figure`（`(fig, ax)`
  或 pyplot 状态图也兼容）。
- `output_dir`：写入图文件、`preflight.json`、`result.json`（不存在则自动创建）。

脚本在缺少参数时会按内容自动发现输入（`/input`、当前目录、`/app` 等），并在
未指定输出目录时优先使用 `/app/output`。

## 示例

```bash
# requirements.json
{
  "file_name": "fig.tiff",
  "format": "TIFF",
  "width": 5.0, "height": 4.0, "unit": "inch",
  "dpi": 300,
  "color_mode": "RGB",
  "compression": "lzw",
  "font_family": "DejaVu Sans",
  "transparent": false,
  "line_width": 0.5,
  "max_size": 20000000
}

# plotting_script.py
def make_figure():
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    ax.plot([0, 1, 2], [0, 1, 4])
    return fig
```

```bash
python3 export_artwork.py requirements.json plotting_script.py /app/output
# 产出: /app/output/fig.tiff, /app/output/preflight.json, /app/output/result.json
```

## 环境依赖

Python 3.8+，`matplotlib`、`numpy`、`Pillow`（标准科学绘图环境默认具备）。脚本
会自动把 `MPLCONFIGDIR` 指到可写临时目录，避免只读 HOME 下字体缓存失败。

## 说明

`preflight.json` 中每个检查项含 `required` / `measured` / `pass`，顶层 `all_pass`
汇总；`measured` 全部来自对实际写入文件的回读，无法测量的项记为 `null`，不臆造。
