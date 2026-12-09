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
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from signoff.check import check_with_guard  # noqa: E402
from signoff.codes import VERDICT_LABELS  # noqa: E402

SEVERITY_KEYS = ("blocker", "error", "warn", "info")
VALID_VERDICTS = {"PASS", "PASS_WITH_WARNINGS", "INDETERMINATE", "FAIL"}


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
    """内容寻址的回归 ID：跨重导出目录/重命名稳定，并绑定实际输入字节。"""
    digest = hashlib.sha256()
    files = sorted(path for path in package.rglob('*') if path.is_file())
    if not files:
        raise ValueError(f"制造包没有输入文件：{package}")
    for path in files:
        relative = path.relative_to(package).as_posix().encode('utf-8')
        payload = path.read_bytes()
        digest.update(len(relative).to_bytes(8, 'big'))
        digest.update(relative)
        digest.update(len(payload).to_bytes(8, 'big'))
        digest.update(payload)
    return f"board-{digest.hexdigest()}"


def display_name(package: Path) -> str:
    return package.parent.name if package.name == 'package' else package.name


def run_one(package: Path, out_root: Path, with_artwork: bool) -> dict:
    package_id = label_for(package, package.parent)
    out_dir = out_root / package_id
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
        "input_identity": package_id,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="带内容身份和严格标签校验的板级回归")
    parser.add_argument("--root", required=True, help="制造包根目录（递归查找 gerber.zip）")
    parser.add_argument("--expect", default=None, help="人工标注的期望结论 JSON")
    parser.add_argument("--out", default="out/regression", help="输出目录")
    parser.add_argument("--no-artwork", action="store_true", help="跳过 Gerber 反推（只允许无标签诊断，不能作为完整签核回归）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    packages = find_packages(root)
    if not root.is_dir() or not packages:
        print(f"没有在 {root} 下找到制造包（以 gerber.zip 为标志）")
        return 2

    expectations: dict[str, dict] = {}
    if args.expect:
        try:
            loaded = json.loads(Path(args.expect).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"期望标签无法读取：{exc}")
            return 2
        if not isinstance(loaded, dict):
            print("期望标签必须是 JSON 对象，以内容寻址的制造包 ID 为键。")
            return 2
        expectations = loaded
        if args.no_artwork:
            print("带标签回归不能使用 --no-artwork；这会跳过物理铜连通性检查。")
            return 2
        for key, value in expectations.items():
            if not isinstance(key, str) or not key.startswith('board-') or not isinstance(value, dict):
                print(f"无效标签项：{key!r}；键必须是内容寻址 board-... ID，值必须是对象。")
                return 2
            if value.get('expect') not in VALID_VERDICTS:
                print(f"无效期望结论：{key} -> {value.get('expect')!r}")
                return 2
            if not isinstance(value.get('note'), str) or not value['note'].strip():
                print(f"标签 {key} 缺少说明：note 必须记录独立真值依据或待确认范围。")
                return 2

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    package_ids = [label_for(package, root) for package in packages]
    if len(set(package_ids)) != len(package_ids):
        print("发现内容完全相同的重复制造包；请去重或只为唯一输入建立一条标签。")
        return 2
    if expectations:
        unmatched = sorted(set(expectations) - set(package_ids))
        unlabelled = sorted(set(package_ids) - set(expectations))
        if unmatched or unlabelled:
            print(f"标签与制造包必须一一对应；未匹配标签={unmatched}，未标注制造包={unlabelled}")
            return 2

    rows = []
    for index, package in enumerate(packages, 1):
        package_id = label_for(package, root)
        name = display_name(package)
        print(f"[{index}/{len(packages)}] {name} ({package_id}) …", end="", flush=True)
        try:
            info = run_one(package, out_root / name, with_artwork=not args.no_artwork)
        except Exception as exc:  # noqa: BLE001 - 单包失败不影响整体回归
            print(f" 异常：{exc}")
            rows.append({"name": name, "id": package_id, "package": str(package), "verdict": "UNKNOWN", "error": str(exc), "judgement": "流程异常"})
            continue
        expected = expectations.get(package_id, {}).get("expect")
        note = expectations.get(package_id, {}).get("note", "")
        judgement = ""
        if expected:
            judgement = "符合" if info["verdict"] == expected else "结论不符"
        info.update({"name": name, "id": package_id, "package": str(package), "expected": expected, "note": note, "judgement": judgement})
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
    lines.append("| 包 | 内容 ID | 结论 | blocker | error | warn | info | 不可判 | 期望 | 判定 | 说明 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rows:
        counts = row.get("counts") or {}
        lines.append(
            "| {name} | `{identity}` | {verdict} | {b} | {e} | {w} | {i} | {unjudged} | {expected} | {judgement} | {note} |".format(
                name=row.get("name", ""),
                identity=row.get('id', ''),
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
        "- 带标签回归要求完整状态精确匹配；FAIL→INDETERMINATE、INDETERMINATE→PASS 等也算结论不符。",
        "- **不可判**（INDETERMINATE）不代表通过；标签必须写独立人工依据或明确的未知范围。",
        "- 期望标签必须覆盖全部且仅覆盖发现的制造包，结论包含实际输入内容 ID。",
    ]
    (out_root / "regression.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print()
    print("结论分布：" + "  ".join(f"{k}={v}" for k, v in sorted(summary["verdicts"].items())))
    if summary["judgements"]:
        print("人工标注比对：" + "  ".join(f"{k}={v}" for k, v in sorted(summary["judgements"].items())))
    print(f"报告：{out_root / 'regression.md'}")
    failures = summary["judgements"].get("结论不符", 0) + summary["judgements"].get("流程异常", 0)
    failures += sum(1 for row in rows if row.get('expected') and row.get('judgement') != '符合')
    return 2 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
