# -*- coding: utf-8 -*-
"""
屏幕漏液标记器
- 全屏纯白画板，按物理像素对齐
- 默认工具改为「矩形」，另有 椭圆/套索/画笔/橡皮
- 面积标记：画完自动沿边缘围一圈醒目红框，保存为基准；以后重描自动对比，超出部分标橙
- 线标记（标记工具）：给细线（如竖着的绿线）标顶点测长度/宽度，可多段折线；
  下次重标自动比较每条线长度，变长则判为扩大并标出哪一端变长了
数据保存在同目录的「漏液记录」文件夹。
"""
import ctypes
import json
import math
import os
import shutil
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageTk
import tkinter as tk
from tkinter import messagebox

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "漏液记录"
STATE_FILE = DATA_DIR / "state.json"

RING_W = 9          # 红框粗细（像素）
CUR_RING_W = 5      # 本次边界蓝框粗细
TOL = 6             # 面积容差：描边误差在 6 像素内不算扩大
MIN_EXPAND = 50     # 超出部分至少 50 像素（约 7×7）就判定为“面积扩大”
MARKER_TOL = 6      # 线标记容差：长度差 6 像素以内算持平（防手抖误报）
RULER_TOL = 4       # 尺线容差：位置差 4 像素以内算持平
RULER_BAR = 360     # 尺线那根粗线的默认长度（像素），可用滚轮实时调
RULER_THICK = 6     # 尺线默认粗细（像素），可在工具栏/ Ctrl+滚轮 调
RULER_BAR_MIN, RULER_BAR_MAX, RULER_BAR_STEP = 40, 2000, 40
RULER_THICK_MIN, RULER_THICK_MAX, RULER_THICK_STEP = 2, 40, 2

BASE_RING = (255, 23, 68)      # 红
BASE_FILL = (255, 23, 68)
CUR_RING = (21, 101, 255)      # 蓝
CUR_FILL = (21, 101, 255)
EXPAND_FILL = (255, 140, 0)    # 橙
EXPAND_EDGE = (213, 63, 0)     # 深橙

COLORS = [("蓝", "#1565FF"), ("青", "#00A8C0"), ("紫", "#7C4DFF"), ("墨", "#37474F")]
WIDTHS = [6, 10, 14, 20, 28, 40]
TOOL_KEYS = ["rect", "ellipse", "lasso", "brush", "eraser", "marker", "hline", "vline"]
TOOL_NAMES = {"rect": "矩形", "ellipse": "椭圆", "lasso": "套索",
              "brush": "画笔", "eraser": "橡皮", "marker": "标记",
              "hline": "横线", "vline": "竖线"}

_DEBUG_LOG = os.environ.get("SLM_DEBUG")


def dlog(*args):
    if _DEBUG_LOG:
        try:
            with open(_DEBUG_LOG, "a", encoding="utf-8") as f:
                f.write(" ".join(str(a) for a in args) + "\n")
        except Exception:
            pass


# ---------------- 基础算法 ----------------

def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # 每显示器 DPI 感知，按物理像素
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def dilate(mask, r):
    """方形膨胀（纯 numpy，速度快）"""
    if r <= 0 or mask is None or not mask.any():
        return np.zeros_like(mask, dtype=bool) if mask is not None else None
    m = mask.astype(np.uint8)
    out = m.copy()
    for s in range(1, r + 1):
        out[:, s:] |= m[:, :-s]
        out[:, :-s] |= m[:, s:]
    m = out
    out = m.copy()
    for s in range(1, r + 1):
        out[s:, :] |= m[:-s, :]
        out[:-s, :] |= m[s:, :]
    return out.astype(bool)


def rasterize(size, strokes):
    """把笔画列表转成布尔掩膜"""
    w, h = size
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for s in strokes:
        v = 0 if s.get("tool") == "eraser" else 255
        pts = [(float(p[0]), float(p[1])) for p in s.get("pts", [])]
        if not pts:
            continue
        t = s.get("tool")
        if t in ("brush", "eraser"):
            lw = max(1, int(s.get("width", 14)))
            r = lw / 2.0
            if len(pts) == 1:
                x, y = pts[0]
                d.ellipse((x - r, y - r, x + r, y + r), fill=v)
            else:
                d.line(pts, fill=v, width=lw, joint="curve")
                for x, y in pts:
                    d.ellipse((x - r, y - r, x + r, y + r), fill=v)
        elif t == "rect":
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            d.rectangle((min(xs), min(ys), max(xs), max(ys)), fill=v)
        elif t == "ellipse":
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            d.ellipse((min(xs), min(ys), max(xs), max(ys)), fill=v)
        elif t == "lasso":
            if len(pts) >= 3:
                d.polygon(pts, fill=v)
    return np.array(img) > 127


def bbox_of(mask):
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def out_growth(a, b):
    """b 相对 a 的外扩量：左、上、右、下（像素）"""
    return [max(0, int(a[0] - b[0])), max(0, int(a[1] - b[1])),
            max(0, int(b[2] - a[2])), max(0, int(b[3] - a[3]))]


def analyze(base_mask, base_bbox, cur_mask, cur_bbox, base_date):
    base_area = int(base_mask.sum())
    cur_area = int(cur_mask.sum())
    exp = cur_mask & ~dilate(base_mask, TOL)
    exp_area = int(exp.sum())
    delta = cur_area - base_area
    pct = (delta / base_area * 100.0) if base_area else 0.0
    grow = out_growth(base_bbox, cur_bbox)
    return {
        "base_date": base_date,
        "base_area": base_area,
        "cur_area": cur_area,
        "delta": delta,
        "pct": round(pct, 1),
        "exp_area": exp_area,
        "grow": grow,
        "enlarged": exp_area >= MIN_EXPAND,
    }


# ---------------- 线标记（测长/测宽） ----------------

def marker_len(pts):
    """折线总长（各段长度之和）"""
    total = 0.0
    for i in range(len(pts) - 1):
        total += math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
    return total


def _normal(p0, p1):
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return (0.0, 1.0)
    return (-dy / L, dx / L)


def marker_end_growth(bpts, cpts):
    """线标记哪个端点变长/缩短：按基准走势分竖向或横向"""
    if not bpts or not cpts:
        return []
    bx = [p[0] for p in bpts]
    by = [p[1] for p in bpts]
    cx = [p[0] for p in cpts]
    cy = [p[1] for p in cpts]
    if (max(by) - min(by)) >= (max(bx) - min(bx)):
        vals = [("上端", min(by) - min(cy)), ("下端", max(cy) - max(by))]
    else:
        vals = [("左端", min(bx) - min(cx)), ("右端", max(cx) - max(bx))]
    out = []
    for name, v in vals:
        if abs(v) >= 2:
            out.append(f"{name}{v:+.0f}")
    return out


def analyze_markers(base_markers, cur_markers):
    base_markers = base_markers or []
    cur_markers = cur_markers or []
    res = []
    n = max(len(base_markers), len(cur_markers))
    for i in range(n):
        b = base_markers[i] if i < len(base_markers) else None
        c = cur_markers[i] if i < len(cur_markers) else None
        item = {"index": i + 1, "base": None, "cur": None}
        if b is not None:
            bl = marker_len(b.get("pts", []))
            item["base"] = {"name": b.get("name", f"标记{i+1}"), "len": round(bl, 1)}
            item["base_len"] = round(bl, 1)
        if c is not None:
            cl = marker_len(c.get("pts", []))
            item["cur"] = {"name": c.get("name", f"标记{i+1}"), "len": round(cl, 1)}
            item["cur_len"] = round(cl, 1)
        if b is not None and c is not None:
            delta = item["cur_len"] - item["base_len"]
            item["delta"] = round(delta, 1)
            item["longer"] = delta >= MARKER_TOL
            item["shorter"] = delta <= -MARKER_TOL
            item["ends"] = marker_end_growth(b.get("pts", []), c.get("pts", []))
        res.append(item)
    return res


def draw_dashed(d, p0, p1, color, width, dash=12, gap=8):
    x0, y0 = p0
    x1, y1 = p1
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1:
        return
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    t = 0.0
    while t < L:
        e = min(L, t + dash)
        d.line((x0 + ux * t, y0 + uy * t, x0 + ux * e, y0 + uy * e), fill=color, width=width)
        t += dash + gap


def put_label_center(img, d, cx, cy, text, color, font):
    W, H = img.size
    bb = d.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    pad = 4
    bw, bh = tw + pad * 2, th + pad * 2
    x = cx - bw / 2.0
    y = cy - bh / 2.0
    x = max(4, min(W - bw - 4, x))
    y = max(4, min(H - bh - 4, y))
    d.rounded_rectangle((x, y, x + bw, y + bh), radius=5, fill=(255, 255, 255), outline=color, width=2)
    d.text((x + pad - bb[0], y + pad - bb[1]), text, font=font, fill=color)


