"""带标签的板级回归：把"成熟板应该不报错"变成可量化的指标。

用法：
    python tools/board_regression.py --root D:\\boards\\packages
    python tools/board_regression.py --root D:\\boards --expect labels.json

`--root` 下递归找制造包（含 gerber.zip 的目录，或形如 <project>/package 的目录）。
`--expect` 是人工标注的期望结论 JSON：

    {
      "SF32-core-v1.2": {"expect": "INDETERMINATE", "note": "4 层平面层建模降级，需人工确认铺铜"},
      "SF32-lcd-v1.1":  {"expect": "PASS", "note": "结构孔与选贴件应被角色识别排除"}
    }

统计口径：
- 误报（false alarm）= 期望不是 FAIL，工具却 FAIL；
- 漏判（missed）    = 期望是 FAIL，工具却给出 PASS/PASS_WITH_WARNINGS；
- 不可判（unjudged）= 工具 INDETERMINATE，需要人工确认，不算误报也不算通过。

只读：不会修改任何制造包；报告写到 out/regression/。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from signoff.check import check_with_guard  # noqa: E402
from signoff.codes import VERDICT_LABELS  # noqa: E402

SEVERITY_KEYS = ("blocker", "error", "warn", "info")


def find_packages(root: Path) -> list[Path]:
    """递归找制造包：以 gerber.zip 为标志；返回 package 目录本身。"""
    found: list[Path] = []
    if not root.exists():
        return found
    for gerber in root.rglob("gerber.zip"):
        found.append(gerber.parent)
    unique = sorted({p.resolve() for p in found})
    return unique


def label_for(package: Path, root: Path) -> str:
    """给每个包一个稳定的名字：<父目录>-<包名>，避免同名 package 冲突。"""
    try:
        relative = package.relative_to(root)
    except ValueError:
        relative = Path(package.name)
    parts = [part for part in relative.parts if part not in ("package",)]
    name = "-".join(parts) if parts else package.parent.name
    return name.replace("\\", "-").replace("/", "-")


def run_one(package: Path, out_root: Path, with_artwork: bool) -> dict:
    out_dir = out_root / label_for(package, package.parents[0])
    result = check_with_guard(package, out_dir=out_dir, with_artwork=with_artwork)
    report = result.report
    counts = report.counts()
    roles = (report.stats or {}).get("device_roles") or {}
    return {
        "verdict": report.verdict,
        "counts": counts,
        "unjudged": [item.get("code") for item in report.unjudged],
        "gate": (report.stats or {}).get("artwork_gate_reason"),
        "roles": roles,
        "project": report.project,
        "out_dir": str(out_dir),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="带标签的板级回归（误报率统计）")
    parser.add_argument("--root", required=True, help="制造包根目录（递归查找 gerber.zip）")
    parser.add_argument("--expect", default=None, help="人工标注的期望结论 JSON")
    parser.add_argument("--out", default="out/regression", help="输出目录")
    parser.add_argument("--no-artwork", action="store_true", help="跳过 Gerber 反推（更快，只看源侧）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    packages = find_packages(root)
    if not packages:
        print(f"没有在 {root} 下找到制造包（以 gerber.zip 为标志）")
        return 1

    expectations: dict[str, dict] = {}
    if args.expect:
        expectations = json.loads(Path(args.expect).read_text(encoding="utf-8"))

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    rows = []
    for index, package in enumerate(packages, 1):
        name = label_for(package, root)
        print(f"[{index}/{len(packages)}] {name} …", end="", flush=True)
        try:
            info = run_one(package, out_root / name, with_artwork=not args.no_artwork)
        except Exception as exc:  # noqa: BLE001 - 单包失败不影响整体回归
            print(f" 异常：{exc}")
            rows.append({"name": name, "verdict": "UNKNOWN", "error": str(exc)})
            continue
        expected = expectations.get(name, {}).get("expect")
        note = expectations.get(name, {}).get("note", "")
        judgement = ""
        if expected:
            if expected == "FAIL":
                judgement = "漏判" if info["verdict"] in ("PASS", "PASS_WITH_WARNINGS") else "符合"
            else:
                judgement = "误报" if info["verdict"] == "FAIL" else "符合"
        info.update({"name": name, "expected": expected, "note": note, "judgement": judgement})
        rows.append(info)
        print(
            f" {info['verdict']:18s}"
            + (f" 期望 {expected} → {judgement}" if expected else "")
            + (f"  不可判:{','.join(info['unjudged'])}" if info["unjudged"] else "")
        )

    summary = {
        "root": str(root),
        "packages": len(rows),
        "verdicts": {},
        "judgements": {},
        "rows": rows,
    }
    for row in rows:
        summary["verdicts"][row["verdict"]] = summary["verdicts"].get(row["verdict"], 0) + 1
        if row.get("judgement"):
            summary["judgements"][row["judgement"]] = summary["judgements"].get(row["judgement"], 0) + 1

    (out_root / "regression.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = ["# 板级回归结果", "", f"- 根目录：`{summary['root']}`", f"- 制造包：{summary['packages']} 个", ""]
    lines.append("| 包 | 结论 | blocker | error | warn | info | 不可判 | 期望 | 判定 | 说明 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rows:
        counts = row.get("counts") or {}
        lines.append(
            "| {name} | {verdict} | {b} | {e} | {w} | {i} | {unjudged} | {expected} | {judgement} | {note} |".format(
                name=row.get("name", ""),
                verdict=row.get("verdict", ""),
                b=counts.get("blocker", 0),
                e=counts.get("error", 0),
                w=counts.get("warn", 0),
                i=counts.get("info", 0),
                unjudged="、".join(row.get("unjudged") or []) or "—",
                expected=row.get("expected") or "—",
                judgement=row.get("judgement") or "—",
                note=(row.get("note") or "").replace("|", "/"),
            )
        )
    lines += ["", "结论说明：", ""]
    for key, label in VERDICT_LABELS.items():
        lines.append(f"- `{key}`：{label}")
    lines += [
        "",
        "判定口径：",
        "",
        "- **误报** = 人工标注的期望不是 FAIL，工具却 FAIL；这是要优先修的项。",
        "- **漏判** = 人工标注的期望是 FAIL，工具却给出 PASS / PASS_WITH_WARNINGS。",
        "- **不可判**（INDETERMINATE）不计入误报，也不代表通过，需要人工确认。",
    ]
    (out_root / "regression.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print()
    print("结论分布：" + "  ".join(f"{k}={v}" for k, v in sorted(summary["verdicts"].items())))
    if summary["judgements"]:
        print("人工标注比对：" + "  ".join(f"{k}={v}" for k, v in sorted(summary["judgements"].items())))
    print(f"报告：{out_root / 'regression.md'}")
    return 0 if summary["judgements"].get("误报", 0) == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())