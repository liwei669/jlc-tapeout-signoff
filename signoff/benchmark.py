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


# The bundled acceptance suite is a versioned contract, not a percentage threshold.
# 每类变异体"至少要坏到什么程度"：缺陷注入类必须阻断或报错，
# 能力/范围诊断类允许只到提示级。这是比"代码命中"更强的验收条件。
EXPECTED_MIN_SEVERITY = {
    "short_bridge": "blocker",
    "pad_missing": "error",
    "drill_delete": "error",
    "netlist_drop": "error",
    "cpl_rotation": "error",
    "cpl_side": "error",
    "bom_drop": "error",
    "cpl_drop": "error",
    "pad_coord_shift": "error",
    "layer_shift": "warn",
    "cpl_position": "warn",
    "stackup_mismatch": "warn",
    "ipc_coverage": "warn",
    # 钻孔偏移目前只有连通性证据，门控后按"不可判"呈现，只要求命中代码并登记不可判
    "drill_shift": "info",
    # 多 Board 范围标记是范围说明，不是缺陷
    "multi_board": "info",
    # 区域绘制焊盘/机械板是"口径/范围"提示；坐标整体缩放要给 warn 让人确认单位
    "region_pad": "info",
    "multi_board_mechanical": "info",
    "coordinate_scale": "warn",
}
SEVERITY_RANK = {"info": 0, "warn": 1, "error": 2, "blocker": 3}

EXPECTED_KIND_COUNTS = {
    'bom_drop': 1, 'cpl_drop': 1, 'cpl_position': 2, 'cpl_rotation': 8,
    'cpl_side': 2, 'drill_delete': 1, 'drill_shift': 4, 'ipc_coverage': 1,
    'layer_shift': 8, 'multi_board': 1, 'netlist_drop': 1,
    'pad_coord_shift': 1, 'pad_missing': 4, 'short_bridge': 4, 'stackup_mismatch': 1,
    'region_pad': 1, 'coordinate_scale': 1, 'multi_board_mechanical': 1,
}


def _display_path(path) -> str:
    """报告里显示样本路径：仓库内样本用相对路径，避免把本机绝对路径写进提交的文档。"""
    target = Path(path)
    root = Path(__file__).resolve().parent.parent
    try:
        return target.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return str(target)


def acceptance_problems(summary: dict, *, kinds: set[str] | None = None) -> list[str]:
    """Fail closed on missing mutants, weak clean results, and missed diagnostics."""
    problems = []
    expected = {kind: count for kind, count in EXPECTED_KIND_COUNTS.items() if not kinds or kind in kinds}
    if kinds and kinds - EXPECTED_KIND_COUNTS.keys():
        problems.append('unknown benchmark kinds: ' + ', '.join(sorted(kinds - EXPECTED_KIND_COUNTS.keys())))
    clean = summary.get('clean') or {}
    if clean.get('verdict') != 'PASS' or clean.get('findings') != 0 or clean.get('error_or_blocker') != 0:
        problems.append('clean board must be PASS with zero findings')
    actual = {kind: value.get('total') for kind, value in (summary.get('by_kind') or {}).items()}
    if actual != expected or summary.get('total') != sum(expected.values()):
        problems.append(f'incomplete mutant set: expected {expected}, got {actual}')
    if not summary.get('total') or summary.get('detected') != summary.get('total'):
        problems.append('every expected diagnostic must be detected')
    records = summary.get('mutants') or []
    if len(records) != summary.get('total') or len({row.get('name') for row in records}) != len(records):
        problems.append('mutant records are missing or have duplicate identities')
    if any(row.get('verdict') == 'UNKNOWN' for row in records):
        problems.append('benchmark contains an unusable result')
    # 逐类最低严重程度：只有代码命中但严重程度不够，说明检查在"看见但不当回事"
    kind_by_name = {name: kind for kind, _count in expected.items() for name in []}
    for row in records:
        kind = row.get('kind')
        minimum = EXPECTED_MIN_SEVERITY.get(kind)
        if not minimum:
            continue
        severities = [s for values in (row.get('hit_severities') or {}).values() for s in values]
        rank = max((SEVERITY_RANK.get(s, -1) for s in severities), default=-1)
        if rank < SEVERITY_RANK[minimum]:
            problems.append(
                f"{row.get('name')}: {kind} 最高只到 {max(severities, default='none')}，低于约定的 {minimum}"
            )
    if not problems:
        pass
    return problems


def _run(data: PackageData, project: str, include_regions: bool = False):
    t0 = time.time()
    result = run_check_data(data, project=project, with_artwork=True, include_regions=include_regions)
    return result, int((time.time() - t0) * 1000)


def run_benchmark(
    package: Path | str,
    *,
    out_dir: Path | str | None = None,
    kinds: set[str] | None = None,
    include_regions: bool = False,
) -> dict:
    data = load_package(package)
    mutants: list[Mutant] = build_mutants(data)
    if kinds and kinds - EXPECTED_KIND_COUNTS.keys():
        raise ValueError('unknown benchmark kinds: ' + ', '.join(sorted(kinds - EXPECTED_KIND_COUNTS.keys())))
    if kinds:
        mutants = [m for m in mutants if m.kind in kinds]

    clean, clean_ms = _run(data, "clean", include_regions)
    clean_bad = [f for f in clean.report.findings if f.severity in {"blocker", "error"}]

    records: list[dict] = []
    for mutant in mutants:
        mutant.apply()
        try:
            result, ms = _run(data, mutant.name, include_regions)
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
                "unjudged": list(result.report.unjudged),
                "hit_severities": {c: sorted({f.severity for f in result.report.findings if f.code == c}) for c in hit},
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
        "verdicts": {verdict: sum(row['verdict'] == verdict for row in records)
                     for verdict in ('PASS', 'PASS_WITH_WARNINGS', 'INDETERMINATE', 'FAIL', 'UNKNOWN')},
    }
    summary['acceptance_problems'] = acceptance_problems(summary, kinds=kinds)
    summary['accepted'] = not summary['acceptance_problems']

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
        f"- 样本：`{_display_path(summary['package'])}`",
        f"- 干净板结论：**{clean['verdict']}**，问题 {clean['findings']} 条（error/blocker {clean['error_or_blocker']} 条），耗时 {clean['runtime_ms']} ms",
        f"- 变异体：{summary['total']} 个，命中 {summary['detected']} 个，**召回率 {summary['recall'] * 100:.1f}%**",
        f"- 单板平均耗时：{summary['avg_runtime_ms']} ms",
        '- 召回按期望代码命中计；不可判、警告与缺陷结论分别统计，不能把代码命中率当作全部缺陷已证实。',
        f"- 验收：{'通过' if summary.get('accepted') else '失败'}；结论分布：{summary.get('verdicts', {})}",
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
