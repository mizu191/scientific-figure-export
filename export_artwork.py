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
import copy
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
    if not isinstance(req, dict):
        raise ValueError("requirements must be a JSON object")
    fields = ("journal", "file_name", "format", "width_mm", "max_height_mm",
              "dpi", "color_mode", "compression", "transparency_allowed",
              "fonts", "min_line_width_pt", "max_file_size_mb")
    missing = [key for key in fields if key not in req]
    if missing:
        raise ValueError("missing requirement fields: %s" % ", ".join(missing))
    file_name = req["file_name"]
    if (not isinstance(file_name, str) or not file_name.strip()
            or file_name in (".", "..") or os.path.isabs(file_name)
            or "/" in file_name or "\\" in file_name or "\x00" in file_name):
        raise ValueError("file_name must be a single safe filename")
    fmt = str(req["format"]).upper()
    if fmt not in ("TIFF", "PDF", "EPS"):
        raise ValueError("unsupported format: %s" % fmt)
    for key in ("width_mm", "max_height_mm", "dpi", "max_file_size_mb"):
        value = float(req[key])
        if not np.isfinite(value) or value <= 0:
            raise ValueError("%s must be finite and positive" % key)
    if req["min_line_width_pt"] is not None:
        value = float(req["min_line_width_pt"])
        if not np.isfinite(value) or value < 0:
            raise ValueError("min_line_width_pt must be finite and nonnegative")
    if not isinstance(req["transparency_allowed"], bool):
        raise ValueError("transparency_allowed must be boolean")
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
    # make_figure() 也可直接返回 Figure()，此时 canvas 不一定支持 Agg 缓冲。
    # 在配置和导出前显式接上 Agg 画布，保证 draw()/buffer_rgba() 可用。
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        if not isinstance(fig.canvas, FigureCanvasAgg):
            FigureCanvasAgg(fig)
    except Exception:
        pass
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
    # EPS 的整数 %%BoundingBox 会向上取整；高度贴近上限时预留 1.1pt，
    # 避免标准 BoundingBox 比 max_height_mm 多出不足 1pt 而被判超限。
    if str(req.get("format", "")).upper() == "EPS" and h_inch >= cap_inch:
        h_inch = max(0.1, cap_inch - 1.1 / PT_PER_INCH)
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
        remove_transparency(fig)

    if str(req.get("format", "")).upper() in ("PDF", "EPS"):
        preserve_vector_artists(fig)

    _tight_layout(fig)
    return fig


def _all_artists(fig):
    """包含 Annotation.arrow_patch 和 Text.bbox_patch 等非常规子艺术家。"""
    artists = list(fig.findobj())
    for txt in list(fig.findobj(mpl.text.Text)):
        try:
            artists.append(txt.get_bbox_patch())
        except Exception:
            pass
        try:
            artists.append(getattr(txt, "arrow_patch", None))
        except Exception:
            pass
    seen = set()
    for artist in artists:
        if artist is None or id(artist) in seen:
            continue
        seen.add(id(artist))
        yield artist


def preserve_vector_artists(fig):
    """PDF/EPS 中矢量内容不得栅格化；保留真正的 AxesImage 位图。"""
    from matplotlib.image import AxesImage
    for artist in _all_artists(fig):
        if isinstance(artist, AxesImage):
            continue
        try:
            if hasattr(artist, "set_rasterized"):
                artist.set_rasterized(False)
        except Exception:
            continue
    try:
        if "path.rasterize" in mpl.rcParams:
            mpl.rcParams["path.rasterize"] = False
    except Exception:
        pass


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
    for artist in _all_artists(fig):
        try:
            if isinstance(artist, mpl.lines.Line2D):
                lw = artist.get_linewidth()
                if lw is not None and 0 < lw < min_lw:
                    artist.set_linewidth(min_lw)
                # 数据点标记、误差棒端帽也以 marker 描边，线宽独立于此前的 linewidth。
                try:
                    mw = artist.get_markeredgewidth()
                    if mw is not None and 0 < float(mw) < min_lw:
                        artist.set_markeredgewidth(min_lw)
                except Exception:
                    pass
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
                "axes.linewidth", "grid.linewidth", "hatch.linewidth",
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


def _image_unit_float(arr):
    a = np.ma.asarray(arr)
    if np.issubdtype(a.dtype, np.integer):
        scale = float(np.iinfo(a.dtype).max)
        return a.astype(float) / scale
    return a.astype(float)


