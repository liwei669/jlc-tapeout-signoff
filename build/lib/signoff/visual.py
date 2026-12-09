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


def render_finding_crops(
    conn: ArtworkConnectivity,
    findings: list[Finding],
    out_dir: str | Path,
    *,
    limit: int = 12,
    half_mm: float = 3.0,
    zoom: int = 4,
    severities: tuple[str, ...] = ("blocker", "error"),
) -> list[dict]:
    """为每条 blocker/error 生成一张放大定位图，返回清单（供 HTML 报告内嵌引用）。

    与整板图不同，这里按 0.05mm 栅格原始分辨率裁窗再放大，0.2mm 的层偏、单条细线短路
    都能看清形状；图上画十字与红圈标出问题点，左上角写代码与位号引脚。
    """
    tr = conn.transform
    if tr is None:
        return []
    top = conn.masks.get("top")
    bot = conn.masks.get("bottom")
    selected = [
        f for f in findings
        if f.severity in severities and f.x is not None and f.y is not None
    ]
    selected.sort(key=lambda f: (-SEVERITY_ORDER.get(f.severity, 0), f.code, f.refdes, f.pin))
    selected = selected[:limit]
    if not selected:
        return []

    crops_dir = Path(out_dir) / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)
    font, _cjf = _font(15)
    results: list[dict] = []
    for index, finding in enumerate(selected, start=1):
        cx, cy = tr.to_px(float(finding.x), float(finding.y))
        half = max(8, int(round(half_mm / tr.res)))
        x0 = max(0, int(cx) - half)
        x1 = min(tr.width, int(cx) + half)
        y0 = max(0, int(cy) - half)
        y1 = min(tr.height, int(cy) + half)
        if x1 - x0 < 16 or y1 - y0 < 16:
            continue
        h_sub, w_sub = y1 - y0, x1 - x0
        array = np.full((h_sub, w_sub, 3), 255, dtype=np.uint8)
        t_mask = np.zeros((h_sub, w_sub), dtype=bool)
        b_mask = np.zeros((h_sub, w_sub), dtype=bool)
        if top is not None:
            t_mask = top[y0:y1, x0:x1]
        if bot is not None:
            b_mask = bot[y0:y1, x0:x1]
        array[t_mask] = (214, 40, 40)
        array[b_mask] = (40, 79, 200)
        array[t_mask & b_mask] = (140, 60, 160)

        # 按网络关系重着色铜：与问题同网络的铜画绿，短路桥接出来的那块铜画品红。
        # 这样看图不用再对照坐标，一眼能看出"哪块铜是同网络的、哪块是短路后才连起来的"。
        ref_tokens = {
            token.strip()
            for token in (finding.net or "").replace("+", ",").replace("/", ",").split(",")
            if token.strip()
        }
        same_net_nodes: set[int] = set()
        short_nodes: set[int] = set()
        for node, label in conn.node_label.items():
            name = (label or "").strip()
            if not name:
                continue
            if name.startswith("SHORT(") and name.endswith(")"):
                inner = {part.strip() for part in name[6:-1].split("+") if part.strip()}
                if ref_tokens & inner:
                    short_nodes.add(node)
                continue
            if ref_tokens and name in ref_tokens:
                same_net_nodes.add(node)
        if ref_tokens and (same_net_nodes or short_nodes):
            for layer_name, mask_crop, same_color, short_color in (
                ("top", t_mask, (30, 165, 70), (225, 30, 200)),
                ("bottom", b_mask, (8, 125, 100), (225, 30, 200)),
            ):
                labels_full = conn.labels.get(layer_name)
                if labels_full is None or labels_full.size == 0:
                    continue
                labels_crop = labels_full[y0:y1, x0:x1]
                if same_net_nodes:
                    same_mask = np.isin(labels_crop, list(same_net_nodes)) & mask_crop
                    array[same_mask] = same_color
                if short_nodes:
                    short_mask = np.isin(labels_crop, list(short_nodes)) & mask_crop
                    array[short_mask] = short_color

        img = Image.fromarray(array).resize((w_sub * zoom, h_sub * zoom), Image.NEAREST)
        draw = ImageDraw.Draw(img)

        # 焊盘点位标记：同网络=绿、异网络=橙、网络未知=灰；近距离的再标位号.引脚 + 网络名。
        # 注意这里只画中心标记，不画 IPC 焊盘尺寸——IPC-356 的测试点焊盘常被放大，
        # 按它画框会把 0.3mm 的 QFN 脚画成 1.5mm 宽，反而误导。
        near_font, _ = _font(12)
        net_font, _ = _font(11)
        pad_labels: list[tuple[float, float, str, str]] = []
        for pad in conn.pads.pads:
            px, py = tr.to_px(pad.x, pad.y)
            if not (x0 <= px < x1 and y0 <= py < y1):
                continue
            color = (110, 110, 110)
            if ref_tokens:
                color = (0, 145, 60) if pad.net in ref_tokens else (225, 120, 0)
            zpx, zpy = (px - x0) * zoom, (py - y0) * zoom
            mark = 5
            draw.rectangle((zpx - mark, zpy - mark, zpx + mark, zpy + mark), outline=color, width=2)
            distance = ((pad.x - finding.x) ** 2 + (pad.y - finding.y) ** 2) ** 0.5
            if distance <= 1.5:
                net_text = (pad.net or "").strip()
                pad_labels.append((zpx + mark + 2, zpy - 12, f"{pad.refdes}.{pad.pin}", net_text))
        for left, top_px, text, net_text in pad_labels[:16]:
            box_pad = draw.textbbox((left, top_px), text, font=near_font)
            draw.rectangle(
                (box_pad[0] - 2, box_pad[1] - 1, box_pad[2] + 2, box_pad[3] + 1),
                fill=(255, 255, 255),
                outline=(200, 200, 200),
            )
            draw.text((left, top_px), text, fill=(40, 40, 40), font=near_font)
            if net_text:
                # 网络名单独画在引脚名下方，字号更小、颜色跟随网络关系色，避免和位号混淆
                net_box = draw.textbbox((left, top_px + 16), net_text, font=net_font)
                draw.rectangle(
                    (net_box[0] - 2, net_box[1] - 1, net_box[2] + 2, net_box[3] + 1),
                    fill=(255, 255, 255),
                    outline=(200, 200, 200),
                )
                net_color = (0, 120, 50) if net_text in ref_tokens else (185, 95, 0)
                if not ref_tokens:
                    net_color = (80, 80, 80)
                draw.text((left, top_px + 16), net_text, fill=net_color, font=net_font)

        zx, zy = (cx - x0) * zoom, (cy - y0) * zoom
        radius = 18
        draw.ellipse((zx - radius, zy - radius, zx + radius, zy + radius), outline=(200, 0, 0), width=3)
        draw.line((zx - radius - 10, zy, zx + radius + 10, zy), fill=(200, 0, 0), width=1)
        draw.line((zx, zy - radius - 10, zx, zy + radius + 10), fill=(200, 0, 0), width=1)
        label = f"{finding.code} {finding.refdes}.{finding.pin}".strip().rstrip(".")
        net_name = (finding.net or "").strip()
        if net_name:
            label = f"{label}  {net_name}"
        coord = f"({finding.x:.2f}, {finding.y:.2f})mm"
        box = draw.textbbox((8, 8), label, font=font)
        draw.rectangle((4, 4, box[2] + 8, box[3] + 6), fill=(255, 255, 255), outline=(180, 180, 180))
        draw.text((8, 8), label, fill=(20, 20, 20), font=font)
        box2 = draw.textbbox((8, box[3] + 10), coord, font=font)
        draw.rectangle((4, box[3] + 8, box2[2] + 8, box2[3] + 6), fill=(255, 255, 255), outline=(180, 180, 180))
        draw.text((8, box[3] + 10), coord, fill=(60, 60, 60), font=font)
        if ref_tokens and (same_net_nodes or short_nodes):
            legend_lines = [
                "铜 绿=同网络 品红=短路铜 红/蓝=其它网络",
                "焊盘点 绿=同网络 橙=异网络 灰=网络未知",
            ]
        elif ref_tokens:
            legend_lines = ["焊盘点 绿=同网络 橙=异网络 灰=网络未知"]
        else:
            legend_lines = ["焊盘点 灰=网络未知"]
        widths = [draw.textbbox((0, 0), line, font=near_font)[2] for line in legend_lines]
        line_h = 18
        box_w = max(widths)
        box_h = line_h * len(legend_lines)
        lx = img.width - box_w - 14
        ly = img.height - box_h - 10
        draw.rectangle((lx - 4, ly - 4, lx + box_w + 4, ly + box_h + 2), fill=(255, 255, 255), outline=(180, 180, 180))
        for offset, line in enumerate(legend_lines):
            draw.text((lx, ly + offset * line_h), line, fill=(60, 60, 60), font=near_font)
        path = crops_dir / f"crop-{index:02d}.png"
        img.save(path)
        results.append(
            {
                "severity": finding.severity,
                "code": finding.code,
                "refdes": finding.refdes,
                "pin": finding.pin,
                "net": finding.net,
                "x": finding.x,
                "y": finding.y,
                "message": finding.message,
                "file": f"crops/{path.name}",
            }
        )
    return results