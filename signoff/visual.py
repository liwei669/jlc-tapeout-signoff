"""证据图：把 artwork 连通性、焊盘落点与问题位置画成一张可放进报告/视频的 PNG。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .models import SEVERITY_ORDER, Finding
from .raster import ArtworkConnectivity

_CJK_FONTS = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def _font(size: int = 12):
    """找一个能显示中文的字体；找不到就退回默认字体（此时图例只用 ASCII）。"""
    for path in _CJK_FONTS:
        try:
            if Path(path).exists():
                return ImageFont.truetype(path, size), True
        except OSError:
            continue
    return ImageFont.load_default(), False


def _downscale(conn: ArtworkConnectivity, max_px: int) -> int:
    tr = conn.transform
    if tr is None:
        return 1
    return max(1, int(np.ceil(max(tr.width, tr.height) / float(max_px))))


def render_board(
    conn: ArtworkConnectivity,
    out_png: str | Path,
    *,
    max_px: int = 1600,
    findings: list[Finding] | None = None,
    title: str = "",
) -> str:
    tr = conn.transform
    if tr is None:
        raise ValueError("连通性结果没有栅格变换信息")
    step = _downscale(conn, max_px)
    w = (tr.width + step - 1) // step
    h = (tr.height + step - 1) // step
    img = Image.new("RGB", (w, h), (255, 255, 255))
    px = img.load()

    top = conn.masks.get("top")
    bot = conn.masks.get("bottom")
    if top is not None:
        top_s = top[::step, ::step]
    else:
        top_s = np.zeros((h, w), dtype=bool)
    if bot is not None:
        bot_s = bot[::step, ::step]
    else:
        bot_s = np.zeros((h, w), dtype=bool)
    # 顶层红、底层蓝、双层紫
    for y in range(h):
        for x in range(w):
            t = bool(top_s[y, x]) if y < top_s.shape[0] and x < top_s.shape[1] else False
            b = bool(bot_s[y, x]) if y < bot_s.shape[0] and x < bot_s.shape[1] else False
            if t and b:
                px[x, y] = (150, 90, 160)
            elif t:
                px[x, y] = (235, 120, 120)
            elif b:
                px[x, y] = (120, 140, 235)

    d = ImageDraw.Draw(img)

    # 焊盘：绿色=在 artwork 上找到铜，灰色=没找到
    for pad in conn.pads.pads:
        sx, sy = tr.to_px(pad.x, pad.y)
        cx, cy = sx / step, sy / step
        r = max(2.0, (max(pad.w, pad.h) / 2.0) / tr.res / step)
        if pad.key in conn.pad_node:
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(20, 110, 40), width=1)
        else:
            d.line((cx - r, cy - r, cx + r, cy + r), fill=(120, 120, 120), width=1)
            d.line((cx - r, cy + r, cx + r, cy - r), fill=(120, 120, 120), width=1)

    # 问题标记
    if findings:
        for f in sorted(findings, key=lambda x: -SEVERITY_ORDER.get(x.severity, 0)):
            if f.x is None or f.y is None:
                continue
            sx, sy = tr.to_px(f.x, f.y)
            cx, cy = sx / step, sy / step
            color = (200, 0, 0) if f.severity in {"blocker", "error"} else (200, 140, 0)
            rad = 9
            d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=color, width=2)
            d.line((cx - rad - 4, cy, cx + rad + 4, cy), fill=color, width=1)
            d.line((cx, cy - rad - 4, cx, cy + rad + 4), fill=color, width=1)

    # 图例
    font, cjk = _font(13)
    if cjk:
        line1 = f"{title or 'Artwork'}  顶层=红 底层=蓝 双层=紫"
        line2 = f"栅格 {tr.res:.3f}mm  焊盘 {len(conn.pads.pads)}  连通块 {len(conn.node_pads)}"
    else:
        line1 = f"{title or 'Artwork'}  top=red bottom=blue both=purple"
        line2 = f"grid {tr.res:.3f}mm  pads {len(conn.pads.pads)}  nodes {len(conn.node_pads)}"
    box = d.textbbox((8, 8), line1, font=font)
    box2 = d.textbbox((8, box[3] + 6), line2, font=font)
    d.rectangle((4, 4, max(box[2], box2[2]) + 8, box2[3] + 4), fill=(255, 255, 255), outline=(180, 180, 180))
    d.text((8, 8), line1, fill=(30, 30, 30), font=font)
    d.text((8, box[3] + 6), line2, fill=(60, 60, 60), font=font)

    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return str(out)