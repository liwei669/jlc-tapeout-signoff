"""缺陷注入演示：把典型制造缺陷注进内存里的图元，看签核能不能抓到。

设计要点：
- 不修改工程文件、不修改制造包文件，只在内存里 apply()，跑完立刻 undo()；
- 每个变异体都提前声明"期望命中的代码"，命中判定是"出现了该类型允许的代码之一"，
  而不是"随便报一条问题"——否则基准没有意义；
- 输出只保留最关键的几条 finding，方便录屏时逐条念。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from signoff.check import run_check_data  # noqa: E402
from signoff.defects import build_mutants  # noqa: E402
from signoff.package import load_package  # noqa: E402

DEMO_MUTANTS = (
    "bridge_U3.A7__U3.A6",
    "layer_shift_top_+0.20_+0.00",
    "pad_flash_missing_C1.2",
    "cpl_rotate_C1_+180",
)


def show(name: str, mutant, data) -> None:
    print("=" * 78)
    print(f"变异体：{name}")
    print(f"注入内容：{mutant.detail}")
    print(f"期望命中：{' / '.join(mutant.codes)}")
    mutant.apply()
    try:
        result = run_check_data(data, project=name, with_artwork=True)
    finally:
        mutant.undo()
    report = result.report
    counts = " ".join(f"{k}={v}" for k, v in sorted(report.counts().items()))
    print(f"结论：{report.verdict}   {counts or '无问题'}")
    order = {"blocker": 0, "error": 1, "warn": 2, "info": 3}
    findings = sorted(report.findings, key=lambda f: (order.get(f.severity, 9), f.code))
    for f in findings[:4]:
        loc = f"{f.refdes}.{f.pin}" if f.refdes else "-"
        coord = f" @({f.x:.2f},{f.y:.2f})" if f.x is not None else ""
        print(f"  [{f.severity:7}] {f.code:26} {loc:14}{coord} {f.message}")
    if len(findings) > 4:
        print(f"  …… 其余 {len(findings) - 4} 条省略")
    hit = {f.code for f in findings} & set(mutant.codes)
    print(f"命中：{'是' if hit else '否'}  命中代码：{sorted(hit) or '无'}")


def main() -> int:
    data = load_package(ROOT / "signoff" / "fixtures" / "ch224k")
    mutants = {m.name: m for m in build_mutants(data)}
    print(f"可用变异体：{len(mutants)} 个（benchmark 子命令会跑全部）")
    for name in DEMO_MUTANTS:
        mutant = mutants.get(name)
        if mutant is None:
            print(f"跳过：{name}（当前版本没有这个变异体）")
            continue
        show(name, mutant, data)
    print("=" * 78)
    print("以上结论都在内存里得到，工程与制造包文件未被修改。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())