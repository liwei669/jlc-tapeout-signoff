"""证据报告：把判定渲染成可复核的 JSON / Markdown / HTML。"""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .models import SEVERITY_ORDER, Report

SEVERITY_LABEL = {
    "blocker": "阻断",
    "error": "错误",
    "warn": "警告",
    "info": "提示",
}


def _sorted_findings(report: Report):
    return sorted(report.findings, key=lambda f: (-SEVERITY_ORDER.get(f.severity, 0), f.code, f.refdes, f.pin))


def render_markdown(report: Report) -> str:
    lines: list[str] = []
    counts = report.counts()
    lines.append(f"# 投板签核报告：{report.project}")
    lines.append("")
    lines.append(f"- 结论：**{report.verdict}**")
    lines.append(f"- 生成时间：{report.generated_at}")
    lines.append(
        "- 问题统计："
        + "，".join(f"{SEVERITY_LABEL.get(k, k)} {v}" for k, v in sorted(counts.items(), key=lambda kv: -SEVERITY_ORDER.get(kv[0], 0)))
        if counts
        else "- 问题统计：无"
    )
    lines.append("")
    # 覆盖率首屏：先说清"这次检查覆盖了多少"，避免读者把"没查"当成"没问题"
    stats = report.stats or {}
    coverage_rows: list[tuple[str, str]] = []
    art = stats.get("artwork") or {}
    subset = stats.get("s1_board_subset") or {}
    if art:
        coverage_rows.append(("物理连通性(artwork)", f"分辨率 {art.get('resolution_mm')} mm，层数 {len(art.get('layers') or {})}"))
    gate = stats.get("artwork_gate_reason")
    if gate:
        coverage_rows.append(("artwork 置信度", f"已降级（{gate}），需人工复核铺铜"))
    if subset.get("nets_in_board"):
        coverage_rows.append(
            ("源侧 S1↔S2", f"按板裁剪：{subset.get('nets_in_board')}/{subset.get('nets_total')} 个网络完全落在本板")
        )
    elif stats.get("s1_nets"):
        coverage_rows.append(("源侧 S1↔S2", f"S1 {stats.get('s1_nets')} 网络 / S2 {stats.get('pcb_pads')} 焊盘"))
    ipc_cov = stats.get("ipc_coverage")
    if isinstance(ipc_cov, dict) and ipc_cov.get("ratio") is not None:
        coverage_rows.append(("IPC-356 覆盖率", f"{ipc_cov.get('ratio') * 100:.1f}%（只对交集负责）"))
    elif isinstance(ipc_cov, (int, float)):
        coverage_rows.append(("IPC-356 覆盖率", f"{float(ipc_cov) * 100:.1f}%（只对交集负责）"))
    if coverage_rows:
        lines.append("## 本次覆盖范围")
        lines.append("")
        lines.append("| 检查面 | 覆盖情况 |")
        lines.append("| --- | --- |")
        for name, detail in coverage_rows:
            lines.append(f"| {name} | {detail} |")
        lines.append("")
    checklist = report.release_checklist() if hasattr(report, "release_checklist") else []
    if checklist:
        lines.append("## 放行清单（能不能投）")
        lines.append("")
        lines.append("| 检查项 | 状态 | 说明 |")
        lines.append("| --- | --- | --- |")
        for item in checklist:
            lines.append(f"| {item['item']} | {item['status']} | {item['detail']} |")
        lines.append("")
    if report.stats:
        lines.append("## 输入与规模")
        lines.append("")
        lines.append("| 项 | 值 |")
        lines.append("|---|---|")
        for key, value in report.stats.items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            lines.append(f"| {key} | {value} |")
        lines.append("")

    if report.unjudged:
        lines.append("## 不可判项（这次判不了，需人工确认；不等于通过）")
        lines.append("")
        for item in report.unjudged:
            lines.append(
                f"- **{item.get('code', '')}**（范围：{item.get('scope', '')}）：{item.get('reason', '')}"
            )
        lines.append("")

    lines.append("## 判定明细")
    lines.append("")
    findings = _sorted_findings(report)
    if not findings:
        lines.append("没有发现问题。")
    else:
        lines.append("| 级别 | 代码 | 网络 | 位号 | 引脚 | 坐标(mm) | 层 | 说明 | 期望 | 实际 |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for f in findings:
            coord = f"{f.x:.3f}, {f.y:.3f}" if f.x is not None and f.y is not None else ""
            lines.append(
                "| "
                + " | ".join(
                    [
                        SEVERITY_LABEL.get(f.severity, f.severity),
                        f.code,
                        f.net,
                        f.refdes,
                        f.pin,
                        coord,
                        f.layer,
                        f.message.replace("|", "\\|"),
                        f.expected.replace("|", "\\|"),
                        f.actual.replace("|", "\\|"),
                    ]
                )
                + " |"
            )
    lines.append("")

    # 按根因聚合：同一代码的几十条结论通常是一个根因（坐标锚点、拼板偏移、建模门控），
    # 首屏给读者"几条根因、各多少条"，再往下才是逐条明细。
    groups: dict[str, list] = {}
    for finding in findings:
        groups.setdefault(finding.code, []).append(finding)
    if len(groups) > 1 or (groups and len(findings) > 5):
        lines.append("## 按根因聚合（同一代码通常是一个根因，先看这里）")
        lines.append("")
        lines.append("| 代码 | 级别 | 条数 | 代表位号/网络 | 建议动作 |")
        lines.append("| --- | --- | --- | --- | --- |")
        try:
            from . import codes as _codes

            registry = _codes.SIGNOFF_CODES
        except Exception:  # noqa: BLE001 - 聚合是增强信息，取不到解释表不影响报告
            registry = {}
        for code, items in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0])):
            severity = items[0].severity
            refs = sorted({f.refdes for f in items if f.refdes})[:5]
            nets = sorted({f.net for f in items if f.net})[:3]
            sample = "、".join(filter(None, [", ".join(refs), ", ".join(nets)])) or "-"
            hint = (registry.get(code) or {}).get("hint", "")
            lines.append(f"| {code} | {SEVERITY_LABEL.get(severity, severity)} | {len(items)} | {sample} | {hint} |")
        lines.append("")

    if report.inputs:
        lines.append("## 输入文件（SHA256）")
        lines.append("")
        lines.append("| 文件 | 大小 | SHA256 |")
        lines.append("|---|---|---|")
        for name, meta in report.inputs.items():
            if isinstance(meta, dict):
                lines.append(f"| {name} | {meta.get('size', '')} | `{meta.get('sha256', '')}` |")
            else:
                lines.append(f"| {name} |  | `{meta}` |")
        lines.append("")

    lines.append("## 边界说明")
    lines.append("")
    lines.append("- 本报告校验的是“制造文件与设计源是否一致”，不替代嘉立创官方 DRC/ERC，也不做电气性能签核。")
    lines.append("- 栅格连通性分辨率默认 0.05mm；小于该尺度的毛刺/残铜可能落在判定边界，报告中会标注。")
    lines.append("- 短路/开路判定基于铜几何与钻孔，不包含阻抗、回流、EMC 等电气结论。")
    lines.append("")
    return "\n".join(lines)


