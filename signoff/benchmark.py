"""缺陷注入基准：用真实板 + 单点变异，量化"抓到多少 / 误报多少 / 多快"。

指标口径：
- recall（召回）= 被至少一条期望代码命中的变异体 / 有效变异体总数
- false positive（误报）= 干净板跑出的 error/blocker 条数；>0 即误报
- runtime = 单板签核耗时（含 Gerber 反推连通性）
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path

from .check import run_check_data
from .defects import Mutant, build_mutants
from .package import PackageData, load_package


def _run(data: PackageData, project: str):
    t0 = time.time()
    result = run_check_data(data, project=project, with_artwork=True)
    return result, int((time.time() - t0) * 1000)


def run_benchmark(
    package: Path | str,
    *,
    out_dir: Path | str | None = None,
    kinds: set[str] | None = None,
) -> dict:
    data = load_package(package)
    mutants: list[Mutant] = build_mutants(data)
    if kinds:
        mutants = [m for m in mutants if m.kind in kinds]

    clean, clean_ms = _run(data, "clean")
    clean_bad = [f for f in clean.report.findings if f.severity in {"blocker", "error"}]

    records: list[dict] = []
    for mutant in mutants:
        mutant.apply()
        try:
            result, ms = _run(data, mutant.name)
        finally:
            mutant.undo()
        codes = sorted({f.code for f in result.report.findings})
        hit = [c for c in codes if c in mutant.codes]
        records.append(
            {
                "name": mutant.name,
                "kind": mutant.kind,
                "detail": mutant.detail,
                "expected_codes": list(mutant.codes),
                "codes": codes,
                "hit": hit,
                "detected": bool(hit),
                "runtime_ms": ms,
                "findings": len(result.report.findings),
                "verdict": result.report.verdict,
            }
        )

    total = len(records)
    detected = sum(1 for r in records if r["detected"])
    by_kind: dict[str, dict] = defaultdict(lambda: {"total": 0, "detected": 0})
    for r in records:
        by_kind[r["kind"]]["total"] += 1
        by_kind[r["kind"]]["detected"] += int(r["detected"])
    for kind, s in by_kind.items():
        s["recall"] = round(s["detected"] / s["total"], 3) if s["total"] else 0.0

    summary = {
        "package": str(package),
        "clean": {
            "verdict": clean.report.verdict,
            "findings": len(clean.report.findings),
            "error_or_blocker": len(clean_bad),
            "runtime_ms": clean_ms,
            "bad": [f.as_dict() for f in clean_bad],
        },
        "total": total,
        "detected": detected,
        "recall": round(detected / total, 3) if total else 0.0,
        "avg_runtime_ms": int(sum(r["runtime_ms"] for r in records) / total) if total else 0,
        "by_kind": dict(sorted(by_kind.items())),
        "mutants": records,
    }

    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "benchmark.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "benchmark.md").write_text(render_markdown(summary), encoding="utf-8")
    return summary


def render_markdown(summary: dict) -> str:
    clean = summary["clean"]
    lines = [
        "# 缺陷注入基准",
        "",
        f"- 样本：`{summary['package']}`",
        f"- 干净板结论：**{clean['verdict']}**，问题 {clean['findings']} 条（error/blocker {clean['error_or_blocker']} 条），耗时 {clean['runtime_ms']} ms",
        f"- 变异体：{summary['total']} 个，命中 {summary['detected']} 个，**召回率 {summary['recall'] * 100:.1f}%**",
        f"- 单板平均耗时：{summary['avg_runtime_ms']} ms",
        "",
        "## 分类型召回",
        "",
        "| 类型 | 命中/总数 | 召回 |",
        "|---|---|---|",
    ]
    for kind, s in summary["by_kind"].items():
        lines.append(f"| {kind} | {s['detected']}/{s['total']} | {s['recall'] * 100:.0f}% |")
    lines += [
        "",
        "## 明细",
        "",
        "| 变异体 | 类型 | 命中 | 耗时(ms) | 说明 |",
        "|---|---|---|---|---|",
    ]
    for r in summary["mutants"]:
        mark = "是" if r["detected"] else "**否**"
        lines.append(f"| `{r['name']}` | {r['kind']} | {mark} | {r['runtime_ms']} | {r['detail']} |")
    if clean["bad"]:
        lines += ["", "## 干净板误报", ""]
        for f in clean["bad"]:
            lines.append(f"- [{f['severity']}] {f['code']} {f['message']}")
    lines.append("")
    return "\n".join(lines)