def _flatten_image_artist(artist):
    """把 AxesImage/FigureImage 的像素 alpha 与 artist alpha 按白底拼合。"""
    arr = artist.get_array()
    if arr is None:
        artist.set_alpha(1.0)
        return
    artist_alpha = artist.get_alpha()
    artist_alpha = 1.0 if artist_alpha is None else float(artist_alpha)
    artist_alpha = min(max(artist_alpha, 0.0), 1.0)
    arr = np.ma.asarray(arr)

    if arr.ndim == 3 and arr.shape[-1] in (3, 4):
        data = _image_unit_float(arr)
        rgb = np.ma.filled(data[..., :3], 0.0)
        if data.shape[-1] == 4:
            alpha = np.ma.filled(data[..., 3], 0.0) * artist_alpha
        else:
            alpha = np.full(rgb.shape[:2], artist_alpha, dtype=float)
        if data.shape[-1] == 4 or artist_alpha < 1.0:
            out = alpha[..., None] * rgb + (1.0 - alpha[..., None]) * _WHITE
            artist.set_data(np.clip(out, 0.0, 1.0))
        artist.set_alpha(1.0)
        return

    # 标量数组经 cmap/norm 也可能带 alpha（含 masked/bad 值）。
    if arr.ndim == 2:
        rgba = np.ma.asarray(artist.cmap(artist.norm(arr)))
        rgba = np.ma.filled(rgba, 0.0)
        if artist_alpha < 1.0 or np.any(rgba[..., 3] < 1.0):
            alpha = rgba[..., 3] * artist_alpha
            out = alpha[..., None] * rgba[..., :3] + (1.0 - alpha[..., None]) * _WHITE
            artist.set_data(np.clip(out, 0.0, 1.0))
    artist.set_alpha(1.0)


def _make_patch_opaque(patch):
    try:
        alpha = patch.get_alpha()
        alpha = 1.0 if alpha is None else float(alpha)
        rgba = mpl.colors.to_rgba(patch.get_facecolor())
        patch.set_facecolor(_composite_rgba(rgba, alpha))
        patch.set_alpha(1.0)
    except Exception:
        pass


