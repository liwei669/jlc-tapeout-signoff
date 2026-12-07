"""一页式签核单（PDF）：把结论、规模、问题清单、板面图与定位图拼成一页。

为什么要 PDF：硬件团队评审时要签字归档，JSON/HTML 不便于打印传阅，一页 A4 能直接进
项目文件夹。内容与 `report.json` / `index.html` 完全同源，不额外算任何指标。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from .models import Report
from .visual import _font

PAGE_W, PAGE_H = 1240, 1754  # A4 @150dpi
MARGIN = 48
INK = (31, 35, 40)
MUTED = (87, 96, 106)
LINE = (208, 215, 222)
VERDICT_COLORS = {
    "PASS": (26, 127, 55),
    "PASS_WITH_WARNINGS": (154, 103, 0),
    "FAIL": (207, 34, 46),
    "UNKNOWN": (87, 96, 106),
}
SEVERITY_COLORS = {
    "blocker": (207, 34, 46),
    "error": (207, 34, 46),
    "warn": (154, 103, 0),
    "info": (87, 96, 106),
}


def _text(draw: ImageDraw.ImageDraw, xy, text: str, font, fill=INK) -> None:
    draw.text(xy, text, font=font, fill=fill)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for char in text:
        trial = current + char
        if draw.textlength(trial, font=font) > max_width and current:
            lines.append(current)
            current = char
        else:
            current = trial
    if current:
        lines.append(current)
    return lines or [""]


def _fit_image(path: str | Path | None, max_w: int, max_h: int) -> Image.Image | None:
    if not path:
        return None
    try:
        img = Image.open(path)
        img.load()
    except (OSError, ValueError):
        return None
    img = img.convert("RGB")
    scale = min(max_w / img.width, max_h / img.height, 1.0)
    return img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)


def _scale_line(report: Report) -> str:
    stats = report.stats or {}
    parts = []
    if stats.get("s1_nets") is not None:
        parts.append(f"网络 {stats['s1_nets']}")
    if stats.get("s1_pins") is not None:
        parts.append(f"引脚 {stats['s1_pins']}")
    if stats.get("pcb_pads") is not None:
        parts.append(f"焊盘 {stats['pcb_pads']}")
    if stats.get("cpl_placements") is not None:
        parts.append(f"贴片点 {stats['cpl_placements']}")
    coverage = stats.get("ipc_coverage")
    if isinstance(coverage, (int, float)):
        parts.append(f"IPC 覆盖 {coverage * 100:.1f}%")
    artwork = stats.get("artwork") or {}
    if isinstance(artwork, dict) and artwork.get("nodes") is not None:
        parts.append(f"artwork 连通块 {artwork['nodes']}")
    return "　".join(parts)


def render_signoff_pdf(
    report: Report,
    out_path: str | Path,
    *,
    board_png: str | Path | None = None,
    crops: list[dict] | None = None,
    max_findings: int = 14,
) -> str:
    """把一次签核渲染成一页 A4 PDF，返回文件路径。"""
    font_title, _ = _font(40)
    font_h2, _ = _font(24)
    font_body, _ = _font(20)
    font_small, _ = _font(16)
    font_tiny, _ = _font(14)

    page = Image.new("RGB", (PAGE_W, PAGE_H), (255, 255, 255))
    draw = ImageDraw.Draw(page)

    # 页眉：标题 + 结论徽标
    y = MARGIN
    _text(draw, (MARGIN, y), "投板签核单（Tapeout Sign-off）", font_title)
    y += 56
    _text(draw, (MARGIN, y), f"工程：{report.project}", font_h2)
    generated = report.generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    generated_text = f"生成时间：{generated}"
    draw.text((PAGE_W - MARGIN - draw.textlength(generated_text, font=font_small), y + 4), generated_text, font=font_small, fill=MUTED)
    y += 36

    counts = report.counts()
    verdict = report.verdict
    color = VERDICT_COLORS.get(verdict, MUTED)
    badge_text = f" {verdict} "
    badge_w = draw.textlength(badge_text, font=font_body) + 20
    draw.rounded_rectangle((MARGIN, y, MARGIN + badge_w, y + 32), radius=16, fill=color)
    draw.text((MARGIN + 10, y + 7), badge_text.strip(), font=font_body, fill=(255, 255, 255))
    counts_text = "　".join(f"{k}={v}" for k, v in sorted(counts.items())) or "无问题"
    _text(draw, (MARGIN + badge_w + 16, y + 7), f"问题：{counts_text}", font=font_body)
    y += 52

    scale_line = _scale_line(report)
    if scale_line:
        _text(draw, (MARGIN, y), scale_line, font=font_small, fill=MUTED)
        y += 30

    draw.line((MARGIN, y, PAGE_W - MARGIN, y), fill=LINE, width=1)
    y += 18

    # 板面图
    board = _fit_image(board_png, PAGE_W - 2 * MARGIN, 500)
    if board is not None:
        _text(draw, (MARGIN, y), "板面图（顶层红 / 底层蓝 / 双层紫）", font=font_h2)
        y += 30
        page.paste(board, (MARGIN, y))
        y += board.height + 14

    # 问题清单
    _text(draw, (MARGIN, y), f"问题清单（最多列 {max_findings} 条，其余见 report.json）", font=font_h2)
    y += 30
    findings = [f for f in report.findings if f.severity in {"blocker", "error"}]
    findings += [f for f in report.findings if f.severity in {"warn", "info"}]
    if not findings:
        _text(draw, (MARGIN, y), "没有发现问题。", font=font_body)
        y += 30
    for finding in findings[:max_findings]:
        dot = SEVERITY_COLORS.get(finding.severity, MUTED)
        draw.ellipse((MARGIN, y + 8, MARGIN + 10, y + 18), fill=dot)
        loc = f"{finding.refdes}.{finding.pin}" if finding.refdes else "-"
        coord = f"@({finding.x:.3f}, {finding.y:.3f})" if finding.x is not None else ""
        head = f"{finding.severity:7} {finding.code:26} {loc:12} {coord}"
        _text(draw, (MARGIN + 18, y), head, font=font_small)
        y += 20
        for line in _wrap(draw, finding.message, font_tiny, PAGE_W - 2 * MARGIN - 18)[:2]:
            _text(draw, (MARGIN + 18, y), line, font=font_tiny, fill=MUTED)
            y += 16
        if y > PAGE_H - 430:
            break

    # 定位图（最多 3 张）
    if crops:
        remaining = PAGE_H - MARGIN - y
        if remaining > 240:
            _text(draw, (MARGIN, y + 6), "问题定位图（放大 4 倍；焊盘点 绿=同网络 橙=异网络）", font=font_h2)
            y += 36
            page_dir = Path(out_path).resolve().parent
            shown = crops[:3]
            cols = max(1, len(shown))
            gap = 20
            card_w = (PAGE_W - 2 * MARGIN - gap * (cols - 1)) // cols
            card_h = min(420, PAGE_H - MARGIN - y - 60)
            for index, item in enumerate(shown):
                raw = item.get("file")
                if not raw:
                    continue
                crop_path = Path(raw)
                if not crop_path.is_absolute():
                    crop_path = page_dir / crop_path
                image = _fit_image(crop_path, card_w, card_h)
                if image is None:
                    continue
                x = MARGIN + index * (card_w + gap)
                page.paste(image, (x, y))
                draw.rectangle((x, y, x + image.width, y + image.height), outline=LINE)
                caption = f"{item.get('code', '')} {item.get('refdes', '')}.{item.get('pin', '')}".strip()
                _text(draw, (x, y + image.height + 6), caption, font=font_tiny, fill=MUTED)
            y += card_h + 30

    # 输入文件与哈希：留白处放最硬的证据（文件级 SHA256，可离线复核）
    if report.inputs and PAGE_H - MARGIN - y > 200:
        _text(draw, (MARGIN, y + 4), "输入文件与 SHA256（前 16 位）", font=font_h2)
        y += 34
        for name in sorted(report.inputs)[:10]:
            meta = report.inputs[name]
            if not isinstance(meta, dict):
                continue
            sha = str(meta.get("sha256", ""))[:16]
            size = meta.get("size")
            size_text = f"{size} B" if isinstance(size, int) else ""
            line = f"{name:24} {sha}  {size_text}"
            _text(draw, (MARGIN, y), line, font=font_tiny, fill=MUTED)
            y += 18

    # 页脚
    footer = (
        "本报告校验制造文件与设计源的一致性，不替代嘉立创官方 DRC/ERC；"
        "判定逻辑与 CLI / MCP 完全一致，逐条证据见同目录 report.json、index.html 与 crops/。"
    )
    footer_y = PAGE_H - MARGIN - 40
    draw.line((MARGIN, footer_y - 10, PAGE_W - MARGIN, footer_y - 10), fill=LINE, width=1)
    for line in _wrap(draw, footer, font_tiny, PAGE_W - 2 * MARGIN):
        _text(draw, (MARGIN, footer_y), line, font=font_tiny, fill=MUTED)
        footer_y += 15

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    page.save(out, "PDF", resolution=150.0)
    return str(out)
