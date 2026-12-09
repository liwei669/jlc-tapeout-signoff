"""命令行入口：collect（导制造包）/ check（签核）。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import collect as collect_mod
from . import __version__
from .check import check_with_guard, run_check

EXIT_PASS = 0
EXIT_FAIL = 2
EXIT_UNKNOWN = 3
# 不可判：没有已证实的缺陷，但有检查项这次判不了（平面层建模失效等）。
# 与 FAIL 分开，是为了让流水线区分"板子有问题"和"这次判不了、要人看"。
EXIT_INDETERMINATE = 4


def _is_package(path: Path) -> bool:
    return path.is_dir() and (path / "gerber.zip").exists() and (path / "ipc356a.txt").exists()


def _exit_for(verdict: str, counts: dict, *, strict: bool = False) -> int:
    """结论到退出码；strict 时把 warn 也当失败。"""
    if verdict == "FAIL":
        return EXIT_FAIL
    if verdict == "INDETERMINATE":
        return EXIT_INDETERMINATE
    if verdict == "UNKNOWN":
        return EXIT_UNKNOWN
    if strict and counts.get("warn", 0) > 0:
        return EXIT_FAIL
    return EXIT_PASS


def _summary(report) -> str:
    counts = report.counts()
    parts = [f"{k}={v}" for k, v in sorted(counts.items())]
    return f"{report.verdict}  " + (" ".join(parts) if parts else "无问题")


def cmd_collect(args: argparse.Namespace) -> int:
    if getattr(args, "all_boards", False):
        results = collect_mod.collect_all(
            args.project,
            args.out,
            cli=args.cli,
            copy_project=not args.no_copy,
            keep_work=args.keep_work,
        )
        for result in results:
            print(
                json.dumps(
                    {
                        "package": str(result.package_dir),
                        "manifest": str(result.manifest_path),
                        "warnings": result.warnings,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        print(f"\n共导出 {len(results)} 块板；汇总：{Path(args.out).resolve() / 'collect-all.json'}")
        return EXIT_PASS
    result = collect_mod.collect(
        args.project,
        args.out,
        cli=args.cli,
        copy_project=not args.no_copy,
        keep_work=args.keep_work,
        board=getattr(args, "board", ""),
        pcb=getattr(args, "pcb", ""),
    )
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    print(f"\n制造包：{result.package_dir}")
    print(f"清单：{result.manifest_path}")
    if result.warnings:
        for w in result.warnings:
            print(f"警告：{w}", file=sys.stderr)
    return EXIT_PASS


def _exit_code_for(report, *, strict: bool = False) -> int:
    """判定到退出码的映射；strict 时把 warn 也当失败，便于流水线做零告警门禁。"""
    return _exit_for(report.verdict, report.counts(), strict=strict)


def cmd_batch(args: argparse.Namespace) -> int:
    from .batch import run_batch

    summary = run_batch(
        args.root,
        resolution_mm=args.resolution,
        out_root=args.out or "out/batch",
        with_artwork=not args.no_artwork,
    )
    print(f"根目录：{summary['root']}")
    for item in summary["items"]:
        counts = item.get("counts") or {}
        detail = " ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "无问题"
        print(f"  [{item['verdict']:18}] {item['name']:28} {detail}")
        for finding in item.get("findings") or []:
            loc = f"{finding['refdes']}.{finding['pin']}" if finding["refdes"] else "-"
            print(f"      [{finding['severity']:7}] {finding['code']:28} {loc:14} {finding['message'][:80]}")
    print(f"总体：{summary['verdict']}  制造包 {summary['packages']} 个")
    print(f"summary: {summary['summary_json']}")
    warn_count = (summary.get("counts") or {}).get("warn", 0)
    if args.strict and warn_count:
        print(f"严格模式：存在 {warn_count} 条 warn，按失败处理（退出码 2）")
    return _exit_for(summary["verdict"], summary.get("counts") or {}, strict=args.strict)


def cmd_check(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve()
    if _is_package(target):
        package = target
        run_dir = Path(args.out).resolve() if args.out else package.parent / "report"
        profile = getattr(args, "profile", "auto")
        result = check_with_guard(
            package,
            out_dir=run_dir,
            with_artwork=not args.no_artwork and profile != "quick",
            resolution_mm=args.resolution,
            ignore_refdes=args.ignore_refdes,
            ignore_codes=args.ignore_code,
            profile=profile,
            include_regions=getattr(args, "regions", None),
        )
    else:
        collected = collect_mod.collect(
            target,
            args.out or "out/signoff",
            cli=args.cli,
            copy_project=not args.no_copy,
            keep_work=args.keep_work,
            board=getattr(args, "board", ""),
            pcb=getattr(args, "pcb", ""),
        )
        package = Path(collected.package_dir)
        run_dir = Path(collected.out_dir) / "report"
        profile = args.profile
        result = check_with_guard(
            package,
            out_dir=run_dir,
            with_artwork=not args.no_artwork and profile != "quick",
            resolution_mm=args.resolution,
            ignore_refdes=args.ignore_refdes,
            ignore_codes=args.ignore_code,
            profile=profile,
            include_regions=getattr(args, "regions", None),
        )

    report = result.report
    print(f"工程：{report.project}")
    print(f"结论：{_summary(report)}")
    for f in sorted(report.findings, key=lambda x: (x.severity != "blocker", x.severity != "error", x.code))[: args.limit]:
        loc = f"{f.refdes}.{f.pin}" if f.refdes else "-"
        coord = f" @({f.x:.2f},{f.y:.2f})" if f.x is not None else ""
        print(f"  [{f.severity:7}] {f.code:28} {loc:14}{coord} {f.message}")
    if len(report.findings) > args.limit:
        print(f"  ... 其余 {len(report.findings) - args.limit} 条见报告")
    for name, path in result.artifacts.items():
        print(f"{name}: {path}")
    if args.bundle:
        from .bundle import build_bundle

        report_dir = Path(result.artifacts.get("json", run_dir)).parent
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bundle_path = build_bundle(
            report,
            result.artifacts,
            report_dir / f"signoff-bundle-{report.project or 'package'}-{stamp}.zip",
            package_dir=package,
            command=f'python -m signoff check "{package}"',
        )
        print(f"bundle: {bundle_path}")
    warn_count = report.counts().get("warn", 0)
    if args.strict and warn_count:
        print(f"严格模式：存在 {warn_count} 条 warn，按失败处理（退出码 2）")
    if args.json:
        print(json.dumps([f.as_dict() for f in report.findings], ensure_ascii=False, indent=2))
    return _exit_code_for(report, strict=args.strict)


def cmd_selftest(args: argparse.Namespace) -> int:
    from .fixtures import package_dir

    pkg = package_dir()
    print(f"使用样本：{pkg}")
    # 自检第一条：manifest 版本必须与运行时版本一致（反馈里 manifest 曾写死 0.1.0）
    from . import __version__ as _version
    from .collect import manifest_version as _manifest_version

    if _manifest_version() != _version:
        print(f"自检失败：manifest 版本 {_manifest_version()} 与工具版本 {_version} 不一致")
        return 2
    result = run_check(pkg, out_dir=args.out or (pkg.parent / "selftest"))
    print(_summary(result.report))
    for f in result.report.findings:
        print(f"  [{f.severity:7}] {f.code:28} {f.message}")
    return _exit_code_for(result.report)


def cmd_explain(args: argparse.Namespace) -> int:
    """离线查问题代码：不连网、不需要 MCP 宿主。"""
    from .codes import SEVERITY_LABELS, SIGNOFF_CODES, explain_payload, lookup

    code = args.code or getattr(args, "code_flag", None)
    if code:
        info = lookup(code)
        if info is None:
            print(f"未收录的问题代码：{code}")
            print(f"可用代码共 {len(SIGNOFF_CODES)} 个，运行 python -m signoff explain 查看全部。")
            return 1
        if args.json:
            print(json.dumps({"code": code.upper(), **info}, ensure_ascii=False, indent=2))
            return EXIT_PASS
        print(f"代码：{code.upper()}")
        print(f"分类：{info.get('category', '')}　级别：{info.get('severity', '')}（{SEVERITY_LABELS.get(info.get('severity', ''), '')}）")
        print(f"含义：{info.get('meaning', '')}")
        if info.get("hint"):
            print(f"处理：{info['hint']}")
        return EXIT_PASS

    if args.json:
        print(json.dumps(explain_payload(), ensure_ascii=False, indent=2))
        return EXIT_PASS

    groups: dict[str, list[tuple[str, dict]]] = {}
    for code, info in SIGNOFF_CODES.items():
        groups.setdefault(str(info.get("category", "其它")), []).append((code, info))
    print(f"问题代码共 {len(SIGNOFF_CODES)} 个（按分类）：")
    for category in sorted(groups):
        print()
        print(f"[{category}]")
        for code, info in sorted(groups[category]):
            print(f"  {code:32} {info.get('severity', ''):7} {info.get('meaning', '')}")
    print()
    print("查询单个代码：python -m signoff explain ARTWORK_SHORT")
    return EXIT_PASS


def cmd_benchmark(args: argparse.Namespace) -> int:
    from .benchmark import acceptance_problems, run_benchmark
    from .fixtures import package_dir

    package = Path(args.target).resolve() if args.target else package_dir()
    print(f"基准样本：{package}")
    summary = run_benchmark(
        package,
        out_dir=args.out or (package.parent / "benchmark"),
        kinds=set(args.kinds) if args.kinds else None,
        include_regions=getattr(args, "regions", None),
    )
    clean = summary["clean"]
    print(
        f"干净板：{clean['verdict']}  问题 {clean['findings']} 条  "
        f"error/blocker {clean['error_or_blocker']} 条  {clean['runtime_ms']} ms"
    )
    print(f"变异体：{summary['total']}  命中 {summary['detected']}  召回 {summary['recall'] * 100:.1f}%  平均 {summary['avg_runtime_ms']} ms")
    for kind, s in summary["by_kind"].items():
        print(f"  {kind:16} {s['detected']}/{s['total']}  {s['recall'] * 100:.0f}%")
    missed = [r for r in summary["mutants"] if not r["detected"]]
    for r in missed:
        print(f"  未命中：{r['name']}（期望 {r['expected_codes']}，实际 {r['codes']}）")
    problems = acceptance_problems(summary, kinds=set(args.kinds) if args.kinds else None)
    for problem in problems:
        print(f'基准验收失败：{problem}')
    return EXIT_FAIL if problems else EXIT_PASS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="signoff",
        description="投板签核：从嘉立创EDA工程导出制造包，反推 artwork 连通性并做三源同构比对。",
    )
    parser.add_argument("--version", action="version", version=f"tapeout-signoff {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="导出制造包（Gerber/钻孔/CPL/BOM/IPC-356/叠层/网表）")
    c.add_argument("project", help="工程路径（.eprj3 文件或包含它的工程目录）")
    c.add_argument("--out", default="out/signoff", help="输出根目录（默认 out/signoff）")
    c.add_argument("--cli", default=None, help="嘉立创EDA CLI 路径（默认自动查找）")
    c.add_argument("--no-copy", action="store_true", help="不复制工程副本，直接打开原工程（只读）")
    c.add_argument(
        "--all-boards",
        action="store_true",
        help="多 Board 工程：逐块导出全部 PCB（每块一个制造包，另写 collect-all.json）",
    )
    c.add_argument("--board", default="", help="多 Board 工程：只导出指定 Board（按名称匹配）")
    c.add_argument("--pcb", default="", help="多 PCB 工程：只导出指定 PCB（按名称匹配）")
    c.add_argument("--keep-work", action="store_true", default=True, help="保留 _work 临时目录（默认保留）")
    c.set_defaults(func=cmd_collect)

    k = sub.add_parser("check", help="对工程或制造包执行签核")
    k.add_argument("target", help="工程路径，或已导出的 package 目录")
    k.add_argument("--out", default=None, help="输出目录（默认放在工程导出目录下的 report/）")
    k.add_argument("--cli", default=None, help="嘉立创EDA CLI 路径")
    k.add_argument("--no-copy", action="store_true", help="不复制工程副本")
    k.add_argument("--no-artwork", action="store_true", help="跳过 Gerber 反推连通性（只做源侧对账）")
    k.add_argument(
        "--profile",
        default="auto",
        choices=["auto", "quick", "2l", "multilayer"],
        help="检查预设：auto=默认；quick=只做源侧对账；2l=两层板（要求物理连通性）；"
        "multilayer=多层板（跨层按全通孔假设并登记不可判）",
    )
    k.add_argument(
        "--regions",
        dest="regions",
        action="store_true",
        default=None,
        help="强制用几何模型：把铺铜区域按绘制顺序画进铜栅格（默认已是几何模型）",
    )
    k.add_argument(
        "--no-regions",
        dest="regions",
        action="store_false",
        help="回退到旧的虚拟铺铜节点模型（铺铜不进栅格），用于对比历史结论",
    )
    k.add_argument(
        "--resolution",
        type=float,
        default=None,
        help="artwork 栅格分辨率（mm，默认 0.05）；稠密板可用 0.025 复核短路/开路",
    )
    k.add_argument("--board", default="", help="多 Board 工程：只导出指定 Board（按名称匹配）")
    k.add_argument("--pcb", default="", help="多 PCB 工程：只导出指定 PCB（按名称匹配）")
    k.add_argument("--keep-work", action="store_true", default=True)
    k.add_argument("--limit", type=int, default=30, help="终端最多显示多少条问题")
    k.add_argument("--json", action="store_true", help="额外输出 JSON 明细")
    k.add_argument("--strict", action="store_true", help="严格模式：有 warn 也按失败返回退出码 2")
    k.add_argument("--bundle", action="store_true", help="额外打一个离线证据包 zip（报告产物 + 制造包 + 清单）")
    k.add_argument(
        "--ignore-refdes",
        action="append",
        default=[],
        metavar="PATTERN",
        help="按位号排除（glob 模式，可重复），例如 M* 或 TP*；被排除的条目会以 info 记录",
    )
    k.add_argument(
        "--ignore-code",
        action="append",
        default=[],
        metavar="CODE",
        help="按问题代码排除（可重复），例如 CPL_POSITION_MISMATCH；被排除的条目会以 info 记录",
    )
    k.set_defaults(func=cmd_check)

    s = sub.add_parser("selftest", help="用仓库内置真实样本跑一遍（离线）")
    s.add_argument("--out", default=None)
    s.set_defaults(func=cmd_selftest)

    b = sub.add_parser("benchmark", help="缺陷注入基准：召回/误报/耗时")
    b.add_argument("target", nargs="?", default=None, help="制造包目录（默认用内置样本）")
    b.add_argument("--out", default=None)
    b.add_argument(
        "--regions", dest="regions", action="store_true", default=None, help="强制几何模型跑基准（默认已是）"
    )
    b.add_argument("--no-regions", dest="regions", action="store_false", help="回退虚拟铺铜模型跑基准")
    b.add_argument("--kinds", nargs="*", default=None, help="只跑指定变异类型")
    b.set_defaults(func=cmd_benchmark)

    t = sub.add_parser("batch", help="批量签核：递归找出目录下所有制造包，出汇总表")
    t.add_argument("root", help="包含多个制造包的目录（也接受单个制造包）")
    t.add_argument("--out", default="out/batch", help="汇总与各块报告的输出根目录（默认 out/batch）")
    t.add_argument("--no-artwork", action="store_true", help="跳过 Gerber 反推连通性")
    t.add_argument("--strict", action="store_true", help="严格模式：有 warn 也按失败返回退出码 2")
    t.add_argument(
        "--resolution",
        type=float,
        default=None,
        help="artwork 栅格分辨率（mm，默认 0.05），批量时统一应用",
    )
    t.set_defaults(func=cmd_batch)

    e = sub.add_parser("explain", help="查问题代码的中文含义（离线，不需要 MCP 宿主）")
    e.add_argument("code", nargs="?", default=None, help="问题代码，例如 ARTWORK_SHORT；省略则列出全部")
    # 兼容两种写法：explain CODE 与 explain --code CODE（文档/回归脚本里两种都出现过）
    e.add_argument("--code", dest="code_flag", default=None, help="问题代码（与位置参数等价）")
    e.add_argument("--json", action="store_true", help="输出 JSON")
    e.set_defaults(func=cmd_explain)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