def remove_transparency(fig):
    """把所有半透明外观按白底拼合，使输出不含 alpha / 软蒙版 / 透明对象。"""
    from matplotlib.image import AxesImage, FigureImage
    for artist in _all_artists(fig):
        if isinstance(artist, (AxesImage, FigureImage)):
            try:
                _flatten_image_artist(artist)
            except Exception:
                # 无法确认的图像不应悄悄按不透明通过。
                raise RuntimeError("failed to composite image transparency")
            continue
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
                if arr.size == 0:
                    continue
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

    # 只拼合真正透明的背景；不透明的黑底/彩底必须原样保留。
    _make_patch_opaque(fig.patch)
    for ax in fig.axes:
        _make_patch_opaque(ax.patch)
        try:
            leg = ax.get_legend()
            if leg is not None:
                _make_patch_opaque(leg.get_frame())
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 文字转曲（fonts == "outline"）：全部文字转成矢量路径，无字体、无可提取文字
# ---------------------------------------------------------------------------
def text_to_outlines(fig):
    from matplotlib.path import Path
    from matplotlib.textpath import TextPath
    from matplotlib.patches import PathPatch
    from matplotlib.transforms import Affine2D, Bbox
    from matplotlib.ticker import NullFormatter

    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
    except Exception:
        renderer = None
    fig_dpi = float(getattr(fig, "dpi", 100))
    failures = []
    failure_details = []
    visited = set()
    offset_axes = {}
    text_parents = {}
    text_containers = {}
    tick_label_ids = set()
    drawable_tick_label_ids = set()
    legends = []

    def remember(txt, parent, container=None):
        text_parents[id(txt)] = parent
        if container is not None:
            text_containers[id(txt)] = container

    for ax in fig.axes:
        axis_texts = [ax.xaxis.label, ax.yaxis.label, ax.title,
                      getattr(ax, "_left_title", ax.title),
                      getattr(ax, "_right_title", ax.title),
                      ax.xaxis.get_offset_text(), ax.yaxis.get_offset_text()]
        axis_texts += list(ax.get_xticklabels()) + list(ax.get_yticklabels())
        for txt in axis_texts:
            remember(txt, ax)
        for txt in list(ax.texts):
            remember(txt, ax, txt if isinstance(txt, mpl.text.Annotation) else None)
        for axis in (ax.xaxis, ax.yaxis):
            offset_axes[id(axis.get_offset_text())] = axis.get_offset_text()
            try:
                drawable_ticks = set(axis._update_ticks())
            except Exception:
                drawable_ticks = set(axis.get_major_ticks() + axis.get_minor_ticks())
            for tick in list(axis.get_major_ticks()) + list(axis.get_minor_ticks()):
                for label in (tick.label1, tick.label2):
                    tick_label_ids.add(id(label))
                    if tick in drawable_ticks and tick.get_visible() and label.get_visible():
                        drawable_tick_label_ids.add(id(label))
        for table in getattr(ax, "tables", []):
            try:
                for cell in table.get_celld().values():
                    remember(cell.get_text(), ax, table)
            except Exception:
                continue
        leg = ax.get_legend()
        if leg is not None:
            legends.append(leg)
    for txt in fig.texts:
        remember(txt, fig)
    for leg in list(getattr(fig, "legends", [])):
        legends.append(leg)
    for leg in legends:
        parent = getattr(leg, "axes", None) or fig
        try:
            for txt in list(leg.get_texts()) + [leg.get_title()]:
                remember(txt, parent, leg)
        except Exception:
            continue

    # 清空图例文字会触发 OffsetBox 重新排版。缓存原布局，并按目标后端 dpi 缩放。
    if renderer is not None:
        base_pixel_per_pt = float(renderer.points_to_pixels(1.0))
        for leg in legends:
            try:
                box = leg._legend_box
                bbox, offsets = box._get_bbox_and_child_offsets(renderer)
                # 同时固定 loc="best" 等自动/固定定位算出的锚点。
                anchor_offset = box.get_offset(bbox, renderer)
                bbox_values = np.asarray(bbox, dtype=float).reshape(2, 2).copy()
                offset_values = [(float(x), float(y)) for x, y in offsets]
                anchor_values = (float(anchor_offset[0]), float(anchor_offset[1]))

                def frozen_layout(render, bv=bbox_values, ov=offset_values,
                                  base=base_pixel_per_pt):
                    scale = float(render.points_to_pixels(1.0)) / base
                    return (Bbox(bv * scale),
                            [(x * scale, y * scale) for x, y in ov])

                def frozen_anchor(width, height, xdescent, ydescent, render,
                                  av=anchor_values, base=base_pixel_per_pt):
                    scale = float(render.points_to_pixels(1.0)) / base
                    return av[0] * scale, av[1] * scale

                box._get_bbox_and_child_offsets = frozen_layout
                box.set_offset(frozen_anchor)
            except Exception:
                continue

    def build_path(txt, s, fs, prop):
        lines = s.split("\n")
        if len(lines) == 1:
            tp = TextPath((0, 0), s, size=fs, prop=prop)
        else:
            entries = []
            for line in lines:
                if not line:
                    entries.append(None)
                    continue
                p = TextPath((0, 0), line, size=fs, prop=prop)
                entries.append((p, p.get_extents()))
            widths = [e.width for item in entries if item is not None
                      for e in [item[1]]]
            if not widths:
                raise RuntimeError("empty multiline path")
            max_width = max(widths)
            get_multialign = getattr(txt, "_get_multialignment", None)
            align = (get_multialign() if callable(get_multialign)
                     else txt.get_horizontalalignment())
            paths = []
            line_spacing = txt.get_linespacing()
            spacing = fs * (1.2 if line_spacing == "normal" else float(line_spacing))
            for i, item in enumerate(entries):
                if item is None:
                    continue
                p, ext = item
                if align == "center":
                    dx = (max_width - ext.width) / 2.0 - ext.x0
                elif align == "right":
                    dx = max_width - ext.x1
                else:
                    dx = -ext.x0
                dy = -(len(lines) - 1 - i) * spacing
                paths.append(p.transformed(Affine2D().translate(dx, dy)))
            tp = Path.make_compound_path(*paths)
        rot = txt.get_rotation()
        if rot:
            tp = tp.transformed(Affine2D().rotate_deg(float(rot)))
        return tp

    def copy_text_bbox(txt, parent, zorder):
        if renderer is None:
            return
        txt.update_bbox_position_size(renderer)
        bp = txt.get_bbox_patch()
        if bp is None:
            return
        display_path = bp.get_transform().transform_path(bp.get_path())
        path_pt = display_path.transformed(
            Affine2D().scale(PT_PER_INCH / fig_dpi))
        patch = PathPatch(
            path_pt, transform=Affine2D().scale(1.0 / PT_PER_INCH) + fig.dpi_scale_trans,
            facecolor=bp.get_facecolor(), edgecolor=bp.get_edgecolor(),
            lw=bp.get_linewidth(), linestyle=bp.get_linestyle())
        patch.set_alpha(bp.get_alpha())
        patch.set_visible(bp.get_visible())
        patch.set_zorder(zorder - 0.01)
        patch.set_clip_on(bp.get_clip_on())
        if bp.get_clip_path() is not None:
            patch.set_clip_path(bp.get_clip_path())
        try:
            patch.set_capstyle(bp.get_capstyle())
            patch.set_joinstyle(bp.get_joinstyle())
            patch.set_antialiased(bp.get_antialiased())
            patch.set_snap(bp.get_snap())
        except Exception:
            pass
        patch.set_rasterized(False)
        parent.add_artist(patch)

    def replace(txt):
        if id(txt) in visited:
            return
        visited.add(id(txt))
        s = txt.get_text()
        if not s.strip():
            return
        if id(txt) in tick_label_ids and id(txt) not in drawable_tick_label_ids:
            return
        try:
            if isinstance(txt, mpl.text.Annotation) and renderer is not None:
                txt.update_positions(renderer)
                txt.update_bbox_position_size(renderer)
                arrow = getattr(txt, "arrow_patch", None)
                if arrow is not None:
                    for attr in ("patchA", "patchB"):
                        patch_ref = getattr(arrow, attr, None)
                        if patch_ref is not None:
                            setattr(arrow, attr, copy.copy(patch_ref))
            prop = txt.get_fontproperties()
            fs = prop.get_size_in_points()
            layout_used = False
            if renderer is not None:
                try:
                    # 与 Text.draw 使用同一布局：info 给出每行相对锚点的显示坐标。
                    _, info, _ = txt._get_layout(renderer)
                    x, y = txt.get_position()
                    x = float(txt.convert_xunits(x))
                    y = float(txt.convert_yunits(y))
                    posx, posy = txt.get_transform().transform((x, y))
                    rot = txt.get_rotation()
                    paths = []
                    for line, _, (ox, oy) in info:
                        if not line:
                            continue
                        p = TextPath((0, 0), line, size=fs, prop=prop)
                        if rot:
                            p = p.transformed(Affine2D().rotate_deg(float(rot)))
                        dx = (float(posx) + float(ox)) * PT_PER_INCH / fig_dpi
                        dy = (float(posy) + float(oy)) * PT_PER_INCH / fig_dpi
                        paths.append(p.transformed(Affine2D().translate(dx, dy)))
                    if not paths:
                        raise RuntimeError("empty layout paths")
                    tp = Path.make_compound_path(*paths)
                    trans = Affine2D().scale(1.0 / PT_PER_INCH) + fig.dpi_scale_trans
                    layout_used = True
                except Exception:
                    layout_used = False
            if not layout_used:
                tp = build_path(txt, s, fs, prop)
                bb = tp.get_extents()
                if tp.vertices.size == 0:
                    raise RuntimeError("empty outline path")
                if renderer is not None:
                    dbb = txt.get_window_extent(renderer)
                    if dbb is None or dbb.width <= 0 or dbb.height <= 0:
                        raise RuntimeError("empty text window extent")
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
            color = txt.get_color()
            # 避免 edgecolor="none" 在 PDF 中引入 /CA 0 图形状态。
            patch = PathPatch(tp, transform=trans, facecolor=color,
                              edgecolor=color, lw=0)
            # Text 的 clip_on=True 不会像 PathPatch 一样自动裁到 Axes.patch；
            # 直接复制会删掉标题和刻度。仅保留显式设置的 clip_path。
            patch.set_clip_on(False)
            if txt.get_clip_path() is not None:
                patch.set_clip_path(txt.get_clip_path())
                patch.set_clip_on(True)
            container = text_containers.get(id(txt))
            zorder = (float(container.get_zorder()) + 0.1 if container is not None
                      else txt.get_zorder())
            patch.set_zorder(zorder)
            patch.set_alpha(txt.get_alpha())
            patch.set_visible(txt.get_visible())
            patch.set_rasterized(False)
            try:
                patch.set_path_effects(txt.get_path_effects())
            except Exception:
                pass
            parent = text_parents.get(id(txt)) or getattr(txt, "axes", None) or fig
            copy_text_bbox(txt, parent, float(zorder))
            parent.add_artist(patch)
            if isinstance(txt, mpl.text.Annotation):
                # Annotation.draw 会在空文字上重算箭头与背景框；冻结已保存的几何。
                txt.update_positions = lambda _renderer: None
                txt.update_bbox_position_size = lambda _renderer: None
        except Exception as exc:
            # 转换失败时保留原文，由预检报告判失败；绝不静默删除标签。
            failures.append(s[:80])
            failure_details.append("%s: %s" % (s[:40], exc))
            return
        txt.set_text("")
        if id(txt) in offset_axes:
            try:
                offset_axes[id(txt)].set_visible(False)
            except Exception:
                pass

    for txt in list(fig.findobj(mpl.text.Text)):
        replace(txt)
    # Table 单元格不在 findobj(Text) 的遍历树中。
    for ax in list(fig.axes):
        for table in getattr(ax, "tables", []):
            try:
                for cell in table.get_celld().values():
                    replace(cell.get_text())
            except Exception:
                failures.append("table cell")
    for leg in legends:
        try:
            for txt in list(leg.get_texts()) + [leg.get_title()]:
                replace(txt)
        except Exception:
            failures.append("legend")

    if not failures:
        for ax in list(fig.axes):
            try:
                ax.xaxis.set_major_formatter(NullFormatter())
                ax.yaxis.set_major_formatter(NullFormatter())
                ax.xaxis.set_minor_formatter(NullFormatter())
                ax.yaxis.set_minor_formatter(NullFormatter())
            except Exception:
                pass
    else:
        fig._outline_conversion_failures = failures
        fig._outline_conversion_failure_details = failure_details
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