def put_label_near(img, d, px, py, nx, ny, side, gap, text, color, font):
    """把标签贴着点 (px,py) 沿法线 (nx,ny)*side 方向放，保证不压住线"""
    W, H = img.size
    bb = d.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    pad = 4
    bw, bh = tw + pad * 2, th + pad * 2
    half = (bw * abs(nx) + bh * abs(ny)) / 2.0
    cx = px + nx * side * (gap + half)
    cy = py + ny * side * (gap + half)
    x = cx - bw / 2.0
    y = cy - bh / 2.0
    x = max(4, min(W - bw - 4, x))
    y = max(4, min(H - bh - 4, y))
    d.rounded_rectangle((x, y, x + bw, y + bh), radius=5, fill=(255, 255, 255), outline=color, width=2)
    d.text((x + pad - bb[0], y + pad - bb[1]), text, font=font, fill=color)


def render_markers(img, base_markers=None, cur_markers=None, cmp=None):
    """在图上画线标记：基准=红色（对比时变虚线），本次=蓝色实线，变长=橙色粗线"""
    base_markers = base_markers or []
    cur_markers = cur_markers or []
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 17)
        small = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 13)
    except Exception:
        font = small = ImageFont.load_default()
    d = ImageDraw.Draw(img)

    def draw_one(m, color, is_base, status=None, side=1, seg_labels=False, dashed=False):
        pts = [tuple(p) for p in m.get("pts", [])]
        if len(pts) < 2:
            return
        lw = 4 if is_base else 5
        if status and status.get("longer"):
            lw = 7
        elif status and status.get("shorter"):
            lw = 4
        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            if dashed:
                draw_dashed(d, p0, p1, color, lw)
            else:
                d.line((p0[0], p0[1], p1[0], p1[1]), fill=color, width=lw)
            if seg_labels and len(pts) > 2:
                seg = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                nx, ny = _normal(p0, p1)
                mx = (p0[0] + p1[0]) / 2.0
                my = (p0[1] + p1[1]) / 2.0
                put_label_near(img, d, mx, my, nx, ny, side, 6, f"{seg:.0f}", color, small)
        for (x, y) in pts:
            r = 5 if is_base else 7
            d.ellipse((x - r, y - r, x + r, y + r), fill=color, outline=(255, 255, 255), width=2)
        total = marker_len(pts)
        if status is not None:
            delta = status.get("delta", 0.0)
            txt = f"{m.get('name', '标记')} {total:.0f}px ({delta:+.0f})"
            if status.get("longer"):
                txt += " 扩大"
            elif status.get("shorter"):
                txt += " 缩小"
        else:
            txt = f"{m.get('name', '标记')} {total:.0f}px"
        if is_base and cur_markers:
            txt = "基准 " + txt
        end = pts[-1]
        prev = pts[-2]
        nx, ny = _normal(prev, end)
        put_label_near(img, d, end[0], end[1], nx, ny, side, 12, txt, color, font)

    for m in base_markers:
        draw_one(m, BASE_RING, True, status=None,
                 side=(-1 if cur_markers else 1), seg_labels=True,
                 dashed=bool(cur_markers))

    cmap = {}
    if cmp:
        for it in cmp:
            if it.get("cur") is not None:
                cmap[it["index"]] = it
    for idx, m in enumerate(cur_markers, 1):
        st = cmap.get(idx)
        if st and st.get("longer"):
            color = EXPAND_EDGE
        elif st and st.get("shorter"):
            color = (0, 150, 80)
        else:
            color = CUR_RING
        draw_one(m, color, False, status=st, side=1, seg_labels=True)
    return img


# ---------------- 尺线（横线/竖线：量离屏幕边多远） ----------------

def ruler_edge(kind, coord, W, H):
    """横线：离上边多近就从上边量，超过一半从下边量；竖线同理（左边/右边）"""
    coord = int(coord)
    if kind == "h":
        if coord <= H / 2:
            return {"side": "上边", "dist": coord, "text": f"距上边 {coord}px"}
        return {"side": "下边", "dist": H - coord, "text": f"距下边 {H - coord}px"}
    if coord <= W / 2:
        return {"side": "左边", "dist": coord, "text": f"距左边 {coord}px"}
    return {"side": "右边", "dist": W - coord, "text": f"距右边 {W - coord}px"}


def analyze_rulers(base_rulers, cur_rulers, W, H):
    """逐条对比尺线：返回 (对比列表, 间距对比)。同方向按放置顺序一一对应。"""
    base_rulers = base_rulers or []
    cur_rulers = cur_rulers or []
    items = []
    for kind, kname in (("h", "横线"), ("v", "竖线")):
        bl = [r for r in base_rulers if r.get("kind") == kind]
        cl = [r for r in cur_rulers if r.get("kind") == kind]
        for i in range(max(len(bl), len(cl))):
            b = bl[i] if i < len(bl) else None
            c = cl[i] if i < len(cl) else None
            it = {"kind": kind, "index": i + 1, "name": f"{kname}{i + 1}"}
            if b is not None:
                bc = int(b["coord"])
                it["base_coord"] = bc
                it["base_edge"] = ruler_edge(kind, bc, W, H)["text"]
            if c is not None:
                cc = int(c["coord"])
                it["cur_coord"] = cc
                it["cur_edge"] = ruler_edge(kind, cc, W, H)["text"]
            if b is not None and c is not None:
                delta = it["cur_coord"] - it["base_coord"]
                it["delta"] = delta
                it["changed"] = abs(delta) >= RULER_TOL
                if kind == "h":
                    it["dir"] = "下移" if delta > 0 else ("上移" if delta < 0 else "未动")
                else:
                    it["dir"] = "右移" if delta > 0 else ("左移" if delta < 0 else "未动")
            items.append(it)
    # 同方向两条之间的间距 = 高度/宽度
    spans = {}
    for kind, label in (("h", "横线间距（高度）"), ("v", "竖线间距（宽度）")):
        bs = sorted(int(r["coord"]) for r in base_rulers if r.get("kind") == kind)
        cs = sorted(int(r["coord"]) for r in cur_rulers if r.get("kind") == kind)
        if len(bs) >= 2 and len(cs) >= 2:
            bv = bs[-1] - bs[0]
            cv = cs[-1] - cs[0]
            spans[kind] = {"label": label, "base": bv, "cur": cv, "delta": cv - bv,
                           "changed": abs(cv - bv) >= RULER_TOL}
    return items, spans


