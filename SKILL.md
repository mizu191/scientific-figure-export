---
name: scientific-figure-export
description: >-
  Export a matplotlib figure to TIFF / PDF / EPS exactly according to a
  requirements JSON (file name, physical size, DPI, color mode, compression,
  font embedding, transparency, minimum line width, file size limit) and run a
  real-file preflight check that writes preflight.json and result.json. Use
  when a task provides a requirements JSON plus a plotting script with
  make_figure() and asks to export and verify a scientific figure. NOT for
  creating new figures, data analysis, or non-matplotlib formats.
---

# Scientific Figure Export & Preflight

This skill ships one deterministic runner, `export_artwork.py`, which lives in
the **same directory as this SKILL.md**. It does three things in order:

1. reads the requirements JSON and normalizes every field;
2. imports the plotting script, calls `make_figure()`, configures the figure
   (size, DPI, font, minimum line width, transparency), and exports TIFF / PDF
   / EPS;
3. reads the written file back and writes a truthful `preflight.json` and a
   `result.json`.

## 立刻执行（do not explore, do not re-implement）

In the evaluation, run the shipped script directly. Do **not** read the script
and rewrite it, do not re-implement the export logic, do not edit the plotting
script. Execute exactly once:

```bash
python3 <SKILL_DIR>/export_artwork.py <requirements.json> <plotting_script.py> <output_dir>
```

`<SKILL_DIR>` is the directory containing this `SKILL.md`. The script accepts
the three arguments in exactly this order, as required by the challenge:

- `requirements.json` — the technical-requirements config;
- `plotting_script.py` — a Python file defining `make_figure()` that returns a
  matplotlib `Figure`;
- `output_dir` — where the figure, `preflight.json` and `result.json` are
  written (the script creates it if needed).

**Completion = the command exits with code 0 and `result.json` exists in
`<output_dir>`.** The script also copies `result.json`, `preflight.json` and the
figure into the parent of `<output_dir>` so both `/app/output/*` and `/app/*`
layouts are covered. Exit code 0 plus a `result.json` is the only acceptance
signal; do not invent extra files.

## Locating the inputs

If the task already gives explicit paths for the two inputs, use them. If not,
locate them in this order:

1. `/input/` (or any file the task points to);
2. the current working directory;
3. `/app/`, `/app/submission/`, `/app/input/`;
4. any subdirectory.

Recognise them by content, not by filename:

- the **requirements JSON** is a JSON object with keys such as `file_name`,
  `filename`, `format`, `width`, `height`, `dpi`, `resolution`, `color_mode`,
  `compression`, `figure_size` (any spelling/case);
- the **plotting script** is a `.py` file whose source contains
  `def make_figure(`.

If the script is called with no arguments at all, it performs this discovery
automatically. So a safe minimal invocation is simply:

```bash
python3 <SKILL_DIR>/export_artwork.py
```

## Choosing the output directory

- If the task or the environment states an output location, pass it.
- Otherwise use `/app/output` (create it if needed).
- If `/app` is not writable, fall back to `./output`.

The script always writes the figure (named exactly by the `file_name` field),
`preflight.json`, and `result.json` into `<output_dir>`.

## Requirements schema the script accepts

All field names are matched case- and punctuation-insensitively, and the script
accepts many synonyms. The canonical fields are:

| Concern | Canonical field | Accepted spellings / notes |
| --- | --- | --- |
| file name | `file_name` | `filename`, `file`, `output_file`; extension chooses format when `format` is absent |
| format | `format` | `fmt`, `file_format`, `output_format`; TIFF / PDF / EPS |
| size | `width`, `height` | `w`/`h`, `figure_size`, `figsize`, `size`, `dimensions` (list or dict) |
| unit | `unit` | `inch`/`in`, `cm`, `mm`, `pt`, `px`; defaults to `inch` |
| resolution | `dpi` | `resolution`, `res`; raster (TIFF) only; defaults to 300 |
| color mode | `color_mode` | `colorspace`, `color_space`, `mode`; RGB / CMYK / Grayscale |
| compression | `compression` | `compress`, `compression_type`; TIFF only: none/lzw/deflate/packbits/jpeg/group4 |
| font family | `font_family` | `font`, `font_name`, `typeface` |
| font embedding | `embed_fonts` | `font_embed`; PDF/EPS only, defaults to true |
| transparency | `transparent` | `transparency`, `transparent_background`; TIFF alpha or PDF background |
| line width | `line_width` | `linewidth`, `min_line_width`, `stroke_width`; minimum, in points |
| file size limit | `max_size` | `max_file_size`, `file_size_limit`, `max_bytes`; in bytes |

## What the preflight measures (all read back from the file)

`preflight.json` contains, per check, `required`, `measured` and `pass`, plus a
top-level `all_pass`. Every `measured` value is read from the actual written
file, never copied from the requirements:

- format — magic bytes;
- physical size — TIFF pixel count ÷ dpi; PDF `MediaBox`; EPS `BoundingBox`
  (converted from points to inches);
- resolution — TIFF dpi tags;
- color mode — Pillow mode (TIFF) or the PDF/EPS color operators;
- compression — TIFF tag 259;
- font embedding — PDF `FontFile*` / EPS `FontType 42`;
- transparency — TIFF alpha channel / presence of the PDF opaque background;
- minimum line width — PDF `w` / EPS `setlinewidth` operators;
- file size — bytes on disk;
- readability and content completeness — the file parses/renders and the
  content is not clipped at the canvas edge.

A metric that cannot be measured is reported as `null` with `pass: null`, never
fabricated.

## Limitations (reported honestly, never claimed away)

- EPS (PostScript) has no native transparency; a transparent request is
  reported as not achievable rather than faked.
- For PDF/EPS CMYK or Grayscale output the script post-processes the colour
  operators; if that post-processing cannot be verified the file falls back to
  the valid RGB original and the color-mode check reports the mismatch.
- For raster output the minimum line width is reported from the configured
  figure (points), not re-measured pixel-by-pixel.
- The skill does not create figures, re-design scientific content, or convert
  arbitrary non-matplotlib files.