def _bitmap_safe_dpi(fig, requested_dpi):
    """防止 PDF/EPS 后端通过上采样把低分辨率位图伪装成要求 dpi。"""
    from matplotlib.image import AxesImage, FigureImage
    limit = float(requested_dpi)
    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        fig_dpi = float(fig.dpi)
        for artist in _all_artists(fig):
            if not isinstance(artist, (AxesImage, FigureImage)) or not artist.get_visible():
                continue
            arr = artist.get_array()
            if arr is None or np.ndim(arr) < 2:
                raise RuntimeError("visible image has no measurable pixel array")
            height_px, width_px = arr.shape[:2]
            bbox = artist.get_window_extent(renderer)
            if bbox.width <= 0 or bbox.height <= 0:
                raise RuntimeError("visible image has no measurable page extent")
            native = min(width_px * fig_dpi / float(bbox.width),
                         height_px * fig_dpi / float(bbox.height))
            if np.isfinite(native) and native > 0:
                limit = min(limit, float(native))
    except Exception as exc:
        # 无法建立原始像素量时禁止继续上采样，由异常路径写出失败报告。
        raise RuntimeError("cannot determine native bitmap resolution") from exc
    return max(0.1, limit)


def export_pdf(fig, req, out_path):
    dpi = _bitmap_safe_dpi(fig, float(req.get("dpi", 300)))
    fonts = req.get("fonts", "embed")
    # 覆盖作图脚本中的相反设置，确保嵌入可编辑的非 Type3 字体。
    mpl.rcParams["pdf.fonttype"] = 42
    mpl.rcParams["pdf.use14corefonts"] = False
    mpl.rcParams["savefig.bbox"] = None
    if fonts == "outline":
        text_to_outlines(fig)
    if not bool(req.get("transparency_allowed", False)):
        # 转曲可能新增文字背景框等路径，再次确保新对象也无透明资源。
        remove_transparency(fig)
    metadata = {"CreationDate": None, "Creator": None, "Producer": None}
    transparent = None if bool(req.get("transparency_allowed", False)) else False
    fig.savefig(out_path, format="pdf", dpi=dpi, metadata=metadata,
                bbox_inches=None, transparent=transparent)