def render_rulers(img, base_rulers=None, cur_rulers=None, rcmp=None):
    """画尺线标记（像卷尺拉出来量）：
       横线＝一根横着的短粗线 + 从最近边（上/下）拉一条虚线段量到它；
       竖线＝一根竖着的短粗线 + 从最近边（左/右）拉一条虚线段量到它。"""
    base_rulers = base_rulers or []
    cur_rulers = cur_rulers or []
    W, H = img.size
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 17)
    except Exception:
        font = ImageFont.load_default()
    d = ImageDraw.Draw(img)
    cmp_map = {}
    if rcmp:
        for it in rcmp:
            if it.get("cur_coord") is not None:
                cmp_map[(it["kind"], it["index"])] = it

    def draw_mark(kind, coord, pos, color, bar, thick, text, label_side, show_dash=True, show_text=True):
        """label_side: -1 标签放在线标记上方/外侧；+1 放在下方"""
        coord = int(coord)
        pos = int(pos)
        L = max(2, int(bar))
        width = max(2, int(thick))
        tick = max(9, width // 2 + 6)
        if kind == "h":
            x0 = max(2, pos - L // 2)
            x1 = min(W - 2, pos + L // 2)
            # 量距虚线：从最近边（上/下）拉到这根横线
            if show_dash:
                if coord <= H / 2:
                    draw_dashed(d, (pos, 0), (pos, coord), color, 3, dash=9, gap=6)
                else:
                    draw_dashed(d, (pos, coord), (pos, H), color, 3, dash=9, gap=6)
            # 横着的粗线 + 两端小竖杠
            d.line((x0, coord, x1, coord), fill=color, width=width)
            d.line((x0, coord - tick, x0, coord + tick), fill=color, width=max(2, width - 1))
            d.line((x1, coord - tick, x1, coord + tick), fill=color, width=max(2, width - 1))
            if show_text and text:
                ly = coord + label_side * (width // 2 + 26)
                if ly < 40:
                    ly = coord + width // 2 + 30
                put_label_center(img, d, (x0 + x1) // 2, ly, text, color, font)
        else:
            y0 = max(2, pos - L // 2)
            y1 = min(H - 2, pos + L // 2)
            if show_dash:
                if coord <= W / 2:
                    draw_dashed(d, (0, pos), (coord, pos), color, 3, dash=9, gap=6)
                else:
                    draw_dashed(d, (coord, pos), (W, pos), color, 3, dash=9, gap=6)
            d.line((coord, y0, coord, y1), fill=color, width=width)
            d.line((coord - tick, y0, coord + tick, y0), fill=color, width=max(2, width - 1))
            d.line((coord - tick, y1, coord + tick, y1), fill=color, width=max(2, width - 1))
            if show_text and text:
                ly = pos + (y1 - pos + width // 2 + 24) * (1 if label_side > 0 else -1)
                put_label_center(img, d, coord, ly, text, color, font)

    # 基准：红；单看基准时标签在线上方，对比时基准标签放上侧，当前放下侧
    for r in base_rulers:
        kind = r.get("kind")
        coord = int(r["coord"])
        pos = int(r.get("pos", W // 2 if kind == "h" else H // 2))
        edge = ruler_edge(kind, coord, W, H)
        txt = f"基准 {r.get('name', '')} {edge['text']}"
        # 放下的尺线只显示那根线：不画量距虚线、不显示文字信息
        draw_mark(kind, coord, pos, BASE_RING, r.get("bar", RULER_BAR),
                  r.get("thick", RULER_THICK), txt, label_side=-1, show_dash=False, show_text=False)

    idxs = {"h": 0, "v": 0}
    for r in cur_rulers:
        kind = r.get("kind")
        idxs[kind] += 1
        coord = int(r["coord"])
        pos = int(r.get("pos", W // 2 if kind == "h" else H // 2))
        st = cmp_map.get((kind, idxs[kind]))
        edge = ruler_edge(kind, coord, W, H)
        bar = r.get("bar", RULER_BAR)
        thick = r.get("thick", RULER_THICK)
        if st and st.get("changed"):
            color = EXPAND_EDGE
            arrow = "↓" if (kind == "h" and st["delta"] > 0) else ("↑" if kind == "h" else
                    ("→" if st["delta"] > 0 else "←"))
            txt = f"{r.get('name', '')} {edge['text']} ({st['delta']:+d}px {arrow}) 变化"
            thick = max(thick, 6) + 2
        else:
            color = CUR_RING
            txt = f"{r.get('name', '')} {edge['text']}" + (f" ({st['delta']:+d}px 持平)" if st else "")
        draw_mark(kind, coord, pos, color, bar, thick, txt, label_side=1, show_dash=False, show_text=False)
    return img


def blend(arr, mask, color, alpha):
    if mask is None or not mask.any():
        return
    sub = arr[mask].astype(np.float32)
    c = np.array(color, dtype=np.float32)
    arr[mask] = np.clip(sub * (1.0 - alpha) + c * alpha + 0.5, 0, 255).astype(np.uint8)


def compose_view(size, base_mask=None, cur_mask=None, finished=False):
    """
    合成显示图（面积部分）：
      基准：淡红底 + 粗红框
      本次：蓝色半透明填充，完成后加蓝框
      超出基准（超过容差）：橙色填充 + 深橙边
    返回 (PIL图, 超出区域掩膜或None)
    """
    W, H = size
    arr = np.full((H, W, 3), 255, np.uint8)
    exp = None
    if base_mask is not None and base_mask.any():
        blend(arr, base_mask, BASE_FILL, 0.10)
        ring = dilate(base_mask, RING_W) & ~base_mask
        arr[ring] = BASE_RING
    if cur_mask is not None and cur_mask.any():
        blend(arr, cur_mask, CUR_FILL, 0.30)
        if finished:
            ring2 = dilate(cur_mask, CUR_RING_W) & ~cur_mask
            arr[ring2] = CUR_RING
            if base_mask is not None and base_mask.any():
                exp = cur_mask & ~dilate(base_mask, TOL)
                if exp.any():
                    blend(arr, exp, EXPAND_FILL, 0.92)
                    edge = dilate(exp, 5) & ~exp
                    arr[edge] = EXPAND_EDGE
    return Image.fromarray(arr, "RGB"), exp


def draw_stats_box(img, lines, x=22, y=70, title=None):
    """把文字框画到合成图上（导出 PNG 用）"""
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 20)
        tfont = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 22)
    except Exception:
        font = ImageFont.load_default()
        tfont = font
    text = "\n".join(lines)
    tmp = ImageDraw.Draw(img)
    all_text = ((title + "\n") if title else "") + text
    bbox = tmp.multiline_textbbox((0, 0), all_text, font=font, spacing=8)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad = 14
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.rounded_rectangle((x, y, x + tw + pad * 2, y + th + pad * 2 + 6), radius=10,
                        fill=(255, 255, 255, 238), outline=(120, 130, 145, 255), width=2)
    cy = y + pad
    if title:
        d.text((x + pad, cy), title, font=tfont, fill=(180, 30, 30, 255))
        cy += 34
    d.multiline_text((x + pad, cy), text, font=font, fill=(20, 25, 35, 255), spacing=8)
    return Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")


# ---------------- 数据读写 ----------------

def save_state(bid):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"baseline_id": bid}, ensure_ascii=False), encoding="utf-8")


def load_mask_of(rid):
    p = DATA_DIR / str(rid) / "mask.png"
    if not p.exists():
        return None
    return np.array(Image.open(p).convert("L")) > 127


def scan_records():
    recs = []
    if DATA_DIR.exists():
        for d in sorted(DATA_DIR.iterdir(), reverse=True):
            mp = d / "meta.json"
            if d.is_dir() and mp.exists():
                try:
                    recs.append(json.loads(mp.read_text(encoding="utf-8")))
                except Exception:
                    pass
    return recs


# ---------------- 界面 ----------------

class App:
    def __init__(self, root, W, H):
        self.root = root
        self.W = W
        self.H = H

        # 状态
        self.strokes = []
        self.actions = []          # [("s", stroke) / ("m", marker)] 撤销栈
        self.markers = []          # 本次线标记
        self.rulers = []           # 本次尺线（横线/竖线）
        self.marker_pts = []       # 正在画的那条线标记的顶点
        self.anchor = None
        self.loaded_compare = False  # 当前显示的是“历史记录对比”画面
        self.tool = "rect"         # 默认改成矩形
        self.cur_width = 14
        self.color_idx = 0
        self.ruler_bar = RULER_BAR       # 尺线长短（滚轮调）
        self.ruler_thick = RULER_THICK   # 尺线粗细（工具栏 / Ctrl+滚轮调）
        self.last_motion = None          # 最近一次鼠标位置（调尺线参数后立即重画预览）
        self.finished = False
        self.cur_mask = None
        self.exp = None
        self.stats = {}
        self.session_id = time.strftime("%Y%m%d_%H%M%S")
        self.base_id = None
        self.base_meta = None
        self.base_mask = None
        self.base_bbox = None
        self.base_markers = []
        self.base_rulers = []
        self.live_pts = []
        self.live_items = []
        self.last_xy = None
        self.preview_id = None
        self.last_img = None
        self.ui_hidden = False
        self.photo = None

        # 画布
        self.canvas = tk.Canvas(root, width=W, height=H, bg="white",
                                highlightthickness=0, bd=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.bg_item = self.canvas.create_image(0, 0, anchor="nw")

        self.build_toolbar()
        self.build_panel()
        self.bind_events()
        self.load_baseline()
        self.refresh_view()

        if self.base_id is not None and self.base_meta:
            self.set_tip(f"【对比模式】红色＝ {self.base_meta['time'][:16]} 基准（红框/红线/红虚线）。\n"
                         f"请把现在的漏液范围重新描一遍、线重新标一遍，再点【完成】自动对比；历史记录可在【历史】里点“与基准对比”。")
        else:
            self.set_tip("【首次标记】默认矩形：拖一个框圈出漏液范围。细绿线可用【标记 6】，量离屏幕边多远用【横线 7 / 竖线 8】。\n"
                         "画完点【完成】，自动围一圈醒目红框/红线/红虚线并保存为基准。")

    # ----- 界面搭建 -----

    def build_toolbar(self):
        bar = tk.Frame(self.root, bg="#1E2430")
        bar.place(relx=0.5, y=8, anchor="n")
        self.bar = bar

        def mk(text, cmd, primary=False):
            b = tk.Button(bar, text=text, command=cmd, font=("Microsoft YaHei UI", 10, "bold"),
                          bg=("#0A8F55" if primary else "#2B3446"), fg="#FFFFFF",
                          activebackground="#3D4C68", activeforeground="#FFFFFF",
                          relief="flat", bd=0, padx=10, pady=6, takefocus=0,
                          highlightthickness=0, cursor="hand2")
            b.pack(side="left", padx=2, pady=4)
            return b

        self.tool_btns = {}
        for i, t in enumerate(TOOL_KEYS, 1):
            b = mk(f"{TOOL_NAMES[t]} {i}", lambda t=t: self.set_tool(t))
            self.tool_btns[t] = b
        self.width_btn = mk("粗细 14", self.cycle_width)
        self.color_btn = mk("颜色·蓝", self.cycle_color)
        mk("撤销", self.on_undo)
        mk("清空", self.on_clear)
        self.finish_btn = mk("完成", self.on_finish, primary=True)
        mk("设为基准", self.on_set_base)
        mk("历史", self.on_history)
        mk("导出PNG", self.on_export)
        mk("隐藏(F1)", self.toggle_ui)
        mk("退出", self.on_quit)
        self.build_ruler_bar()
        self.paint_toolbar()

    def build_ruler_bar(self):
        """尺线设置条（选中横线/竖线时出现在右上角）：长短、粗细都能调"""
        f = tk.Frame(self.root, bg="#F4F7FC", highlightbackground="#B8C4D6", highlightthickness=1)
        self.ruler_frame = f
        fg = "#10233F"
        lfont = ("Microsoft YaHei UI", 10, "bold")
        tk.Label(f, text="尺线设置", bg="#F4F7FC", fg="#1565FF", font=lfont).pack(side="left", padx=(10, 6), pady=4)

        def small(text, cmd):
            return tk.Button(f, text=text, command=cmd, font=lfont, bg="#2B3446", fg="#FFFFFF",
                             activebackground="#3D4C68", activeforeground="#FFFFFF",
                             relief="flat", bd=0, padx=8, pady=2, takefocus=0, cursor="hand2")

        tk.Label(f, text="长短", bg="#F4F7FC", fg=fg, font=lfont).pack(side="left", padx=(4, 2))
        small("−", lambda: self.adjust_ruler_bar(-RULER_BAR_STEP)).pack(side="left", padx=1, pady=4)
        self.rbar_lbl = tk.Label(f, text=f"{self.ruler_bar}px", width=6, bg="#FFFFFF", fg=fg, font=lfont)
        self.rbar_lbl.pack(side="left", padx=2)
        small("+", lambda: self.adjust_ruler_bar(RULER_BAR_STEP)).pack(side="left", padx=1, pady=4)

        tk.Label(f, text="粗细", bg="#F4F7FC", fg=fg, font=lfont).pack(side="left", padx=(10, 2))
        small("−", lambda: self.adjust_ruler_thick(-RULER_THICK_STEP)).pack(side="left", padx=1, pady=4)
        self.rthick_lbl = tk.Label(f, text=f"{self.ruler_thick}px", width=5, bg="#FFFFFF", fg=fg, font=lfont)
        self.rthick_lbl.pack(side="left", padx=2)
        small("+", lambda: self.adjust_ruler_thick(RULER_THICK_STEP)).pack(side="left", padx=1, pady=4)

        tk.Label(f, text="滚轮=长短  Ctrl+滚轮=粗细", bg="#F4F7FC", fg="#5A6B82",
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(8, 8))
        self.ruler_frame_shown = False

    def paint_toolbar(self):
        for t, b in self.tool_btns.items():
            b.config(bg=("#1565FF" if t == self.tool else "#2B3446"))
        self.width_btn.config(text=f"粗细 {self.cur_width}")
        name, hexv = COLORS[self.color_idx]
        self.color_btn.config(text=f"颜色·{name}", bg=hexv)
        # 尺线设置条只在选中 横线/竖线 时显示
        if self.tool in ("hline", "vline"):
            self.ruler_frame.place(relx=1.0, x=-16, y=58, anchor="ne")
            self.ruler_frame_shown = True
        elif getattr(self, "ruler_frame_shown", False):
            self.ruler_frame.place_forget()
            self.ruler_frame_shown = False
        if hasattr(self, "rbar_lbl"):
            self.rbar_lbl.config(text=f"{self.ruler_bar}px")
            self.rthick_lbl.config(text=f"{self.ruler_thick}px")

    def adjust_ruler_bar(self, delta):
        self.ruler_bar = max(RULER_BAR_MIN, min(RULER_BAR_MAX, self.ruler_bar + delta))
        self.paint_toolbar()
        self.redraw_ruler_after_adjust()

    def adjust_ruler_thick(self, delta):
        self.ruler_thick = max(RULER_THICK_MIN, min(RULER_THICK_MAX, self.ruler_thick + delta))
        self.paint_toolbar()
        self.redraw_ruler_after_adjust()

    def redraw_ruler_after_adjust(self):
        if self.tool in ("hline", "vline") and self.last_motion:
            self.draw_ruler_preview(*self.last_motion)

    def on_wheel(self, e):
        """滚轮：调尺线长短；按住 Ctrl 滚轮：调尺线粗细（只在横线/竖线工具下生效）"""
        if self.tool not in ("hline", "vline"):
            return None
        d = 1 if getattr(e, "delta", 0) > 0 else -1
        if getattr(e, "state", 0) & 0x0004:
            self.adjust_ruler_thick(d * RULER_THICK_STEP)
        else:
            self.adjust_ruler_bar(d * RULER_BAR_STEP)
        return "break"

    def build_panel(self):
        panel = tk.Frame(self.root, bg="#F4F7FC", highlightbackground="#B8C4D6",
                         highlightthickness=1)
        panel.place(x=14, y=62, anchor="nw")
        self.panel = panel
        self.tip_lbl = tk.Label(panel, text="", bg="#F4F7FC", fg="#10233F",
                                font=("Microsoft YaHei UI", 11, "bold"),
                                justify="left", padx=10, pady=6, wraplength=1150)
        self.tip_lbl.pack(anchor="w")
        self.stat_lbl = tk.Label(panel, text="", bg="#F4F7FC", fg="#1B2A41",
                                 font=("Microsoft YaHei UI", 11),
                                 justify="left", padx=10, pady=4)
        self.stat_lbl.pack(anchor="w")

    # ----- 事件 -----

    def bind_events(self):
        c = self.canvas
        c.bind("<Button-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Motion>", self.on_motion)
        c.bind("<Button-3>", self.on_right_click)
        c.bind("<MouseWheel>", self.on_wheel)
        r = self.root
        r.bind("<MouseWheel>", self.on_wheel)
        r.bind("<Escape>", self.on_escape)
        r.bind("<Return>", self.on_enter)
        r.bind("<BackSpace>", self.on_backspace)
        r.bind("<Control-q>", self.on_quit)
        r.bind("<Control-Q>", self.on_quit)
        r.bind("<Control-z>", self.on_undo)
        r.bind("<Control-Z>", self.on_undo)
        r.bind("<Control-s>", self.on_finish)
        r.bind("<Control-S>", self.on_finish)
        r.bind("<Control-e>", self.on_export)
        r.bind("<Control-E>", self.on_export)
        r.bind("<Control-h>", lambda e: self.on_history() or "break")
        r.bind("<Control-H>", lambda e: self.on_history() or "break")
        r.bind("<F1>", lambda e: self.toggle_ui() or "break")
        for i, t in enumerate(TOOL_KEYS, 1):
            r.bind(f"<KeyPress-{i}>", lambda e, t=t: self.set_tool(t) or "break")
        r.protocol("WM_DELETE_WINDOW", self.on_quit)

    @property
    def cur_color(self):
        return COLORS[self.color_idx][1]

    def set_tool(self, t):
        # 切换工具前，把还没结束的线标记收尾
        if t != "marker" and self.marker_pts:
            if len(self.marker_pts) >= 2:
                self.finish_marker(silent=True)
            else:
                self.marker_pts = []
                self.canvas.delete("live")
        self.tool = t
        self.paint_toolbar()
        if t == "marker":
            self.set_tip("【标记·测长/测宽】在细线的两端点一下，或按住从一端拖到另一端。\n"
                         "多段折线就继续点顶点，右键/回车结束这一条；Backspace 退一个顶点，Esc 取消。")
        elif t == "hline":
            self.set_tip("【横线·量高度】鼠标移动：横着的线跟着走，虚线从上边（过了半屏自动改从下边）实时拉到它，\n"
                         "显示“距上边/距下边 多少px”；点一下即放下。滚轮=调线的长短，Ctrl+滚轮或右上角“尺线设置”=调粗细。")
        elif t == "vline":
            self.set_tip("【竖线·量宽度】鼠标移动：竖着的线跟着走，虚线从左边（过了半屏自动改从右边）实时拉到它，\n"
                         "显示“距左边/距右边 多少px”；点一下即放下。滚轮=调线的长短，Ctrl+滚轮或右上角“尺线设置”=调粗细。")

    def draw_ruler_preview(self, x, y):
        """实时卷尺：鼠标一移动就画——短粗线跟着鼠标，虚线从最近的屏幕边拉到它，实时显示距离"""
        self.canvas.delete("live")
        col = self.cur_color
        kind = "h" if self.tool == "hline" else "v"
        coord = y if kind == "h" else x
        pos = x if kind == "h" else y
        same = [r for r in self.rulers if r.get("kind") == kind]
        kname = "横线" if kind == "h" else "竖线"
        edge = ruler_edge(kind, coord, self.W, self.H)
        txt = f"{kname}{len(same) + 1}  {edge['text']}   (长{self.ruler_bar}·粗{self.ruler_thick})"
        L = self.ruler_bar
        th = self.ruler_thick
        tick = max(9, th // 2 + 6)
        font = ("Microsoft YaHei UI", 11, "bold")
        W, H = self.W, self.H
        if kind == "h":
            x0 = max(2, pos - L // 2)
            x1 = min(W - 2, pos + L // 2)
            # 量距虚线：从上边（或下边）拉到鼠标位置
            if coord <= H / 2:
                self.canvas.create_line(pos, 0, pos, coord, fill=col, width=2, dash=(8, 5), tags="live")
            else:
                self.canvas.create_line(pos, coord, pos, H, fill=col, width=2, dash=(8, 5), tags="live")
            # 横着的线 + 两端小竖杠
            self.canvas.create_line(x0, coord, x1, coord, fill=col, width=th, capstyle=tk.ROUND, tags="live")
            self.canvas.create_line(x0, coord - tick, x0, coord + tick, fill=col, width=max(2, th - 1), tags="live")
            self.canvas.create_line(x1, coord - tick, x1, coord + tick, fill=col, width=max(2, th - 1), tags="live")
            ly = coord - (th // 2 + 30) if coord > 70 else coord + th // 2 + 30
            tx = min(max((x0 + x1) // 2, 160), W - 160)
            self.canvas.create_rectangle(tx - 150, ly - 14, tx + 150, ly + 14,
                                         outline=col, fill="white", width=2, tags="live")
            self.canvas.create_text(tx, ly, text=txt, fill=col, font=font, tags="live")
        else:
            y0 = max(2, pos - L // 2)
            y1 = min(H - 2, pos + L // 2)
            # 量距虚线：从左边（或右边）拉到鼠标位置
            if coord <= W / 2:
                self.canvas.create_line(0, pos, coord, pos, fill=col, width=2, dash=(8, 5), tags="live")
            else:
                self.canvas.create_line(coord, pos, W, pos, fill=col, width=2, dash=(8, 5), tags="live")
            # 竖着的线 + 两端小横杠
            self.canvas.create_line(coord, y0, coord, y1, fill=col, width=th, capstyle=tk.ROUND, tags="live")
            self.canvas.create_line(coord - tick, y0, coord + tick, y0, fill=col, width=max(2, th - 1), tags="live")
            self.canvas.create_line(coord - tick, y1, coord + tick, y1, fill=col, width=max(2, th - 1), tags="live")
            ly = y1 + 30 if y1 + 30 < H - 20 else y0 - 30
            tx = min(max(coord, 160), W - 160)
            self.canvas.create_rectangle(tx - 150, ly - 14, tx + 150, ly + 14,
                                         outline=col, fill="white", width=2, tags="live")
            self.canvas.create_text(tx, ly, text=txt, fill=col, font=font, tags="live")

    def place_ruler(self, kind, coord, pos):
        self.canvas.delete("live")
        coord = int(coord)
        pos = int(pos)
        same = [r for r in self.rulers if r.get("kind") == kind]
        kname = "横线" if kind == "h" else "竖线"
        r = {"kind": kind, "coord": coord, "pos": pos, "name": f"{kname}{len(same) + 1}",
             "bar": self.ruler_bar, "thick": self.ruler_thick}
        self.rulers.append(r)
        self.actions.append(("r", r))
        self.loaded_compare = False
        self.finished = False
        self.refresh_view()
        edge = ruler_edge(kind, coord, self.W, self.H)
        self.set_tip(f"已放置 {r['name']}：{edge['text']}。继续放或点【完成】保存/对比。")

    def cycle_width(self):
        idx = WIDTHS.index(self.cur_width) if self.cur_width in WIDTHS else 2
        self.cur_width = WIDTHS[(idx + 1) % len(WIDTHS)]
        self.paint_toolbar()

    def cycle_color(self):
        self.color_idx = (self.color_idx + 1) % len(COLORS)
        self.paint_toolbar()

    def redraw_marker_preview(self):
        self.canvas.delete("live")
        col = self.cur_color
        pts = self.marker_pts
        for (x, y) in pts:
            self.canvas.create_oval(x - 6, y - 6, x + 6, y + 6, fill=col, outline="white", width=2, tags="live")
        for i in range(len(pts) - 1):
            self.canvas.create_line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                                    fill=col, width=4, tags="live")
        if pts and self.last_xy:
            self.canvas.create_line(pts[-1][0], pts[-1][1], self.last_xy[0], self.last_xy[1],
                                    fill=col, width=3, dash=(6, 4), tags="live")

    def on_press(self, e):
        x, y = e.x, e.y
        dlog("press", self.tool, x, y)
        if self.loaded_compare:
            # 在历史对比画面上直接重新画 → 开始一次全新的本次标记（基准不变）
            self.cur_mask = None
            self.markers = []
            self.rulers = []
            self.stats = {}
            self.actions = []
            self.finished = False
            self.loaded_compare = False
            self.set_stats("")
        if self.tool == "marker":
            self.marker_pts.append((x, y))
            self.anchor = (x, y)
            self.last_xy = (x, y)
            self.redraw_marker_preview()
            return
        if self.tool in ("hline", "vline"):
            if self.tool == "hline":
                self.place_ruler("h", y, x)
            else:
                self.place_ruler("v", x, y)
            return
        self.live_pts = [(x, y)]
        self.live_items = []
        self.preview_id = None
        self.last_xy = (x, y)
        if self.tool in ("brush", "eraser"):
            col = "#FFFFFF" if self.tool == "eraser" else self.cur_color
            r = self.cur_width / 2.0
            self.live_items.append(
                self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=col, outline=col, tags="live"))

    def on_motion(self, e):
        self.last_motion = (e.x, e.y)
        if self.tool == "marker" and self.marker_pts:
            self.last_xy = (e.x, e.y)
            self.redraw_marker_preview()
        elif self.tool in ("hline", "vline"):
            self.draw_ruler_preview(e.x, e.y)

    def on_drag(self, e):
        x, y = e.x, e.y
        if self.tool in ("hline", "vline"):
            return
        if self.tool == "marker":
            self.last_xy = (x, y)
            self.redraw_marker_preview()
            return
        if self.tool in ("brush", "eraser"):
            x0, y0 = self.last_xy
            if abs(x - x0) + abs(y - y0) < 2:
                return
            col = "#FFFFFF" if self.tool == "eraser" else self.cur_color
            self.live_items.append(
                self.canvas.create_line(x0, y0, x, y, fill=col, width=self.cur_width,
                                        capstyle=tk.ROUND, joinstyle=tk.ROUND, tags="live"))
            self.live_pts.append((x, y))
            self.last_xy = (x, y)
        elif self.tool in ("rect", "ellipse"):
            x0, y0 = self.live_pts[0]
            if self.preview_id is None:
                if self.tool == "rect":
                    self.preview_id = self.canvas.create_rectangle(
                        x0, y0, x, y, outline=self.cur_color, width=3, dash=(6, 4), tags="live")
                else:
                    self.preview_id = self.canvas.create_oval(
                        x0, y0, x, y, outline=self.cur_color, width=3, dash=(6, 4), tags="live")
            else:
                self.canvas.coords(self.preview_id, x0, y0, x, y)
        elif self.tool == "lasso":
            x0, y0 = self.last_xy
            if abs(x - x0) + abs(y - y0) < 3:
                return
            self.live_items.append(
                self.canvas.create_line(x0, y0, x, y, fill=self.cur_color, width=3, tags="live"))
            self.live_pts.append((x, y))
            self.last_xy = (x, y)

    def on_release(self, e):
        tool = self.tool
        x, y = e.x, e.y
        if tool == "marker":
            pts = self.marker_pts
            moved = self.anchor is not None and \
                abs(self.anchor[0] - x) + abs(self.anchor[1] - y) >= 6
            if pts and moved:
                if len(pts) == 1:
                    pts.append((x, y))
                else:
                    pts[-1] = (x, y)
                self.finish_marker()
            else:
                self.redraw_marker_preview()
            return
        if tool in ("hline", "vline"):
            return
        pts = self.live_pts
        dlog("release", tool, x, y, "npts", len(pts))
        ok = False
        if tool in ("brush", "eraser"):
            if pts:
                stroke = {"tool": tool, "pts": pts, "width": self.cur_width,
                          "color": self.cur_color if tool == "brush" else "#FFFFFF"}
                self.strokes.append(stroke)
                self.actions.append(("s", stroke))
                ok = True
        elif tool in ("rect", "ellipse"):
            if pts and abs(pts[0][0] - x) + abs(pts[0][1] - y) >= 6:
                stroke = {"tool": tool, "pts": [pts[0], [x, y]],
                          "width": self.cur_width, "color": self.cur_color}
                self.strokes.append(stroke)
                self.actions.append(("s", stroke))
                ok = True
        elif tool == "lasso":
            if len(pts) >= 3:
                stroke = {"tool": "lasso", "pts": pts, "width": self.cur_width,
                          "color": self.cur_color}
                self.strokes.append(stroke)
                self.actions.append(("s", stroke))
                ok = True
        self.canvas.delete("live")
        self.preview_id = None
        self.live_pts = []
        if ok:
            self.loaded_compare = False
            self.finished = False
            self.update_mask()
            self.refresh_view()
            if self.base_id is not None:
                self.set_tip("标记已修改，点【完成】重新生成轮廓并与基准对比。")
            else:
                self.set_tip("标记已更新，点【完成】生成醒目红框/红线并保存为基准。")

    def on_right_click(self, e):
        if self.tool == "marker" and self.marker_pts:
            self.finish_marker()

    def on_enter(self, e=None):
        if self.tool == "marker" and self.marker_pts:
            self.finish_marker()
        return "break"

    def on_backspace(self, e=None):
        if self.marker_pts:
            self.marker_pts.pop()
            if self.marker_pts:
                self.redraw_marker_preview()
            else:
                self.canvas.delete("live")
        return "break"

    def finish_marker(self, silent=False):
        pts = self.marker_pts
        self.marker_pts = []
        self.canvas.delete("live")
        clean = []
        for p in pts:
            if not clean or abs(p[0] - clean[-1][0]) + abs(p[1] - clean[-1][1]) >= 2:
                clean.append((int(p[0]), int(p[1])))
        if len(clean) < 2:
            return
        m = {"name": f"标记{len(self.markers) + 1}", "pts": clean,
             "len": round(marker_len(clean), 1)}
        self.markers.append(m)
        self.actions.append(("m", m))
        self.loaded_compare = False
        self.finished = False
        self.refresh_view()
        if not silent:
            if self.base_id is not None:
                self.set_tip(f"已添加 {m['name']}（长 {m['len']:.0f}px）。继续标记或点【完成】对比。")
            else:
                self.set_tip(f"已添加 {m['name']}（长 {m['len']:.0f}px）。继续标记，画完点【完成】保存为基准。")

    # ----- 显示与刷新 -----

    def update_mask(self):
        self.cur_mask = rasterize((self.W, self.H), self.strokes) if self.strokes else None

    def render_image(self, finished):
        base = self.base_mask
        cur = self.cur_mask
        if base is not None and cur is not None and np.array_equal(cur, base):
            cur = None
            finished = False
        mk_cmp = None
        rl_cmp = None
        if finished and self.base_id is not None:
            mk_cmp = analyze_markers(self.base_markers, self.markers)
            rl_cmp, _ = analyze_rulers(self.base_rulers, self.rulers, self.W, self.H)
        img, exp = compose_view((self.W, self.H), base, cur, finished=finished)
        img = render_rulers(img, self.base_rulers, self.rulers, rl_cmp)
        img = render_markers(img, self.base_markers, self.markers, mk_cmp)
        return img, exp, mk_cmp, rl_cmp

    def refresh_view(self):
        img, exp, mk_cmp, rl_cmp = self.render_image(self.finished)
        self.exp = exp
        self.last_img = img
        self.photo = ImageTk.PhotoImage(img)
        self.canvas.itemconfigure(self.bg_item, image=self.photo)
        self.canvas.tag_lower(self.bg_item)

    def set_tip(self, text, color="#10233F"):
        self.tip_lbl.config(text=text, fg=color)

    def set_stats(self, text, color="#1B2A41"):
        self.stat_lbl.config(text=text, fg=color)

    def stats_lines(self):
        st = self.stats
        if not st:
            return []
        lines = []
        area = st.get("area")
        if area:
            lines.append(f"基准（{area['base_date']}）：面积 {area['base_area']:,} 像素")
            lines.append(f"本次：面积 {area['cur_area']:,} 像素（{area['delta']:+,}，{area['pct']:+.1f}%）")
            gtxt = [f"{n}+{v}px" for n, v in zip(("左", "上", "右", "下"), area["grow"]) if v > 2]
            extra = ("；外扩：" + "、".join(gtxt)) if gtxt else "；外框未外扩"
            lines.append(f"超出基准范围的新增部分：{area['exp_area']:,} 像素{extra}")
        mk = st.get("markers") or []
        for it in mk:
            i = it["index"]
            b = it.get("base")
            c = it.get("cur")
            if b and c:
                s = f"标记{i}：基准 {it['base_len']:.0f}px → 本次 {it['cur_len']:.0f}px（{it['delta']:+.0f}px）"
                ends = it.get("ends") or []
                if ends:
                    s += "；" + "、".join(ends)
                if it.get("longer"):
                    s += "  ▲变长，扩大！"
                elif it.get("shorter"):
                    s += "  变短"
                else:
                    s += "  持平"
                lines.append(s)
            elif c:
                lines.append(f"标记{i}：本次新标 {it['cur_len']:.0f}px（基准里没有这条）")
            else:
                lines.append(f"基准标记{i}（{it['base_len']:.0f}px）：本次没标")
        rl = st.get("rulers") or []
        for it in rl:
            nm = it["name"]
            if it.get("base_coord") is not None and it.get("cur_coord") is not None:
                if it.get("changed"):
                    s = f"{nm}：{it['base_edge']} → {it['cur_edge']}（{it['delta']:+d}px，{it['dir']}）▲变化！"
                else:
                    s = f"{nm}：{it['cur_edge']}（坐标 {it['delta']:+d}px，持平）"
                lines.append(s)
            elif it.get("cur_coord") is not None:
                lines.append(f"{nm}：本次新放 {it['cur_edge']}（基准里没有这线）")
            else:
                lines.append(f"基准{nm}（{it['base_edge']}）：本次没放")
        spans = st.get("spans") or {}
        for key in ("h", "v"):
            sp = spans.get(key)
            if sp:
                if sp.get("changed"):
                    lines.append(f"{sp['label']}：基准 {sp['base']}px → 本次 {sp['cur']}px（{sp['delta']:+d}px）▲变化！")
                else:
                    lines.append(f"{sp['label']}：{sp['cur']}px（与基准持平）")
        if st.get("enlarged"):
            lines.append(f"结论：漏液有扩大/变化！（面积容差 {TOL}px、≥{MIN_EXPAND}px；线标记容差 {MARKER_TOL}px；尺线容差 {RULER_TOL}px）")
        else:
            lines.append(f"结论：未见明显扩大（面积容差 {TOL}px、≥{MIN_EXPAND}px；线标记 {MARKER_TOL}px；尺线 {RULER_TOL}px）")
        return lines

    # ----- 基准加载 -----

    def load_baseline(self):
        if not STATE_FILE.exists():
            return
        try:
            bid = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("baseline_id")
            if not bid:
                return
            d = DATA_DIR / str(bid)
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            mw, mh = meta.get("width"), meta.get("height")
            if mw and mh and (mw != self.W or mh != self.H):
                messagebox.showwarning(
                    "分辨率不一致",
                    "保存的基准是 {}x{}，当前屏幕是 {}x{}，坐标对不上，已暂停对比。\n"
                    "请把分辨率/缩放改回原来设置后再打开。".format(mw, mh, self.W, self.H),
                    parent=self.root)
                return
            mask = load_mask_of(bid)
            self.base_id = str(bid)
            self.base_meta = meta
            self.base_mask = mask
            self.base_bbox = meta.get("bbox")
            if mask is not None and mask.any() and not self.base_bbox:
                self.base_bbox = bbox_of(mask)
            self.base_markers = meta.get("markers") or []
            self.base_rulers = meta.get("rulers") or []
        except Exception:
            self.base_id = None
            self.base_meta = None
            self.base_mask = None
            self.base_bbox = None
            self.base_markers = []
            self.base_rulers = []

    # ----- 保存 -----

    def write_record(self, kind, mask, extra=None):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        d = DATA_DIR / self.session_id
        d.mkdir(parents=True, exist_ok=True)
        has_area = mask is not None and bool(mask.any())
        meta = {
            "id": self.session_id,
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "width": self.W,
            "height": self.H,
            "kind": kind,
            "area": int(mask.sum()) if has_area else 0,
            "bbox": bbox_of(mask) if has_area else None,
            "strokes": self.strokes,
            "markers": self.markers,
            "rulers": self.rulers,
        }
        if extra:
            meta.update(extra)
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        if has_area:
            Image.fromarray((mask.astype(np.uint8) * 255), "L").save(d / "mask.png")
        else:
            try:
                (d / "mask.png").unlink()
            except Exception:
                pass
        # 预览图
        if kind == "基准":
            pimg, _ = compose_view((self.W, self.H), base_mask=mask if has_area else None)
            pimg = render_rulers(pimg, self.rulers, None, None)
            bm = [{"name": m["name"], "pts": [list(p) for p in m["pts"]]} for m in self.markers]
            pimg = render_markers(pimg, bm, None, None)
        else:
            pimg, _ = compose_view((self.W, self.H), base_mask=self.base_mask,
                                   cur_mask=mask if has_area else None, finished=True)
            rl_cmp, _ = analyze_rulers(self.base_rulers, self.rulers, self.W, self.H)
            pimg = render_rulers(pimg, self.base_rulers, self.rulers, rl_cmp)
            cmp = analyze_markers(self.base_markers, self.markers)
            pimg = render_markers(pimg, self.base_markers, self.markers, cmp)
        pimg.save(d / "preview.png")
        return meta

    # ----- 按钮动作 -----

    def on_finish(self, event=None):
        if self.loaded_compare:
            messagebox.showinfo("提示", "当前显示的是【历史记录对比】画面。\n要标新的，请先点【清空】，然后重新画即可。",
                                parent=self.root)
            self.root.focus_force()
            return "break"
        # 还有没结束的线标记，先收尾
        if self.tool == "marker" and len(self.marker_pts) >= 2:
            self.finish_marker(silent=True)
        elif self.marker_pts:
            self.marker_pts = []
            self.canvas.delete("live")
        self.update_mask()
        mask = self.cur_mask
        has_area = mask is not None and bool(mask.any())
        has_mk = len(self.markers) > 0
        has_rl = len(self.rulers) > 0
        if not has_area and not has_mk and not has_rl:
            messagebox.showinfo("提示", "还没有画出任何标记。\n用 矩形/椭圆/套索/画笔 圈出漏液范围，\n或用【标记】标线长，用【横线/竖线】量离屏幕边的距离。",
                                parent=self.root)
            return "break"
        bbox = bbox_of(mask) if has_area else None

        if self.base_id is None:
            # ---- 首次：设为基准 ----
            self.base_mask = mask.copy() if has_area else None
            self.base_bbox = bbox
            self.base_markers = [{"name": m["name"], "pts": [list(p) for p in m["pts"]],
                                  "len": m["len"]} for m in self.markers]
            self.base_rulers = [dict(r) for r in self.rulers]
            meta = self.write_record("基准", mask, {"bbox": bbox})
            self.base_meta = meta
            self.base_id = self.session_id
            save_state(self.base_id)
            # 清空本次（已转为红色基准显示）
            self.strokes = []
            self.markers = []
            self.rulers = []
            self.actions = []
            self.cur_mask = None
            self.finished = False
            self.stats = {}
            self.set_stats("")
            self.refresh_view()
            what = []
            if has_area:
                what.append("醒目红框")
            if self.base_markers:
                what.append(f"{len(self.base_markers)} 条红线标记")
            if self.base_rulers:
                what.append(f"{len(self.base_rulers)} 条红色尺线")
            self.set_tip("✔ 已自动生成并保存为【首次基准】：" + "、".join(what) + "。\n"
                         "下次打开照着红色重描/重标一遍，点【完成】即可对比有没有扩大；历史记录可在【历史】里点“与基准对比”。", "#0A5C36")
        else:
            # ---- 对比 ----
            self.finished = True
            area_st = None
            if has_area and self.base_mask is not None and self.base_bbox:
                area_st = analyze(self.base_mask, self.base_bbox, mask, bbox,
                                  self.base_meta["time"][:16] if self.base_meta else "?")
            mk_cmp = analyze_markers(self.base_markers, self.markers)
            rl_cmp, spans = analyze_rulers(self.base_rulers, self.rulers, self.W, self.H)
            enlarged = bool(area_st and area_st["enlarged"]) or \
                any(it.get("longer") for it in mk_cmp if it.get("base") and it.get("cur")) or \
                any(it.get("changed") for it in rl_cmp if it.get("base_coord") is not None and it.get("cur_coord") is not None) or \
                any(sp.get("changed") for sp in spans.values())
            self.stats = {"area": area_st, "markers": mk_cmp, "rulers": rl_cmp,
                          "spans": spans, "enlarged": enlarged}
            self.write_record("对比", mask, {"bbox": bbox, "stats": self.stats,
                                            "compared_to": self.base_id})
            self.refresh_view()
            self.set_stats("\n".join(self.stats_lines()), "#C62828" if enlarged else "#1B5E20")
            self.set_tip("对比完成：红色虚线/红框＝基准，蓝色＝本次，橙色＝超出/变长/位置变化的部分。",
                         "#C62828" if enlarged else "#0A5C36")
        self.root.focus_force()
        return "break"

    def on_set_base(self):
        self.update_mask()
        mask = self.cur_mask
        has_area = mask is not None and bool(mask.any())
        has_mk = len(self.markers) > 0
        has_rl = len(self.rulers) > 0
        if self.loaded_compare or not (self.finished and (has_area or has_mk or has_rl)):
            messagebox.showinfo("提示", "请先点【完成】，生成本次标记后再设为基准。", parent=self.root)
            self.root.focus_force()
            return
        if self.base_id == self.session_id:
            messagebox.showinfo("提示", "本次标记已经是基准了。", parent=self.root)
            self.root.focus_force()
            return
        self.base_mask = mask.copy() if has_area else None
        self.base_bbox = bbox_of(mask) if has_area else None
        self.base_markers = [{"name": m["name"], "pts": [list(p) for p in m["pts"]],
                              "len": m["len"]} for m in self.markers]
        self.base_rulers = [dict(r) for r in self.rulers]
        meta = self.write_record("基准", mask, {"bbox": self.base_bbox})
        self.base_meta = meta
        self.base_id = self.session_id
        save_state(self.base_id)
        self.strokes = []
        self.markers = []
        self.rulers = []
        self.actions = []
        self.cur_mask = None
        self.finished = False
        self.stats = {}
        self.set_stats("")
        self.refresh_view()
        self.set_tip(f"★ 已把本次范围/线标记/尺线（{meta['time'][:16]}）设为新基准，已显示为红色。", "#0A5C36")
        self.root.focus_force()

    def on_undo(self, event=None):
        if self.marker_pts:
            self.marker_pts.pop()
            if self.marker_pts:
                self.redraw_marker_preview()
            else:
                self.canvas.delete("live")
            return "break"
        if not self.actions:
            return "break"
        kind, obj = self.actions.pop()
        if kind == "s":
            if self.strokes and self.strokes[-1] is obj:
                self.strokes.pop()
        elif kind == "m":
            if self.markers and self.markers[-1] is obj:
                self.markers.pop()
        elif kind == "r":
            if self.rulers and self.rulers[-1] is obj:
                self.rulers.pop()
        self.finished = False
        self.update_mask()
        self.refresh_view()
        self.set_stats("")
        self.set_tip("已撤销一步。" + ("点【完成】重新对比。" if self.base_id is not None else ""))
        return "break"

    def on_clear(self):
        if not self.strokes and not self.markers and not self.rulers and not self.marker_pts and not self.loaded_compare:
            return
        if messagebox.askokcancel("清空", "清空本次画的所有标记？（已保存的基准/记录不受影响）", parent=self.root):
            self.strokes = []
            self.markers = []
            self.rulers = []
            self.actions = []
            self.marker_pts = []
            self.loaded_compare = False
            self.finished = False
            self.stats = {}
            self.canvas.delete("live")
            self.update_mask()
            self.refresh_view()
            self.set_stats("")
            if self.base_id is not None:
                self.set_tip("已清空本次标记。请重新描出当前的漏液范围/线段/尺线，再点【完成】。")
            else:
                self.set_tip("已清空。请重新圈出漏液范围，再点【完成】。")
        self.root.focus_force()

    def on_export(self, event=None):
        if self.last_img is None:
            return "break"
        img = self.last_img.copy()
        lines = self.stats_lines() if self.stats else []
        if lines:
            img = draw_stats_box(img, lines)
        ts = time.strftime("%Y%m%d_%H%M%S")
        p = DATA_DIR / f"导出_{ts}.png"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        img.save(p)
        messagebox.showinfo("已导出", f"对比图已保存：\n{p}", parent=self.root)
        self.root.focus_force()
        return "break"

    def toggle_ui(self):
        self.ui_hidden = not self.ui_hidden
        if self.ui_hidden:
            self.bar.place_forget()
            self.panel.place_forget()
            self.ruler_frame.place_forget()
        else:
            self.bar.place(relx=0.5, y=8, anchor="n")
            self.panel.place(x=14, y=62, anchor="nw")
            if self.tool in ("hline", "vline"):
                self.ruler_frame.place(relx=1.0, x=-16, y=58, anchor="ne")

    def on_escape(self, event=None):
        if self.marker_pts:
            self.marker_pts = []
            self.canvas.delete("live")
            self.set_tip("已取消正在画的这条线标记。")
            return "break"
        return self.on_quit()

    def on_quit(self, event=None):
        unsaved = (self.strokes or self.markers or self.rulers or self.marker_pts) and not self.finished
        if unsaved:
            if not messagebox.askokcancel("退出", "当前标记还没点【完成】保存，确定退出？", parent=self.root):
                return "break"
        self.root.destroy()
        return "break"

    def apply_compare_record(self, r):
        """把历史记录 r 叠加到当前基准上直接对比（不需要重画）"""
        mw, mh = r.get("width"), r.get("height")
        if mw and mh and (mw != self.W or mh != self.H):
            messagebox.showwarning("分辨率不一致",
                                   f"这条记录是 {mw}x{mh}，和当前屏幕不一致，不能对比。", parent=self.root)
            return False
        mask = load_mask_of(r.get("id"))
        if mask is not None and mask.shape != (self.H, self.W):
            mask = None
        self.strokes = []
        self.actions = []
        self.marker_pts = []
        self.canvas.delete("live")
        self.cur_mask = mask if (mask is not None and mask.any()) else None
        self.markers = [{"name": m.get("name", ""), "pts": [list(p) for p in m.get("pts", [])],
                         "len": m.get("len", 0)} for m in (r.get("markers") or [])]
        self.rulers = [{"kind": rl.get("kind"), "coord": int(rl["coord"]),
                        "pos": int(rl.get("pos", self.W // 2 if rl.get("kind") == "h" else self.H // 2)),
                        "name": rl.get("name", ""),
                        "bar": int(rl.get("bar", RULER_BAR)), "thick": int(rl.get("thick", RULER_THICK))}
                       for rl in (r.get("rulers") or [])]
        self.loaded_compare = True
        self.finished = True
        cur_mask = self.cur_mask
        cur_bbox = r.get("bbox") or (bbox_of(cur_mask) if cur_mask is not None else None)
        area_st = None
        if cur_mask is not None and self.base_mask is not None and self.base_bbox:
            area_st = analyze(self.base_mask, self.base_bbox, cur_mask, cur_bbox,
                              self.base_meta["time"][:16] if self.base_meta else "?")
        mk_cmp = analyze_markers(self.base_markers, self.markers)
        rl_cmp, spans = analyze_rulers(self.base_rulers, self.rulers, self.W, self.H)
        enlarged = bool(area_st and area_st["enlarged"]) or \
            any(it.get("longer") for it in mk_cmp if it.get("base") and it.get("cur")) or \
            any(it.get("changed") for it in rl_cmp
                if it.get("base_coord") is not None and it.get("cur_coord") is not None) or \
            any(sp.get("changed") for sp in spans.values())
        self.stats = {"area": area_st, "markers": mk_cmp, "rulers": rl_cmp,
                      "spans": spans, "enlarged": enlarged}
        self.refresh_view()
        self.set_stats("\n".join(self.stats_lines()), "#C62828" if enlarged else "#1B5E20")
        base_t = self.base_meta["time"][:16] if self.base_meta else "?"
        self.set_tip(f"【历史对比】基准 {base_t}  ↔  所选记录 {r.get('time', '')[:16]}"
                     f"（红＝基准，蓝＝所选记录，橙＝超出/变长/位置变化）。\n"
                     f"要标新的，请先点【清空】再重新画。",
                     "#C62828" if enlarged else "#0A5C36")
        return True

    def on_history(self):
        recs = scan_records()
        win = tk.Toplevel(self.root)
        win.title("历史记录")
        win.attributes("-topmost", True)
        win.geometry("900x470+110+130")
        win.configure(bg="#F4F7FC")
        tk.Label(win, text="① 选中一条记录点【设为基准】；② 再选中另一条点【与基准对比】，直接叠加到基准上看变化：",
                 bg="#F4F7FC", font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        lb = tk.Listbox(win, font=("Microsoft YaHei UI", 11), activestyle="none")
        lb.pack(fill="both", expand=True, padx=12, pady=4)
        if not recs:
            lb.insert("end", "（还没有任何记录）")
        for r in recs:
            mark = "★基准  " if r.get("id") == self.base_id else "        "
            nm = len(r.get("markers") or [])
            nr = len(r.get("rulers") or [])
            area = r.get("area", 0)
            extra = f"面积 {area:,} 像素" + (f" / {nm}条线标记" if nm else "") + (f" / {nr}条尺线" if nr else "")
            lb.insert("end", f"{mark}{r.get('time', '')}   {extra}   [{r.get('kind', '')}]")

        def chosen():
            sel = lb.curselection()
            if not sel or not recs:
                return None
            return recs[sel[0]]

        def do_set_base():
            r = chosen()
            if r is None:
                return
            if (self.strokes or self.markers or self.rulers or self.marker_pts or self.loaded_compare) \
                    and not messagebox.askokcancel(
                        "切换基准", "切换基准会清空当前画布上还没保存为基准的标记，继续？", parent=win):
                return
            mw, mh = r.get("width"), r.get("height")
            if mw and mh and (mw != self.W or mh != self.H):
                messagebox.showwarning("分辨率不一致",
                                       f"这条记录是 {mw}x{mh}，和当前屏幕不一致，不能作为基准。", parent=win)
                return
            mask = load_mask_of(r.get("id"))
            self.base_id = r["id"]
            self.base_meta = r
            self.base_mask = mask
            self.base_bbox = r.get("bbox")
            if mask is not None and mask.any() and not self.base_bbox:
                self.base_bbox = bbox_of(mask)
            self.base_markers = r.get("markers") or []
            self.base_rulers = r.get("rulers") or []
            save_state(self.base_id)
            self.strokes = []
            self.markers = []
            self.rulers = []
            self.actions = []
            self.marker_pts = []
            self.loaded_compare = False
            self.finished = False
            self.cur_mask = None
            self.stats = {}
            self.canvas.delete("live")
            self.set_stats("")
            self.refresh_view()
            self.set_tip(f"【对比模式】已切换基准：{r['time'][:16]}（红色）。\n"
                         f"可以现在重描一遍点【完成】；也可以在【历史】里选另一条点“与基准对比”。")
            win.destroy()
            self.root.focus_force()

        def do_compare():
            r = chosen()
            if r is None:
                messagebox.showinfo("提示", "请先在列表里选中一条要对比的记录。", parent=win)
                return
            if self.base_id is None or self.base_meta is None:
                messagebox.showinfo("提示", "还没有基准。请先选一条记录点【设为基准】，再选另一条来对比。", parent=win)
                return
            if r.get("id") == self.base_id:
                messagebox.showinfo("提示", "所选就是基准本身，请选另一条记录来对比。", parent=win)
                return
            if self.apply_compare_record(r):
                win.destroy()
                self.root.focus_force()

        def do_delete():
            r = chosen()
            if r is None:
                return
            if r["id"] == self.session_id:
                messagebox.showinfo("提示", "不能删除当前正在编辑的这条记录。", parent=win)
                return
            if not messagebox.askokcancel("删除", f"删除记录 {r['time']} ？", parent=win):
                return
            shutil.rmtree(DATA_DIR / str(r["id"]), ignore_errors=True)
            if r["id"] == self.base_id:
                self.base_id = None
                self.base_meta = None
                self.base_mask = None
                self.base_bbox = None
                self.base_markers = []
                self.base_rulers = []
                try:
                    STATE_FILE.unlink()
                except Exception:
                    pass
                self.refresh_view()
            win.destroy()
            self.on_history()
            self.root.focus_force()

        lb.bind("<Double-Button-1>", lambda e: do_compare())
        btns = tk.Frame(win, bg="#F4F7FC")
        btns.pack(fill="x", padx=12, pady=8)
        tk.Button(btns, text="设为基准", command=do_set_base, font=("Microsoft YaHei UI", 10, "bold"),
                  bg="#1565FF", fg="white", relief="flat", padx=14, pady=6, takefocus=0).pack(side="left")
        tk.Button(btns, text="与基准对比", command=do_compare, font=("Microsoft YaHei UI", 10, "bold"),
                  bg="#0A8F55", fg="white", relief="flat", padx=14, pady=6, takefocus=0).pack(side="left", padx=8)
        tk.Button(btns, text="删除记录", command=do_delete, font=("Microsoft YaHei UI", 10),
                  bg="#E53935", fg="white", relief="flat", padx=14, pady=6, takefocus=0).pack(side="left")
        tk.Button(btns, text="关闭", command=win.destroy, font=("Microsoft YaHei UI", 10),
                  bg="#607D8B", fg="white", relief="flat", padx=14, pady=6, takefocus=0).pack(side="right")


def main():
    enable_dpi_awareness()
    root = tk.Tk()
    root.overrideredirect(True)
    W, H = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{W}x{H}+0+0")
    root.attributes("-topmost", True)
    App(root, W, H)
    root.after(150, root.focus_force)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        try:
            (APP_DIR / "出错日志.txt").write_text(err, encoding="utf-8")
        except Exception:
            pass
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("程序出错", err)
        except Exception:
            pass