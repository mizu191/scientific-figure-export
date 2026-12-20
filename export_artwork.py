#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_artwork.py — 按给定规范导出科研图稿并检查实际生成的文件。

调用方式（评测入口契约，静态执行）：
    python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>

要求.json 精确字段（12 个）：
    journal, file_name, format, width_mm, max_height_mm, dpi, color_mode,
    compression, transparency_allowed, fonts, min_line_width_pt, max_file_size_mb

输出（写入 <输出目录>）：
    1) <file_name> 命名的图文件（TIFF / PDF / EPS，单页）
    2) preflight.json（真实文件实测预检报告）
    3) result.json（平台统一约定结果信封，附带写入）

本脚本不依赖 Ghostscript / Inkscape，仅使用 matplotlib / numpy / Pillow /
pymupdf(fitz，可选) / pypdf(可选)。pymupdf 不可用时回退到字节级解析。
"""
import os
import sys
import json
import re
import importlib.util
import traceback

# ---------------------------------------------------------------------------
# matplotlib 环境准备（必须在 import matplotlib 之前设置可写的缓存目录）
# ---------------------------------------------------------------------------
def _setup_matplotlib_env():
    tmp = os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp"
    for cand in (tmp, os.getcwd(), "/tmp"):
        try:
            cfg = os.path.join(cand, "mplconfig_export")
            os.makedirs(cfg, exist_ok=True)
            os.environ["MPLCONFIGDIR"] = cfg
            break
        except Exception:
            continue
    os.environ.setdefault("MPLBACKEND", "Agg")


_setup_matplotlib_env()

import matplotlib
matplotlib.use("Agg", force=True)
import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover
    fitz = None

MM_PER_INCH = 25.4
PT_PER_INCH = 72.0
MB = 1024 * 1024


# ---------------------------------------------------------------------------
# 要求解析
# ---------------------------------------------------------------------------
def load_requirements(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        req = json.load(f)
    return req


# ---------------------------------------------------------------------------
# 作图脚本加载：调用 make_figure() 返回 matplotlib Figure
# ---------------------------------------------------------------------------
def load_figure(script_path):
    spec = importlib.util.spec_from_file_location("_figure_script", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot import plotting script: %s" % script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "make_figure"):
        raise RuntimeError("plotting script must define make_figure()")
    fig = mod.make_figure()
    if fig is None:
        raise RuntimeError("make_figure() returned None")
    # 关闭脚本执行过程中产生的无关图窗，避免多图窗干扰
    try:
        for num in list(plt.get_fignums()):
            other = plt.figure(num)
            if other is not fig:
                plt.close(other)
    except Exception:
        pass
    return fig


# ---------------------------------------------------------------------------
# 图幅配置
# ---------------------------------------------------------------------------
def _effective_aspect(fig):
    w, h = fig.get_size_inches()
    if w <= 0 or h <= 0:
        return 0.75
    return h / w


def configure_figure(fig, req):
    """设置尺寸、dpi，并做线宽与透明度处理，最后收紧排版。"""
    width_mm = float(req.get("width_mm", 89))
    max_height_mm = float(req.get("max_height_mm", 240))
    dpi = float(req.get("dpi", 300))

    aspect = _effective_aspect(fig)
    w_inch = width_mm / MM_PER_INCH
    h_inch = w_inch * aspect
    cap_inch = max_height_mm / MM_PER_INCH
    if h_inch > cap_inch:
        h_inch = cap_inch
    fig.set_size_inches(w_inch, h_inch)
    fig.set_dpi(dpi)

    # 先绘制一次，让刻度线、网格、图例等所有 artist 实例化，后续才能逐项抬升/拼合。
    try:
        fig.canvas.draw()
    except Exception:
        pass

    min_lw = req.get("min_line_width_pt")
    if min_lw is not None:
        try:
            enforce_min_linewidth(fig, float(min_lw))
        except Exception:
            pass

    if not bool(req.get("transparency_allowed", False)):
        try:
            remove_transparency(fig)
        except Exception:
            pass

    _tight_layout(fig)
    return fig


def _tight_layout(fig):
    try:
        if getattr(fig, "get_constrained_layout", lambda: False)():
            return
        fig.tight_layout()
    except Exception:
        try:
            fig.tight_layout(pad=0.4)
        except Exception:
            pass


def enforce_min_linewidth(fig, min_lw):
    """将每条描边线宽抬升到不低于 min_lw（pt）；线宽 <=0 表示无描边，跳过。"""
    for artist in fig.findobj():
        try:
            if isinstance(artist, mpl.lines.Line2D):
                lw = artist.get_linewidth()
                if lw is not None and 0 < lw < min_lw:
                    artist.set_linewidth(min_lw)
                continue
            if hasattr(artist, "get_linewidths"):
                lws = artist.get_linewidths()
                if lws is not None and np.size(lws):
                    arr = np.asarray(lws, dtype=float)
                    m = (arr > 0) & (arr < min_lw)
                    if m.any():
                        arr[m] = min_lw
                        artist.set_linewidths(arr)
                continue
            if hasattr(artist, "get_linewidth"):
                lw = artist.get_linewidth()
                if lw is not None and np.isscalar(lw) and 0 < float(lw) < min_lw:
                    artist.set_linewidth(min_lw)
        except Exception:
            continue
    # 刻度线以 marker 形式渲染，实际线宽由 tick._width / markeredgewidth 决定
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for tick in list(axis.get_major_ticks()) + list(axis.get_minor_ticks()):
                try:
                    w = float(getattr(tick, "_width", 0) or 0)
                    if 0 < w < min_lw:
                        tick._width = min_lw
                        for line in (tick.tick1line, tick.tick2line):
                            line.set_markeredgewidth(min_lw)
                except Exception:
                    continue
    # 兜底：同步 rcParams，使保存阶段可能延迟创建的描边也满足下限
    for key in ("xtick.major.width", "ytick.major.width",
                "xtick.minor.width", "ytick.minor.width",
                "axes.linewidth", "grid.linewidth",
                "lines.linewidth", "patch.linewidth"):
        try:
            if float(mpl.rcParams.get(key, 1.0)) < min_lw:
                mpl.rcParams[key] = min_lw
        except Exception:
            continue


# ---------------------------------------------------------------------------
# 透明度处理：transparency_allowed=false 时，半透明颜色按白底等效拼合
# c_out = alpha*c + (1-alpha)*1.0
# ---------------------------------------------------------------------------
_WHITE = np.array([1.0, 1.0, 1.0])


def _composite_rgba(rgba, alpha=1.0):
    r, g, b, a = (float(v) for v in mpl.colors.to_rgba(rgba))
    a_eff = min(a * alpha, 1.0)
    if a_eff >= 1.0:
        return (r, g, b, 1.0)
    rgb = a_eff * np.array([r, g, b]) + (1.0 - a_eff) * _WHITE
    return (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)


def remove_transparency(fig):
    """把所有半透明外观按白底拼合，使输出不含 alpha / 软蒙版 / 透明对象。"""
    for artist in fig.findobj():
        try:
            alpha = artist.get_alpha()
            alpha = 1.0 if alpha is None else float(alpha)
        except Exception:
            alpha = 1.0
        alpha = min(max(alpha, 0.0), 1.0)

        for getter_n, setter_n in (
            ("get_color", "set_color"),
            ("get_facecolor", "set_facecolor"),
            ("get_edgecolor", "set_edgecolor"),
            ("get_markerfacecolor", "set_markerfacecolor"),
            ("get_markeredgecolor", "set_markeredgecolor"),
        ):
            getter = getattr(artist, getter_n, None)
            setter = getattr(artist, setter_n, None)
            if not (callable(getter) and callable(setter)):
                continue
            try:
                c = getter()
                if c is None:
                    continue
                if isinstance(c, str) and c in ("none", "auto"):
                    continue
                rgba = mpl.colors.to_rgba(c)
                if rgba[3] < 1.0 or alpha < 1.0:
                    setter(_composite_rgba(rgba, alpha))
            except Exception:
                continue

        # 集合类（散点、柱状等）的颜色数组
        for getter_n, setter_n in (("get_facecolors", "set_facecolors"),
                                   ("get_edgecolors", "set_edgecolors")):
            getter = getattr(artist, getter_n, None)
            setter = getattr(artist, setter_n, None)
            if not (callable(getter) and callable(setter)):
                continue
            try:
                c = getter()
                if c is None:
                    continue
                arr = mpl.colors.to_rgba_array(c)
                if alpha < 1.0:
                    arr[:, :3] = alpha * arr[:, :3] + (1.0 - alpha) * _WHITE
                a = arr[:, 3]
                mask = a < 1.0
                if mask.any():
                    arr[mask, :3] = (a[mask, None] * arr[mask, :3]
                                     + (1.0 - a[mask, None]) * _WHITE)
                arr[:, 3] = 1.0
                setter(arr)
            except Exception:
                continue

        try:
            if hasattr(artist, "set_alpha"):
                artist.set_alpha(1.0)
        except Exception:
            pass

    try:
        fig.patch.set_alpha(1.0)
        fig.patch.set_facecolor("white")
    except Exception:
        pass
    for ax in fig.axes:
        try:
            ax.patch.set_alpha(1.0)
            ax.patch.set_facecolor("white")
        except Exception:
            pass
        try:
            leg = ax.get_legend()
            if leg is not None:
                leg.get_frame().set_alpha(1.0)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 文字转曲（fonts == "outline"）：全部文字转成矢量路径，无字体、无可提取文字
# ---------------------------------------------------------------------------
def text_to_outlines(fig):
    from matplotlib.textpath import TextPath
    from matplotlib.patches import PathPatch
    from matplotlib.transforms import Affine2D
    from matplotlib.ticker import NullFormatter

    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
    except Exception:
        renderer = None
    fig_dpi = float(getattr(fig, "dpi", 100))

    def replace(txt, parent):
        s = txt.get_text()
        if not s.strip():
            try:
                txt.set_text("")
            except Exception:
                pass
            return
        try:
            prop = txt.get_fontproperties()
            fs = prop.get_size_in_points()
            rot = txt.get_rotation()
            tp = TextPath((0, 0), s, size=fs, prop=prop)
            if rot:
                tp = tp.transformed(Affine2D().rotate_deg(float(rot)))
            bb = tp.get_extents()
            color = txt.get_color()
            # 关键：路径单位为 pt，先转成英寸，再经 fig.dpi_scale_trans 适配后端
            # （Agg 为 fig.dpi 像素，PDF/EPS 为 72 pt/英寸），避免固定 dpi 缩放。
            if renderer is not None:
                dbb = txt.get_window_extent(renderer)
                if dbb is None or dbb.width <= 0 or dbb.height <= 0:
                    txt.set_text("")
                    return
                trans = (
                    Affine2D().scale(1.0 / PT_PER_INCH)
                    + Affine2D().translate(
                        float(dbb.x0) / fig_dpi - float(bb.x0) / PT_PER_INCH,
                        float(dbb.y0) / fig_dpi - float(bb.y0) / PT_PER_INCH)
                    + fig.dpi_scale_trans
                )
            else:
                xd, yd = txt.get_transform().transform(txt.get_position())
                ha = txt.get_horizontalalignment()
                va = txt.get_verticalalignment()
                dx = dy = 0.0
                if ha == "center":
                    dx = -(bb.x0 + bb.x1) / 2
                elif ha == "right":
                    dx = -bb.x1
                else:
                    dx = -bb.x0
                if va == "center":
                    dy = -(bb.y0 + bb.y1) / 2
                elif va == "top":
                    dy = -bb.y1
                else:
                    dy = -bb.y0
                trans = (
                    Affine2D().translate(dx, dy)
                    + Affine2D().scale(1.0 / PT_PER_INCH)
                    + Affine2D().translate(float(xd) / fig_dpi, float(yd) / fig_dpi)
                    + fig.dpi_scale_trans
                )
            patch = PathPatch(tp, transform=trans, facecolor=color,
                              edgecolor="none", lw=0)
            patch.set_clip_on(False)
            parent.add_artist(patch)
        except Exception:
            pass
        try:
            txt.set_text("")
        except Exception:
            pass

    for ax in list(fig.axes):
        for lbl in (ax.xaxis.label, ax.yaxis.label, ax.title):
            try:
                if lbl.get_text():
                    replace(lbl, ax)
            except Exception:
                continue
        for lbl in list(ax.get_xticklabels()) + list(ax.get_yticklabels()):
            try:
                if lbl.get_text():
                    replace(lbl, ax)
            except Exception:
                continue
        try:
            leg = ax.get_legend()
            if leg is not None:
                for t in leg.get_texts():
                    replace(t, ax)
        except Exception:
            pass
        for t in list(ax.texts):
            replace(t, ax)
        try:
            ax.xaxis.set_major_formatter(NullFormatter())
            ax.yaxis.set_major_formatter(NullFormatter())
            ax.xaxis.set_minor_formatter(NullFormatter())
            ax.yaxis.set_minor_formatter(NullFormatter())
        except Exception:
            pass
    for t in list(fig.texts):
        replace(t, fig)
    return fig


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def _flatten_alpha(img):
    if img.mode != "RGBA":
        return img
    bg = Image.new("RGB", img.size, (255, 255, 255))
    bg.paste(img, mask=img.split()[3])
    return bg


def export_tiff(fig, req, out_path):
    dpi = float(req.get("dpi", 300))
    color_mode = str(req.get("color_mode", "RGB"))
    compression = req.get("compression")
    transparency = bool(req.get("transparency_allowed", False))

    fig.canvas.draw()
    buf = np.asarray(fig.canvas.buffer_rgba())
    img = Image.fromarray(buf, "RGBA")

    if color_mode == "CMYK":
        img = _flatten_alpha(img).convert("CMYK")
    elif color_mode == "Grayscale":
        img = _flatten_alpha(img).convert("L")
    else:  # RGB
        if transparency:
            img = img  # 保留 alpha
        else:
            img = _flatten_alpha(img)

    tiff_comp = "tiff_lzw" if compression == "LZW" else "raw"
    img.save(out_path, format="TIFF", dpi=(dpi, dpi), compression=tiff_comp)


def export_pdf(fig, req, out_path):
    dpi = float(req.get("dpi", 300))
    fonts = req.get("fonts", "embed")
    if fonts == "outline":
        text_to_outlines(fig)
        mpl.rcParams["pdf.fonttype"] = 42  # 已无文字，字体设置不再产生字体对象
    else:
        mpl.rcParams["pdf.fonttype"] = 42  # TrueType 嵌入，可编辑、可提取
    metadata = {"CreationDate": None, "Creator": None, "Producer": None}
    fig.savefig(out_path, format="pdf", dpi=dpi, metadata=metadata)


def export_eps(fig, req, out_path):
    dpi = float(req.get("dpi", 300))
    fonts = req.get("fonts", "embed")
    if fonts == "outline":
        text_to_outlines(fig)
        mpl.rcParams["ps.fonttype"] = 42
    else:
        mpl.rcParams["ps.fonttype"] = 42  # Type42 TrueType 嵌入
    fig.savefig(out_path, format="eps", dpi=dpi)


# ---------------------------------------------------------------------------
# 实测读取
# ---------------------------------------------------------------------------
def _detect_format(path):
    with open(path, "rb") as f:
        head = f.read(16)
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "TIFF"
    if head[:5] == b"%PDF-":
        return "PDF"
    if head[:4] == b"%!PS":
        return "EPS"
    return "unknown"


def _canonical_pil_mode(mode):
    m = mode.upper()
    if m in ("RGB", "RGBA", "RGBX", "P"):
        return "RGB"
    if m == "CMYK":
        return "CMYK"
    if m in ("L", "LA", "I", "I;16", "1"):
        return "Grayscale"
    return "RGB"


def _tiff_compression_name(img):
    try:
        code = img.tag_v2.get(259)
        return {1: "none", 5: "LZW", 8: "deflate", 32773: "packbits"}.get(code, "other")
    except Exception:
        return "unknown"


def _measure_tiff(path, req):
    img = Image.open(path)
    w_px, h_px = img.size
    dpi_info = img.info.get("dpi", (72, 72))
    dpi_x = dpi_info[0] if dpi_info and dpi_info[0] else 72
    dpi_y = dpi_info[1] if dpi_info and dpi_info[1] else 72
    width_mm = w_px / float(dpi_x) * MM_PER_INCH
    height_mm = h_px / float(dpi_y) * MM_PER_INCH
    color_mode = _canonical_pil_mode(img.mode)
    compression = _tiff_compression_name(img)
    transparency = "alpha" if ("A" in img.mode.upper() or img.mode.upper() == "LA") else "none"
    file_size_mb = os.path.getsize(path) / MB
    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "dpi": float(dpi_x),
        "color_mode": color_mode,
        "compression": compression,
        "transparency": transparency,
        "file_size_mb": file_size_mb,
    }


def _measure_pdf(path, req):
    width_mm = height_mm = None
    fonts_measured = None
    min_lw = None
    transparency = "none"
    bitmap_dpi = None
    text_extractable = False

    if fitz is not None:
        try:
            doc = fitz.open(path)
            page = doc[0]
            width_mm = page.rect.width * MM_PER_INCH / PT_PER_INCH
            height_mm = page.rect.height * MM_PER_INCH / PT_PER_INCH
            fonts_list = page.get_fonts()
            if not fonts_list:
                fonts_measured = "none"
            else:
                types = [str(f[2]) for f in fonts_list]
                if any("Type3" in t for t in types):
                    fonts_measured = "Type3"
                else:
                    ext = fonts_list[0][1] if fonts_list[0][1] else "embedded"
                    fonts_measured = "TrueType" if ext in ("ttf", "ttc", "otf") else ext
            text = page.get_text().strip()
            text_extractable = bool(text)
            widths = [d.get("width", 0) or 0 for d in page.get_drawings() if (d.get("width") or 0) > 0]
            min_lw = min(widths) if widths else None
            for d in page.get_drawings():
                fo = d.get("fill_opacity")
                so = d.get("stroke_opacity")
                if (fo is not None and fo < 1.0) or (so is not None and so < 1.0):
                    transparency = "present"
                    break
            try:
                imgs = page.get_images(full=True)
                if imgs:
                    best = None
                    for im in imgs:
                        xref = im[0]
                        iw, ih = im[2], im[3]
                        for r in page.get_image_rects(xref):
                            if r.width > 0 and r.height > 0:
                                d = min(iw / (r.width / PT_PER_INCH),
                                        ih / (r.height / PT_PER_INCH))
                                best = d if best is None else min(best, d)
                    bitmap_dpi = best
            except Exception:
                bitmap_dpi = None
            doc.close()
        except Exception:
            pass

    if width_mm is None:
        # 字节级回退：解析 MediaBox
        raw = open(path, "rb").read()
        m = re.search(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", raw)
        if m:
            x0, y0, x1, y1 = map(float, m.groups())
            width_mm = (x1 - x0) * MM_PER_INCH / PT_PER_INCH
            height_mm = (y1 - y0) * MM_PER_INCH / PT_PER_INCH

    file_size_mb = os.path.getsize(path) / MB
    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "fonts_measured": fonts_measured,
        "min_lw": min_lw,
        "transparency": transparency,
        "bitmap_dpi": bitmap_dpi,
        "text_extractable": text_extractable,
        "file_size_mb": file_size_mb,
    }


def _measure_eps(path, req):
    raw = open(path, "rb").read()
    try:
        txt = raw.decode("latin-1")
    except Exception:
        txt = raw.decode("utf-8", "replace")

    width_mm = height_mm = None
    m = re.search(r"%%BoundingBox:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", txt)
    if m:
        x0, y0, x1, y1 = map(float, m.groups())
        width_mm = (x1 - x0) * MM_PER_INCH / PT_PER_INCH
        height_mm = (y1 - y0) * MM_PER_INCH / PT_PER_INCH

    # 字体：嵌入 TrueType(Type42) / Type3 / 无
    if re.search(r"/FontType\s+42|FontType 42|TrueType", txt):
        fonts_measured = "TrueType"
    elif re.search(r"/FontType\s+3|FontType 3", txt):
        fonts_measured = "Type3"
    elif re.search(r"/FontType|findfont|/FontName|FontFile", txt):
        fonts_measured = "embedded"
    else:
        fonts_measured = "none"

    # 文字是否以文字形式存在（可提取）：(string) show 或 /glyphname glyphshow
    text_extractable = bool(re.search(r"\([^)]{1,}\)\s+show|glyphshow", txt))

    # 最小线宽：解析 setlinewidth
    lws = [float(v) for v in re.findall(r"([\d.]+)\s+setlinewidth", txt)]
    min_lw = min(lws) if lws else None

    file_size_mb = os.path.getsize(path) / MB
    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "fonts_measured": fonts_measured,
        "min_lw": min_lw,
        "transparency": "none",
        "text_extractable": text_extractable,
        "file_size_mb": file_size_mb,
    }


def _fmt_num(v, nd=2):
    if v is None:
        return None
    try:
        return round(float(v), nd)
    except Exception:
        return v


# ---------------------------------------------------------------------------
# 预检报告构建（严格对齐评测契约的 checks 键名）
# ---------------------------------------------------------------------------
def build_preflight(path, req):
    fmt = str(req.get("format", "")).upper()
    detected = _detect_format(path)
    checks = {}

    checks["format"] = {
        "required": fmt,
        "measured": detected,
        "pass": detected == fmt,
    }

    if fmt == "TIFF":
        m = _measure_tiff(path, req)
        width_mm = _fmt_num(m["width_mm"])
        height_mm = _fmt_num(m["height_mm"])
        checks["width_mm"] = {
            "required": req.get("width_mm"),
            "measured": width_mm,
            "pass": (width_mm is not None and
                     abs(width_mm - float(req.get("width_mm", 0))) <= 0.5),
        }
        checks["height_mm"] = {
            "required": "<= %s" % req.get("max_height_mm"),
            "measured": height_mm,
            "pass": (height_mm is not None and
                     height_mm <= float(req.get("max_height_mm", 0)) + 1e-6),
        }
        checks["dpi"] = {
            "required": req.get("dpi"),
            "measured": _fmt_num(m["dpi"]),
            "pass": (m["dpi"] is not None and
                     abs(float(m["dpi"]) - float(req.get("dpi", 300))) <= 1.0),
        }
        checks["color_mode"] = {
            "required": req.get("color_mode"),
            "measured": m["color_mode"],
            "pass": m["color_mode"] == req.get("color_mode"),
        }
        if req.get("compression") == "LZW":
            checks["compression"] = {
                "required": "LZW",
                "measured": m["compression"],
                "pass": m["compression"] == "LZW",
            }
        checks["file_size_mb"] = {
            "required": "<= %s" % req.get("max_file_size_mb"),
            "measured": _fmt_num(m["file_size_mb"], 3),
            "pass": m["file_size_mb"] <= float(req.get("max_file_size_mb", 1e9)) + 1e-9,
        }
        if not bool(req.get("transparency_allowed", False)):
            checks["transparency"] = {
                "required": "none",
                "measured": m["transparency"],
                "pass": m["transparency"] == "none",
            }

    elif fmt in ("PDF", "EPS"):
        m = _measure_pdf(path, req) if fmt == "PDF" else _measure_eps(path, req)
        width_mm = _fmt_num(m["width_mm"])
        height_mm = _fmt_num(m["height_mm"])
        checks["width_mm"] = {
            "required": req.get("width_mm"),
            "measured": width_mm,
            "pass": (width_mm is not None and
                     abs(width_mm - float(req.get("width_mm", 0))) <= 0.5),
        }
        checks["height_mm"] = {
            "required": "<= %s" % req.get("max_height_mm"),
            "measured": height_mm,
            "pass": (height_mm is not None and
                     height_mm <= float(req.get("max_height_mm", 0)) + 1e-6),
        }

        req_fonts = req.get("fonts", "embed")
        fm = m.get("fonts_measured")
        if req_fonts == "outline":
            checks["fonts"] = {
                "required": "outline",
                "measured": fm,
                "pass": (fm == "none" and not m.get("text_extractable")),
            }
        else:  # embed
            if fmt == "EPS":
                # EPS 用 Type42(glyphshow) 嵌入可编辑 TrueType，文字以字形形式存在
                font_ok = (fm is not None and fm not in ("none", "Type3")
                           and m.get("text_extractable"))
            else:
                font_ok = (fm is not None and fm not in ("none", "Type3")
                           and m.get("text_extractable"))
            checks["fonts"] = {
                "required": "embed",
                "measured": fm,
                "pass": bool(font_ok),
            }

        min_req = req.get("min_line_width_pt")
        if min_req is not None:
            checks["min_line_width_pt"] = {
                "required": ">= %s" % min_req,
                "measured": _fmt_num(m.get("min_lw"), 3),
                "pass": (m.get("min_lw") is not None and
                         float(m.get("min_lw")) >= float(min_req) - 1e-9),
            }

        checks["file_size_mb"] = {
            "required": "<= %s" % req.get("max_file_size_mb"),
            "measured": _fmt_num(m["file_size_mb"], 3),
            "pass": m["file_size_mb"] <= float(req.get("max_file_size_mb", 1e9)) + 1e-9,
        }

        if fmt == "PDF" and m.get("bitmap_dpi") is not None:
            checks["dpi"] = {
                "required": req.get("dpi"),
                "measured": _fmt_num(m["bitmap_dpi"]),
                "pass": float(m["bitmap_dpi"]) >= float(req.get("dpi", 300)) - 1.0,
            }

        if not bool(req.get("transparency_allowed", False)):
            checks["transparency"] = {
                "required": "none",
                "measured": m.get("transparency", "none"),
                "pass": m.get("transparency", "none") == "none",
            }

    all_pass = all(c.get("pass", False) for c in checks.values())
    return {"file": req.get("file_name"), "checks": checks, "all_pass": bool(all_pass)}


# ---------------------------------------------------------------------------
# 结果信封
# ---------------------------------------------------------------------------
def build_result(req, preflight, out_files):
    return {
        "challenge_id": "challenge-aa714625",
        "status": "success" if preflight.get("all_pass") else "failed",
        "success": bool(preflight.get("all_pass")),
        "all_pass": bool(preflight.get("all_pass")),
        "file": req.get("file_name"),
        "format": str(req.get("format", "")).upper(),
        "preflight_file": "preflight.json",
        "outputs": [os.path.basename(f) for f in out_files],
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main(argv):
    if len(argv) < 3:
        sys.stderr.write("usage: export_artwork.py <要求.json> <作图脚本.py> <输出目录>\n")
        return 2

    req_path, script_path, out_dir = argv[0], argv[1], argv[2]
    os.makedirs(out_dir, exist_ok=True)

    req = load_requirements(req_path)
    fig = load_figure(script_path)
    configure_figure(fig, req)

    fmt = str(req.get("format", "")).upper()
    file_name = req.get("file_name") or ("out." + fmt.lower())
    out_path = os.path.join(out_dir, file_name)

    if fmt == "TIFF":
        export_tiff(fig, req, out_path)
    elif fmt == "PDF":
        export_pdf(fig, req, out_path)
    elif fmt == "EPS":
        export_eps(fig, req, out_path)
    else:
        sys.stderr.write("unsupported format: %s\n" % fmt)
        return 3

    plt.close(fig)

    preflight = build_preflight(out_path, req)
    with open(os.path.join(out_dir, "preflight.json"), "w", encoding="utf-8") as f:
        json.dump(preflight, f, ensure_ascii=False, indent=2)

    result = build_result(req, preflight, [out_path])
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(json.dumps({"file": file_name, "all_pass": preflight.get("all_pass")},
                     ensure_ascii=False))
    return 0 if preflight.get("all_pass") else 1


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception as e:
        traceback.print_exc()
        code = 4
    sys.exit(code)