def export_eps(fig, req, out_path):
    dpi = _bitmap_safe_dpi(fig, float(req.get("dpi", 300)))
    fonts = req.get("fonts", "embed")
    mpl.rcParams["ps.fonttype"] = 42
    mpl.rcParams["ps.useafm"] = False
    mpl.rcParams["savefig.bbox"] = None
    if fonts == "outline":
        text_to_outlines(fig)
    if not bool(req.get("transparency_allowed", False)):
        remove_transparency(fig)
    transparent = None if bool(req.get("transparency_allowed", False)) else False
    fig.savefig(out_path, format="eps", dpi=dpi,
                bbox_inches=None, transparent=transparent)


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
    img.load()  # 真正解码，避免仅凭文件头把损坏文件判为可读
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
        "readable": True,
        "file_size_mb": file_size_mb,
    }


def _measure_pdf(path, req):
    width_mm = height_mm = None
    fonts_measured = None
    all_fonts_embedded = False
    min_lw = None
    transparency = None
    has_bitmap = False
    bitmap_measure_failed = False
    bitmap_dpi = None
    text_extractable = False
    readable = False

    if fitz is not None:
        doc = None
        try:
            doc = fitz.open(path)
            page = doc[0]
            width_mm = page.rect.width * MM_PER_INCH / PT_PER_INCH
            height_mm = page.rect.height * MM_PER_INCH / PT_PER_INCH

            fonts_list = page.get_fonts()
            if not fonts_list:
                fonts_measured = "none"
                all_fonts_embedded = True
            else:
                embedded_flags = []
                extensions = []
                has_type3 = False
                for f in fonts_list:
                    xref, ext, ftype = f[:3]
                    if "Type3" in str(ftype):
                        has_type3 = True
                        embedded_flags.append(False)
                        continue
                    content = b""
                    got_ext = ext or ""
                    try:
                        info = doc.extract_font(xref)
                        if isinstance(info, dict):
                            content = info.get("content") or info.get("buffer") or b""
                            got_ext = info.get("ext", got_ext) or got_ext
                        else:
                            if len(info) > 1:
                                got_ext = info[1] or got_ext
                            if len(info) > 3:
                                content = info[3] or b""
                    except Exception:
                        content = b""
                    embedded_flags.append(bool(content))
                    if got_ext:
                        extensions.append(str(got_ext).lower())
                if has_type3:
                    fonts_measured = "Type3"
                elif not all(embedded_flags):
                    fonts_measured = "not-embedded"
                elif extensions and all(e in ("ttf", "ttc", "otf") for e in extensions):
                    fonts_measured = "TrueType"
                else:
                    fonts_measured = extensions[0] if extensions else "embedded"
                all_fonts_embedded = (not has_type3 and all(embedded_flags))

            text_extractable = bool(page.get_text().strip())
            widths = [d.get("width", 0) or 0 for d in page.get_drawings()
                      if (d.get("width") or 0) > 0]
            min_lw = min(widths) if widths else None

            transparency = "none"
            for d in page.get_drawings():
                fo = d.get("fill_opacity")
                so = d.get("stroke_opacity")
                if (fo is not None and fo < 1.0) or (so is not None and so < 1.0):
                    transparency = "present"
                    break

            try:
                imgs = page.get_images(full=True)
                for im in imgs:
                    if len(im) > 1 and im[1]:
                        transparency = "present"  # 图像软蒙版
                    xref = im[0]
                    iw, ih = im[2], im[3]
                    for r in page.get_image_rects(xref):
                        if r.width > 0 and r.height > 0:
                            has_bitmap = True
                            d = min(iw / (r.width / PT_PER_INCH),
                                    ih / (r.height / PT_PER_INCH))
                            bitmap_dpi = d if bitmap_dpi is None else min(bitmap_dpi, d)
            except Exception:
                bitmap_measure_failed = True

            # 检查 ExtGState、透明组及其他对象中的软蒙版。
            try:
                for xref in range(1, doc.xref_length()):
                    obj = doc.xref_object(xref, compressed=True)
                    for match in re.finditer(r"/(?:ca|CA)\s+([0-9]*\.?[0-9]+)", obj):
                        if float(match.group(1)) < 0.999:
                            transparency = "present"
                    if re.search(r"/SMask\s+(?!/None\b)", obj):
                        transparency = "present"
                    if re.search(r"/S\s*/Transparency\b", obj):
                        transparency = "present"
            except Exception:
                transparency = None

            # savefig.transparent=True 可不产生 ExtGState，而直接留下透明页面。
            try:
                pix = page.get_pixmap(dpi=36, alpha=True)
                samples = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                    pix.height, pix.width, pix.n)
                # MuPDF 会在页面最右/最下边界产生抗锯齿 alpha，不能用单像素角点判断。
                # 透明页面则有大面积完全透明像素；局部半透明对象由上面的资源检测覆盖。
                if float(np.mean(samples[..., 3] == 0)) > 0.01:
                    transparency = "present"
                readable = True
            except Exception:
                readable = False
        except Exception:
            readable = False
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass

    if width_mm is None:
        raw = open(path, "rb").read()
        m = re.search(rb"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", raw)
        if m:
            x0, y0, x1, y1 = map(float, m.groups())
            width_mm = (x1 - x0) * MM_PER_INCH / PT_PER_INCH
            height_mm = (y1 - y0) * MM_PER_INCH / PT_PER_INCH

    file_size_mb = os.path.getsize(path) / MB
    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "fonts_measured": fonts_measured,
        "all_fonts_embedded": all_fonts_embedded,
        "min_lw": min_lw,
        "transparency": transparency,
        "has_bitmap": has_bitmap,
        "bitmap_measure_failed": bitmap_measure_failed,
        "bitmap_dpi": bitmap_dpi,
        "text_extractable": text_extractable,
        "readable": readable,
        "file_size_mb": file_size_mb,
    }


