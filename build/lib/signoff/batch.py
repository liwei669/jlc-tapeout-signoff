"""批量签核：一次对多个制造包出结论，并写一份汇总表。

团队场景：一次投板往往十几块板，逐块敲命令、抄结论容易漏。`signoff batch <目录>`
会递归找出所有制造包（含 gerber.zip 与 ipc356a.txt 的目录），逐块签核、
全部离线、互不影响，最后给一张汇总表与机器可读的 batch-summary.json。

判定口径与单块 `check` 完全一致（复用 check_with_guard），这里只负责编排与汇总。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .check import check_with_guard

PACKAGE_FILES = ("gerber.zip", "ipc356a.txt")


def is_package(path: Path) -> bool:
    return path.is_dir() and all((path / name).exists() for name in PACKAGE_FILES)


def discover_packages(root: str | Path) -> list[Path]:
    """在 root 下递归找制造包；root 本身是包时只返回它。"""
    base = Path(root)
    if is_package(base):
        return [base]
    found: list[Path] = []
    for candidate in sorted(base.rglob("gerber.zip")):
        package = candidate.parent
        if is_package(package) and package not in found:
            found.append(package)
    return found


def _overall_verdict(items: list[dict]) -> tuple[str, dict]:
    counts = {"blocker": 0, "error": 0, "warn": 0, "info": 0}
    if not items:
        # 一个制造包都没找到：这是"没有签核任何东西"，不能返回 PASS
        return "UNKNOWN", counts
    for item in items:
        for key, value in (item.get("counts") or {}).items():
            counts[key] = counts.get(key, 0) + value
    if any(item["verdict"] == "FAIL" for item in items):
        return "FAIL", counts
    # 签核流程跑不起来（UNKNOWN）优先于按条数判失败：它的 blocker 是流程异常，
    # 不是板子的缺陷，不能把整批结论读成"这些板都有问题"。
    if any(item["verdict"] == "UNKNOWN" for item in items):
        return "UNKNOWN", counts
    if counts.get("blocker") or counts.get("error"):
        return "FAIL", counts
    if any(item["verdict"] == "INDETERMINATE" for item in items):
        return "INDETERMINATE", counts
    if any(item["verdict"] == "PASS_WITH_WARNINGS" for item in items) or counts.get("warn"):
        return "PASS_WITH_WARNINGS", counts
    return "PASS", counts


def run_batch(
    root: str | Path,
    *,
    out_root: str | Path,
    with_artwork: bool = True,
    resolution_mm: float | None = None,
) -> dict:
    """逐块签核并写汇总；返回 summary 字典。"""
    base = Path(root).resolve()
    packages = discover_packages(base)
    out_base = Path(out_root).resolve()
    out_base.mkdir(parents=True, exist_ok=True)
    items: list[dict] = []
    for package in packages:
        name = package.parent.name if package.name == "package" else package.name
        run_dir = out_base / name
        result = check_with_guard(
            package, out_dir=run_dir, with_artwork=with_artwork, resolution_mm=resolution_mm
        )
        report = result.report
        items.append(
            {
                "name": name,
                "package": str(package),
                "verdict": report.verdict,
                "counts": report.counts(),
                "report_paths": {k: v for k, v in result.artifacts.items() if k in {"json", "md", "html", "png", "pdf", "crops"}},
                "findings": [
                    {
                        "severity": finding.severity,
                        "code": finding.code,
                        "refdes": finding.refdes,
                        "pin": finding.pin,
                        "message": finding.message,
                    }
                    for finding in report.findings
                    if finding.severity in {"blocker", "error"}
                ][:5],
                "warnings": list(report.warnings)[:5],
            }
        )
    verdict, counts = _overall_verdict(items)
    summary = {
        "tool": "tapeout-signoff",
        "root": str(base),
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "packages": len(items),
        "verdict": verdict,
        "counts": counts,
        "items": items,
    }
    if not items:
        summary["warnings"] = [f"在 {base} 下没有找到制造包（以 gerber.zip 为标志），本次没有签核任何一块板"]
    (out_base / "batch-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_base / "batch-summary.md").write_text(render_markdown(summary), encoding="utf-8")
    summary["summary_json"] = str(out_base / "batch-summary.json")
    summary["summary_md"] = str(out_base / "batch-summary.md")
    return summary


def render_markdown(summary: dict) -> str:
    lines = [
        "# 批量签核汇总",
        "",
        f"- 根目录：`{summary['root']}`",
        f"- 生成时间：{summary['generated_at']}",
        f"- 制造包：{summary['packages']} 个",
        f"- 总体结论：**{summary['verdict']}**",
        "",
        "| 工程 | 结论 | blocker | error | warn | info |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in summary["items"]:
        counts = item.get("counts") or {}
        lines.append(
            "| {name} | {verdict} | {blocker} | {error} | {warn} | {info} |".format(
                name=item["name"],
                verdict=item["verdict"],
                blocker=counts.get("blocker", 0),
                error=counts.get("error", 0),
                warn=counts.get("warn", 0),
                info=counts.get("info", 0),
            )
        )
    problem_items = [item for item in summary["items"] if item["verdict"] in {"FAIL", "UNKNOWN", "INDETERMINATE"}]
    if problem_items:
        lines.extend(["", "## 需要处理的板", ""])
        for item in problem_items:
            lines.append(f"### {item['name']}（{item['verdict']}）")
            lines.append("")
            if item["findings"]:
                for finding in item["findings"]:
                    loc = f"{finding['refdes']}.{finding['pin']}" if finding["refdes"] else "-"
                    lines.append(f"- [{finding['severity']}] `{finding['code']}` {loc}：{finding['message']}")
            else:
                lines.append("- 没有 blocker/error 明细，见单板报告")
            report_json = item["report_paths"].get("json")
            if report_json:
                lines.append("")
                lines.append(f"报告：`{report_json}`")
            lines.append("")
    if not summary["items"]:
        lines.extend(["", "没有找到制造包：本次没有签核任何一块板，结论为 UNKNOWN（不是通过）。"])
    else:
        lines.append("")
        lines.append("逐块的完整报告在各自输出目录下（report.json / index.html / signoff.pdf / crops/）。")
    return "\n".join(lines)