def render_html(report: Report, *, crops: list[dict] | None = None) -> str:
    counts = report.counts()
    rows = []
    for f in _sorted_findings(report):
        coord = f"{f.x:.3f}, {f.y:.3f}" if f.x is not None and f.y is not None else ""
        rows.append(
            "<tr class='{sev}'><td>{sev}</td><td>{code}</td><td>{net}</td><td>{ref}</td><td>{pin}</td>"
            "<td>{coord}</td><td>{layer}</td><td>{msg}</td><td>{exp}</td><td>{act}</td></tr>".format(
                sev=html.escape(f.severity),
                code=html.escape(f.code),
                net=html.escape(f.net),
                ref=html.escape(f.refdes),
                pin=html.escape(f.pin),
                coord=html.escape(coord),
                layer=html.escape(f.layer),
                msg=html.escape(f.message),
                exp=html.escape(f.expected),
                act=html.escape(f.actual),
            )
        )
    stat_rows = "".join(
        f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))}</td></tr>"
        for k, v in report.stats.items()
    )
    input_rows = "".join(
        f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v.get('size', '')) if isinstance(v, dict) else '')}</td>"
        f"<td><code>{html.escape(str(v.get('sha256', '')) if isinstance(v, dict) else str(v))}</code></td></tr>"
        for k, v in report.inputs.items()
    )
    badge = {
        "PASS": "#1a7f37",
        "PASS_WITH_WARNINGS": "#9a6700",
        "INDETERMINATE": "#8250df",
        "FAIL": "#cf222e",
    }.get(report.verdict, "#57606a")
    crop_cards = ""
    if crops:
        cards = []
        for item in crops:
            coord = (
                f"({item['x']:.3f}, {item['y']:.3f})mm"
                if item.get("x") is not None and item.get("y") is not None
                else ""
            )
            cards.append(
                "<figure class='crop'><img src='{src}' alt='{alt}'><figcaption>"
                "<b>{sev}</b> {code}　{ref}.{pin}<br><span class='meta'>{coord}　{net}</span>"
                "<br><span class='msg'>{msg}</span></figcaption></figure>".format(
                    src=html.escape(item["file"]),
                    alt=html.escape(f"{item['code']} {item['refdes']}.{item['pin']}"),
                    sev=html.escape(item["severity"]),
                    code=html.escape(item["code"]),
                    ref=html.escape(item["refdes"]),
                    pin=html.escape(item["pin"]),
                    coord=html.escape(coord),
                    net=html.escape(item.get("net") or ""),
                    msg=html.escape(item.get("message") or ""),
                )
            )
        crop_cards = (
            "<h2>问题定位图（放大 {zoom} 倍；铜：绿=同网络 品红=短路铜 红/蓝=其它网络；焊盘点：绿=同网络 橙=异网络）</h2>"
            "<div class='crops'>{cards}</div>".format(zoom="4", cards="".join(cards))
        )
    # 模型与置信度：把"这一轮判定的前提"摊开给读者看，而不是只给一个结论
    stats = report.stats or {}
    art = stats.get("artwork") or {}
    model_bits: list[str] = []
    if art:
        model_bits.append(f"栅格分辨率 {art.get('resolution_mm')} mm（网格 {art.get('grid')}）")
        layers = art.get("layers") or {}
        if layers:
            model_bits.append("各层铜连通块：" + "、".join(f"{k}={v}" for k, v in layers.items()))
        if art.get("coarsened"):
            model_bits.append("板面积过大，栅格分辨率已自动放粗，细颈判定能力下降")
        regions = art.get("regions") or {}
        if regions:
            model_bits.append("G36 铺铜区域数：" + "、".join(f"{k}={v}" for k, v in regions.items()))
        share = art.get("largest_island_share") or {}
        if share:
            model_bits.append("单层最大铜岛占该层铜比例：" + "、".join(f"{k}={v:.0%}" for k, v in share.items()))
        plated = art.get("plated_holes")
        conflict = art.get("holes_conflict")
        if plated:
            model_bits.append(
                f"孔跨网络采样：{conflict}/{plated}"
                "（该比例高说明平面层/铺铜建模可信度低，artwork 结论需人工复核）"
            )
    gate = stats.get("artwork_gate_reason")
    if gate:
        model_bits.append(f"本轮 artwork 结论已被降级（原因：{gate}），需人工复核铺铜")
    multi = stats.get("multi_board")
    if multi:
        model_bits.append(
            f"多 Board 工程：{multi.get('boards')} 个 Board / {multi.get('pcbs')} 个 PCB，"
            f"本包只覆盖 {multi.get('chosen') or '其中一个 PCB'}"
        )
    model_section = ""
    if model_bits:
        model_items = "".join(f"<li>{html.escape(str(bit))}</li>" for bit in model_bits)
        model_section = f"<h2>模型与置信度</h2><ul>{model_items}</ul>"

    # 放行清单：报告首屏直接回答"能不能投"，不用读者自己去拼结论
    checklist_section = ""
    checklist = report.release_checklist() if hasattr(report, "release_checklist") else []
    if checklist:
        rows = []
        for item in checklist:
            color = {"通过": "#1a7f37", "需人工确认": "#9a6700", "未执行": "#8250df", "不适用": "#57606a", "不通过": "#cf222e"}.get(
                item["status"], "#57606a"
            )
            rows.append(
                "<tr><td>{item}</td><td><b style='color:{color}'>{status}</b></td><td class='meta'>{detail}</td></tr>".format(
                    item=html.escape(item["item"]),
                    color=color,
                    status=html.escape(item["status"]),
                    detail=html.escape(item["detail"] or ""),
                )
            )
        checklist_section = (
            "<h2>放行清单（能不能投）</h2>"
            "<table><tr><th>检查项</th><th>状态</th><th>说明</th></tr>{rows}</table>".format(rows="".join(rows))
        )

    # 不可判清单：这次"判不了"的项要单独放在最显眼的位置，
    # 不能混在缺陷里，也不能被读成"通过"
    unjudged_section = ""
    if report.unjudged:
        items = []
        for item in report.unjudged:
            items.append(
                "<li><b>{code}</b>（范围：{scope}）<br>{reason}</li>".format(
                    code=html.escape(str(item.get("code") or "")),
                    scope=html.escape(str(item.get("scope") or "")),
                    reason=html.escape(str(item.get("reason") or "")),
                )
            )
        unjudged_section = (
            "<h2>不可判项（这次判不了，需人工确认；不等于通过）</h2>"
            "<ul class='unjudged'>{items}</ul>".format(items="".join(items))
        )

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>投板签核报告</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:24px;color:#1f2328}}
h1{{font-size:20px}} .badge{{display:inline-block;padding:2px 10px;border-radius:12px;color:#fff;background:{badge};font-weight:600}}
table{{border-collapse:collapse;width:100%;margin:12px 0;font-size:13px}}
th,td{{border:1px solid #d0d7de;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f6f8fa}} tr.blocker td,tr.error td{{background:#fff1f0}} tr.warn td{{background:#fffbe6}}
code{{font-size:12px}} .meta{{color:#57606a;font-size:13px}}
.crops{{display:flex;flex-wrap:wrap;gap:16px;margin:12px 0}}
.crop{{margin:0;border:1px solid #d0d7de;border-radius:6px;padding:8px;width:340px;background:#fff}}
.crop img{{width:100%;height:auto;image-rendering:pixelated}}
.crop figcaption{{font-size:12px;line-height:1.5}}
.crop .msg{{color:#57606a}}
ul.unjudged{{background:#f6f0ff;border:1px solid #d8c4ff;border-radius:6px;padding:10px 10px 10px 28px;font-size:13px}}
</style></head><body>
<h1>投板签核报告：{html.escape(report.project)}</h1>
<p><span class="badge">{html.escape(report.verdict)}</span></p>
<p class="meta">生成时间：{html.escape(report.generated_at)}　问题：{html.escape(json.dumps(counts, ensure_ascii=False))}</p>
{checklist_section}
{unjudged_section}
<h2>输入与规模</h2><table><tr><th>项</th><th>值</th></tr>{stat_rows}</table>
<h2>判定明细</h2>
<table><tr><th>级别</th><th>代码</th><th>网络</th><th>位号</th><th>引脚</th><th>坐标(mm)</th><th>层</th><th>说明</th><th>期望</th><th>实际</th></tr>
{''.join(rows) if rows else '<tr><td colspan="10">没有发现问题。</td></tr>'}
</table>
{crop_cards}
{model_section}
<h2>输入文件（SHA256）</h2><table><tr><th>文件</th><th>大小</th><th>SHA256</th></tr>{input_rows}</table>
<h2>边界说明</h2>
<ul><li>本报告校验制造文件与设计源的一致性，不替代嘉立创官方 DRC/ERC。</li>
<li>栅格连通性默认 0.05mm；更小尺度的毛刺可能落在判定边界。</li>
<li>不包含阻抗、回流、EMC 等电气结论。</li></ul>
</body></html>"""


def write_reports(
    report: Report,
    out_dir: str | Path,
    *,
    extra: dict | None = None,
    crops: list[dict] | None = None,
) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not report.generated_at:
        report.generated_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    payload = {
        "tool": "tapeout-signoff",
        "version": __version__,
        "project": report.project,
        "verdict": report.verdict,
        "generated_at": report.generated_at,
        "counts": report.counts(),
        "warnings": list(report.warnings),
        "stats": report.stats,
        "inputs": report.inputs,
        "findings": [f.as_dict() for f in _sorted_findings(report)],
        # 不可判项必须进 JSON：机器消费者要能区分"没有缺陷"和"这次判不了"
        "unjudged": list(report.unjudged),
    }
    if extra:
        payload.update(extra)
    if crops:
        payload["finding_crops"] = [
            {k: v for k, v in item.items() if k != "message"} for item in crops
        ]
    json_path = out / "report.json"
    md_path = out / "report.md"
    html_path = out / "index.html"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    html_path.write_text(render_html(report, crops=crops), encoding="utf-8")
    return {"json": str(json_path), "md": str(md_path), "html": str(html_path)}