def _measure_eps(path, req):
    raw = open(path, "rb").read()
    txt = raw.decode("latin-1", "replace")

    width_mm = height_mm = None
    m = re.search(r"%%HiResBoundingBox:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", txt)
    if not m:
        m = re.search(r"%%BoundingBox:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", txt)
    if m:
        x0, y0, x1, y1 = map(float, m.groups())
        width_mm = (x1 - x0) * MM_PER_INCH / PT_PER_INCH
        height_mm = (y1 - y0) * MM_PER_INCH / PT_PER_INCH

    has_type42 = bool(re.search(r"/FontType\s+42\b|FontType 42\b", txt))
    has_type3 = bool(re.search(r"/FontType\s+3\b|FontType 3\b", txt))
    has_program = bool(re.search(r"/sfnts\b|/FontFile2\b", txt))
    has_font_ref = bool(re.search(r"/FontType\b|findfont|/FontName\b", txt))
    if has_type3:
        fonts_measured = "Type3"
        all_fonts_embedded = False
    elif has_type42 and has_program:
        fonts_measured = "TrueType"
        all_fonts_embedded = True
    elif has_font_ref:
        fonts_measured = "not-embedded"
        all_fonts_embedded = False
    else:
        fonts_measured = "none"
        all_fonts_embedded = True

    # 文字是否以文字形式存在：普通 show 或 Type42 的 glyphshow。
    text_extractable = bool(re.search(r"\([^)]{1,}\)\s+show|glyphshow", txt))
    lws = [float(v) for v in re.findall(r"([\d.]+)\s+setlinewidth", txt)
           if float(v) > 0]
    min_lw = min(lws) if lws else None
    transparency = "present" if re.search(r"setopacityalpha|/SMask\b|setalpha\b", txt) else "none"

    file_size_mb = os.path.getsize(path) / MB
    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "fonts_measured": fonts_measured,
        "all_fonts_embedded": all_fonts_embedded,
        "min_lw": min_lw,
        "transparency": transparency,
        "text_extractable": text_extractable,
        "readable": txt.startswith("%!PS") and ("showpage" in txt or "%%EOF" in txt),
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
    m = {}

    checks["format"] = {
        "required": fmt,
        "measured": detected,
        "pass": detected == fmt,
    }

    if fmt == "TIFF":
        m = _measure_tiff(path, req)
        checks["format"]["pass"] = (detected == fmt and m.get("readable", False))
        width_mm = _fmt_num(m["width_mm"], 3)
        height_mm = _fmt_num(m["height_mm"], 3)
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
        checks["format"]["pass"] = (detected == fmt and m.get("readable", False))
        width_mm = _fmt_num(m["width_mm"], 3)
        height_mm = _fmt_num(m["height_mm"], 3)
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
            if fm == "none":
                # 无文字的纯图无需嵌入字体；有文字却无任何字体则必然失败。
                font_ok = not m.get("text_extractable")
            else:
                font_ok = (m.get("all_fonts_embedded", False)
                           and fm not in ("Type3", "not-embedded")
                           and m.get("text_extractable"))
            checks["fonts"] = {
                "required": "embed",
                "measured": fm,
                "pass": bool(font_ok),
            }

        min_req = req.get("min_line_width_pt")
        checks["min_line_width_pt"] = {
            "required": (">= %s" % min_req) if min_req is not None else None,
            "measured": _fmt_num(m.get("min_lw"), 3),
            "pass": (min_req is None or
                     (m.get("min_lw") is not None and
                      float(m.get("min_lw")) >= float(min_req) - 1e-3)),
        }

        checks["file_size_mb"] = {
            "required": "<= %s" % req.get("max_file_size_mb"),
            "measured": _fmt_num(m["file_size_mb"], 3),
            "pass": m["file_size_mb"] <= float(req.get("max_file_size_mb", 1e9)) + 1e-9,
        }

        if fmt == "PDF" and (m.get("has_bitmap") or m.get("bitmap_measure_failed")):
            checks["dpi"] = {
                "required": req.get("dpi"),
                "measured": _fmt_num(m.get("bitmap_dpi")),
                "pass": (m.get("bitmap_dpi") is not None and
                         float(m["bitmap_dpi"]) >= float(req.get("dpi", 300)) - 1.0),
            }

        if not bool(req.get("transparency_allowed", False)):
            checks["transparency"] = {
                "required": "none",
                "measured": m.get("transparency"),
                "pass": m.get("transparency") == "none",
            }

    required_keys = {"format", "width_mm", "height_mm", "file_size_mb"}
    if fmt == "TIFF":
        required_keys.update(("dpi", "color_mode"))
        if req.get("compression") == "LZW":
            required_keys.add("compression")
    elif fmt in ("PDF", "EPS"):
        required_keys.update(("fonts", "min_line_width_pt"))
        if fmt == "PDF" and (m.get("has_bitmap") or m.get("bitmap_measure_failed")):
            required_keys.add("dpi")
    if not bool(req.get("transparency_allowed", False)):
        required_keys.add("transparency")
    all_pass = (required_keys.issubset(checks)
                and all(c.get("pass") is True for c in checks.values()))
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


def _failed_preflight(req):
    def item(required):
        return {"required": required, "measured": None, "pass": False}

    fmt = str(req.get("format", "")).upper()
    checks = {
        "format": item(fmt),
        "width_mm": item(req.get("width_mm")),
        "height_mm": item("<= %s" % req.get("max_height_mm")),
        "file_size_mb": item("<= %s" % req.get("max_file_size_mb")),
    }
    if fmt == "TIFF":
        checks["dpi"] = item(req.get("dpi"))
        checks["color_mode"] = item(req.get("color_mode"))
        if req.get("compression") == "LZW":
            checks["compression"] = item("LZW")
    elif fmt in ("PDF", "EPS"):
        checks["fonts"] = item(req.get("fonts"))
        checks["min_line_width_pt"] = item(">= %s" % req.get("min_line_width_pt"))
        if fmt == "PDF":
            checks["dpi"] = item(req.get("dpi"))
    if not req.get("transparency_allowed", False):
        checks["transparency"] = item("none")
    return {"file": req.get("file_name"), "checks": checks, "all_pass": False}


def _write_failure_reports(out_dir, req, exc):
    try:
        os.makedirs(out_dir, exist_ok=True)
        if req is not None:
            with open(os.path.join(out_dir, "preflight.json"), "w", encoding="utf-8") as f:
                json.dump(_failed_preflight(req), f, ensure_ascii=False, indent=2)
        result = {
            "challenge_id": "challenge-aa714625",
            "status": "failed", "success": False, "all_pass": False,
            "file": req.get("file_name") if req else None,
            "format": str(req.get("format", "")).upper() if req else None,
            "preflight_file": "preflight.json" if req is not None else None,
            "outputs": [], "error_type": type(exc).__name__, "error": str(exc),
        }
        with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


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
        if len(sys.argv) >= 4:
            try:
                failed_req = load_requirements(sys.argv[1])
            except Exception:
                failed_req = None
            _write_failure_reports(sys.argv[3], failed_req, e)
        traceback.print_exc()
        code = 4
    sys.exit(code)
