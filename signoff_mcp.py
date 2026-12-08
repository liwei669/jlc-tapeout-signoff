"""投板签核（Tapeout Sign-off）本机 stdio MCP 服务。

只做两件事：
1. 只读分析——对已导出的制造包做离线签核、跑缺陷注入基准、解释问题代码；
2. 制造包导出——调用嘉立创EDA专业版 CLI 把工程导出到服务输出根。

安全边界（与 mcp_server.py 同一套思路，但本文件独立实现，不引用其私有类）：
- 读：只允许授权根（--allowed-root / EDA_MCP_ALLOWED_ROOTS）内的真实路径；
- 写：只允许输出根（--out-root，默认仓库下 out/mcp）内的路径；
- 路径的任一组成部分是符号链接或目录联接（junction）时一律拒绝，避免根目录逃逸；
- 任何失败都返回 {"ok": False, "error": "中文可操作提示"}，不把异常抛给 MCP 客户端。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_OUT_ROOT = REPO_ROOT / "out" / "mcp"
SERVER_NAME = "tapeout-signoff"
DEFAULT_OUT_ROOT_TEXT = str(DEFAULT_OUT_ROOT)

# 单次返回的判定明细上限：报告文件里仍是全量，MCP 侧只回传可快速阅读的部分。
MAX_FINDINGS = 30

# 制造包必须同时具备的文件（与 signoff/cli.py 的识别口径一致）。
PACKAGE_REQUIRED = ("gerber.zip", "ipc356a.txt")

SEVERITY_ORDER = {"info": 0, "warn": 1, "error": 2, "blocker": 3}
SEVERITY_LABELS = {"blocker": "阻断", "error": "错误", "warn": "警告", "info": "提示"}

VERDICT_LABELS = {
    "PASS": "通过：没有 blocking/error/warn 级问题",
    "PASS_WITH_WARNINGS": "有条件通过：只有警告，需人工确认",
    "FAIL": "不通过：存在 error 或 blocker，不能直接投板",
    "UNKNOWN": "结论未知：签核流程自身异常，结果不可用",
}

# 缺陷注入基准支持的变异类型；与 signoff/defects.py build_mutants 产出的 kind 一致。
KNOWN_BENCH_KINDS = (
    "layer_shift",
    "drill_shift",
    "drill_delete",
    "short_bridge",
    "pad_missing",
    "cpl_rotation",
    "cpl_side",
    "cpl_position",
    "cpl_drop",
    "bom_drop",
    "netlist_drop",
)

# 问题代码的中文含义表：code 是稳定契约，供 Agent 解释签核结果时引用。
SIGNOFF_CODES: dict[str, dict[str, str]] = {
    # 源侧一致性（S1 原理图网表 vs S2 PCB 焊盘）
    "S1_S2_PIN_MISSING": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "原理图（S1）里有这个引脚，PCB 焊盘数据（S2）里找不到，原理图与 PCB 不同步。",
        "hint": "确认原理图与 PCB 是同一版；核对器件符号引脚号与 PCB 封装焊盘号。",
    },
    "S1_S2_PIN_EXTRA": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "PCB 焊盘数据（S2）里有这个引脚，原理图网表（S1）里没有。",
        "hint": "确认该焊盘是否被误当成器件引脚（测试点/定位孔），或 PCB 改版后原理图未同步。",
    },
    "S1_S2_NET_SPLIT": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "原理图同一网络的引脚，在 PCB 上落到了不同网络：开路的静态证据。",
        "hint": "检查该网络是否断线、漏连或网络名被改。",
    },
    "S1_S2_NET_MERGE": {
        "category": "网表一致性",
        "severity": "error",
        "meaning": "PCB 同一网络里混进了原理图不同网络的引脚：短路的静态证据。",
        "hint": "检查该网络是否误连了其他网络的焊盘/过孔。",
    },
    # 焊盘坐标
    "PAD_COORD_MISMATCH": {
        "category": "焊盘与坐标",
        "severity": "error",
        "meaning": "同一焊盘在 IPC-356 与 PCB 数据中的坐标相差超过 0.05mm，导出链路坐标不一致。",
        "hint": "检查封装原点、坐标单位（mil 与 mm 混用最常见）和导出器版本。",
    },
    # artwork 物理连通性
    "ARTWORK_PAD_NO_COPPER": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "焊盘在对应 Gerber 层上没有采样到铜：漏画焊盘，或整层偏出焊盘位置。",
        "hint": "核对该层 Gerber 中焊盘是否有闪光/铺铜，确认焊盘是否被误删。",
    },
    "ARTWORK_OPEN": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "同一焊盘的各层落在互不连通的铜岛上，或同一网络在 artwork 上分裂成多块：开路。",
        "hint": "检查金属化孔是否把层连通，以及该网络在 Gerber 里是否断线。",
    },
    "ARTWORK_SHORT": {
        "category": "artwork 物理连通",
        "severity": "blocker",
        "meaning": "artwork 上不同网络连成了同一块铜：短路，必须先修再投板。",
        "hint": "定位同铜区上的多个网络，检查铺铜/走线是否误连。",
    },
    "ARTWORK_PAD_INCOMPLETE": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "焊盘铜覆盖率不足 75%：漏画焊盘、焊盘被裁，或只有引线没有盘。",
        "hint": "确认焊盘尺寸与阻焊/铺铜覆盖关系，检查 Gerber 焊盘形状定义。",
    },
    "ARTWORK_PAD_OFFSET": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "焊盘铜中心相对设计位置偏移超过 0.15mm：层偏/对位误差。",
        "hint": "检查 Gerber 导出是否有层偏移，或封装焊盘坐标本身是否被改。",
    },
    "ARTWORK_PAD_POSITION": {
        "category": "artwork 物理连通",
        "severity": "error",
        "meaning": "Gerber 闪光位置与 IPC-356 焊盘坐标相差超过 0.05mm：层偏或坐标导错。",
        "hint": "对比 IPC-356 与 Gerber 的坐标来源，确认是否有整层偏移。",
    },
    # 叠层与工艺
    "STACKUP_COPPER_LAYER_MISMATCH": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "叠层定义的铜层数与 Gerber 铜层数不一致。",
        "hint": "确认叠层设置与实际导出层是否一致，避免板厂按错层数生产。",
    },
    "STACKUP_THICKNESS_SUSPECT": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "叠层总厚度超出 0.4–6.0mm 的常见范围。",
        "hint": "核对叠层单位（mil/mm）与各层厚度设置。",
    },
    "STACKUP_MULTILAYER_UNSUPPORTED": {
        "category": "叠层与工艺",
        "severity": "warn",
        "meaning": "该板铜层数超过 2 层，本版只建模顶层与底层连通性，内层未校验。",
        "hint": "结论只覆盖外层；内层短路/开路需人工复核，或改用支持多层的内网工具。",
    },
    # 贴片坐标（CPL）
    "CPL_REFDES_EXTRA": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "贴片坐标里有这个位号，PCB 焊盘里找不到。",
        "hint": "确认该位号是否已被删除，或 CPL 导出了其他工程的内容。",
    },
    "CPL_REFDES_MISSING": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "PCB 焊盘上有这个位号，贴片坐标里缺失。",
        "hint": "确认该器件是否被标记为不贴（DNP），否则会漏贴。",
    },
    "CPL_COMPONENT_MISSING": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "PCB 器件位姿里有这个器件，贴片坐标缺失：会漏贴。",
        "hint": "重新导出 CPL，确认导出范围与 PCB 器件列表一致。",
    },
    "CPL_COMPONENT_EXTRA": {
        "category": "贴片（CPL）",
        "severity": "warn",
        "meaning": "贴片坐标里有这个器件，PCB 器件位姿里没有。",
        "hint": "确认该行是否属于其他工程或已删除器件。",
    },
    "CPL_POSITION_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "贴片坐标与 PCB 器件位姿相差超过 0.10mm。",
        "hint": "检查 CPL 导出原点/单位与 PCB 坐标是否一致。",
    },
    "CPL_ROTATION_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "贴片旋转角与 PCB 位姿相差超过 1 度：会贴错方向。",
        "hint": "核对 CPL 的旋转基准（是否含 90/180 度补偿）与器件极性。",
    },
    "CPL_SIDE_MISMATCH": {
        "category": "贴片（CPL）",
        "severity": "error",
        "meaning": "贴片文件标注的板面（顶层/底层）与 PCB 器件位姿不一致。",
        "hint": "确认该器件是否被误翻面，或 CPL 的板面列导出错误。",
    },
    # BOM
    "BOM_REFDES_EXTRA": {
        "category": "BOM",
        "severity": "warn",
        "meaning": "BOM 里有这个位号，PCB 焊盘里找不到。",
        "hint": "确认该行是否属于其他工程或已删除器件。",
    },
    "BOM_REFDES_MISSING": {
        "category": "BOM",
        "severity": "error",
        "meaning": "PCB 焊盘上有这个位号，BOM 里缺失：会漏贴。",
        "hint": "补齐 BOM 位号或标记不贴（DNP）。",
    },
    "BOM_COMPONENT_MISSING": {
        "category": "BOM",
        "severity": "error",
        "meaning": "PCB 器件位姿里有这个器件，BOM 里缺失：会漏料。",
        "hint": "重新导出 BOM，确认位号范围与 PCB 器件列表一致。",
    },
    "BOM_COMPONENT_EXTRA": {
        "category": "BOM",
        "severity": "warn",
        "meaning": "BOM 里有这个器件，PCB 器件位姿里没有。",
        "hint": "确认该行是否属于其他工程或已删除器件。",
    },
    # 服务自身
    "SIGNOFF_CRASH": {
        "category": "服务",
        "severity": "blocker",
        "meaning": "签核流程自身异常，结论不可用（verdict 为 UNKNOWN）。",
        "hint": "把 error 与 evidence.traceback 反馈给维护者，并附上制造包来源。",
    },
}

INSTRUCTIONS = (
    "投板签核（tapeout-signoff）只读服务。对嘉立创EDA专业版导出的制造包做离线签核："
    "读 Gerber/钻孔反推真实连通性，与原理图网表、PCB 焊盘、IPC-356 做同构比对，"
    "并核对贴片坐标（CPL）、BOM、叠层与焊盘坐标。"
    "只做只读分析与导出，不修改用户工程；唯一会产生写入的是 signoff_collect，"
    "它把制造包导出到服务配置的输出根（--out-root），不会写回工程。"
    "所有路径必须位于 --allowed-root 授权根内；输出只允许落在 --out-root 内。"
    "问题结果里的 code 可用 signoff_explain_codes 查中文含义。"
)


# ---------------------------------------------------------------------------
# 路径授权：读根 + 输出根，禁止符号链接/目录联接逃逸
# ---------------------------------------------------------------------------


def _absolute(raw: str | Path) -> Path:
    """展开环境变量与 ~，并转成绝对路径（不做存在性检查）。"""
    text = os.path.expandvars(str(raw))
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    return Path(os.path.normpath(str(path)))


def _is_link(path: Path) -> bool:
    """符号链接与 Windows 目录联接（junction）都视为链接。"""
    if path.is_symlink():
        return True
    checker = getattr(path, "is_junction", None)
    if checker is None:
        return False
    try:
        return bool(checker())
    except OSError:
        return False


def _reject_links(path: Path) -> None:
    for part in (path, *path.parents):
        if _is_link(part):
            raise ValueError(f"路径包含符号链接或目录联接，已拒绝：{part}")


class SignoffAccess:
    """授权根校验：读只在 roots 内，写只在 out_root 内。"""

    def __init__(self, roots: list[str | Path], out_root: str | Path | None = None) -> None:
        self.roots = tuple(self._resolve_root(root) for root in roots)
        self.out_root = self._resolve_out_root(out_root) if out_root is not None else None

    @staticmethod
    def _resolve_root(root: str | Path) -> Path:
        path = _absolute(root)
        try:
            resolved = path.resolve(strict=True)
        except OSError as exc:
            raise ValueError(f"授权根目录不存在或不可访问：{path}") from exc
        if not resolved.is_dir():
            raise ValueError(f"授权根必须是目录：{path}")
        return resolved

    @staticmethod
    def _resolve_out_root(out_root: str | Path) -> Path:
        path = _absolute(out_root)
        # 输出根可以尚不存在，但既有父级不能是链接，否则写入会逃逸。
        _reject_links(path)
        resolved = path.resolve(strict=False)
        if resolved.exists() and not resolved.is_dir():
            raise ValueError(f"输出根必须是目录：{resolved}")
        return resolved

    def resolve_read(self, raw: str) -> Path:
        """把用户给的读路径解析成授权根内的真实路径。"""
        if not self.roots:
            raise ValueError(
                "服务未配置授权根目录：请用 --allowed-root 或 EDA_MCP_ALLOWED_ROOTS 指定工程目录后重启服务。"
            )
        if not raw or not str(raw).strip():
            raise ValueError("请提供路径。")
        lexical = _absolute(raw)
        _reject_links(lexical)
        try:
            path = lexical.resolve(strict=True)
        except OSError as exc:
            raise ValueError(f"路径不存在或无法访问：{lexical}") from exc
        if not any(path == root or path.is_relative_to(root) for root in self.roots):
            raise ValueError(
                f"路径不在授权根目录内，已拒绝：{path}。"
                "如需访问，请用 --allowed-root 授权该目录后重启服务。"
            )
        return path

    def resolve_write(self, raw: str) -> Path:
        """把用户给的输出路径解析成输出根内的路径（相对路径按输出根展开）。"""
        root = self.out_root
        if root is None:
            raise ValueError("服务未配置输出根目录，已拒绝写入：请用 --out-root 指定输出目录后重启服务。")
        if not raw or not str(raw).strip():
            raise ValueError("请提供输出目录，或省略该参数表示不落盘。")
        candidate = Path(os.path.expandvars(str(raw))).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = Path(os.path.normpath(str(candidate)))
        _reject_links(candidate)
        resolved = candidate.resolve(strict=False)
        if not (resolved == root or resolved.is_relative_to(root)):
            raise ValueError(f"输出目录不在授权输出根内，已拒绝写入：{resolved}。当前输出根为 {root}。")
        return resolved

    def require_out_root(self) -> Path:
        """返回（必要时创建）输出根；输出根未配置时拒绝。"""
        root = self.out_root
        if root is None:
            raise ValueError("服务未配置输出根目录，已拒绝写入：请用 --out-root 指定输出目录后重启服务。")
        _reject_links(root)
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError(f"无法创建输出根目录：{root}（{exc}）") from exc
        return root


# ---------------------------------------------------------------------------
# 结果整形
# ---------------------------------------------------------------------------


def _is_package_dir(path: Path) -> bool:
    return path.is_dir() and all((path / name).is_file() for name in PACKAGE_REQUIRED)


def _locate_package(target: Path) -> Path:
    """识别制造包目录：直接是 package，或 collect 输出目录下的 package/ 子目录。"""
    if target.is_file():
        raise ValueError(f"签核目标是文件而不是目录：{target}。请提供制造包目录，或 signoff_collect 的输出目录。")
    if _is_package_dir(target):
        return target
    nested = target / "package"
    if _is_package_dir(nested):
        return nested
    raise ValueError(
        f"不是可识别的制造包目录：{target}。制造包需同时包含 {' 与 '.join(PACKAGE_REQUIRED)}；"
        "请先用 signoff_collect 导出，或指向包含 package/ 子目录的 collect 输出目录。"
    )


def _sort_key(finding: Any) -> tuple[int, str, str, str]:
    """严重度从高到低，同级别按代码/位号/引脚稳定排序。"""
    return (
        -SEVERITY_ORDER.get(getattr(finding, "severity", ""), 0),
        getattr(finding, "code", ""),
        getattr(finding, "refdes", ""),
        getattr(finding, "pin", ""),
    )


def _sorted_findings(findings: list[Any]) -> list[Any]:
    return sorted(findings, key=_sort_key)


def _finding_brief(finding: Any) -> dict[str, Any]:
    """精简判定：去掉体积最大的 evidence，保留可定位、可复核的字段。"""
    return {
        "code": finding.code,
        "severity": finding.severity,
        "severity_label": SEVERITY_LABELS.get(finding.severity, finding.severity),
        "message": finding.message,
        "net": finding.net,
        "refdes": finding.refdes,
        "pin": finding.pin,
        "layer": finding.layer,
        "x_mm": finding.x,
        "y_mm": finding.y,
        "expected": finding.expected,
        "actual": finding.actual,
    }


def _counts_payload(report: Any) -> dict[str, int]:
    counts = report.counts() or {}
    return {level: int(counts.get(level, 0)) for level in ("blocker", "error", "warn", "info")}


def _stats_payload(report: Any, elapsed_ms: int) -> dict[str, Any]:
    """关键规模与性能数字：规模取 report.stats，分阶段耗时直接回传。"""
    raw = dict(getattr(report, "stats", None) or {})
    scale_keys = (
        "gerber_layers",
        "ipc_records",
        "ipc_pins",
        "ipc_vias",
        "pcb_pads",
        "s1_nets",
        "s1_pins",
        "cpl_placements",
        "bom_lines",
        "board_components",
    )
    stats: dict[str, Any] = {
        "scale": {key: raw[key] for key in scale_keys if key in raw},
        "elapsed_ms": elapsed_ms,
        "findings_total": len(getattr(report, "findings", []) or []),
    }
    if raw.get("artwork"):
        stats["artwork"] = raw["artwork"]
    stage_ms = {key: value for key, value in raw.items() if key.endswith("_ms")}
    if stage_ms:
        stats["stage_ms"] = stage_ms
    return stats


def _explain_payload() -> dict[str, Any]:
    return {
        "ok": True,
        "count": len(SIGNOFF_CODES),
        "codes": SIGNOFF_CODES,
        "severity_labels": SEVERITY_LABELS,
        "verdicts": VERDICT_LABELS,
        "note": "code 是稳定契约；解释结果时请引用 code，文案可能随版本调整。",
    }


def _read_error(exc: Exception) -> str:
    if isinstance(exc, OSError):
        return f"读取制造包失败：{exc}"
    return str(exc)


def _collect_error(exc: Exception) -> str:
    from signoff.collect import CollectError

    if isinstance(exc, CollectError):
        hint = ""
        if exc.step == "find_cli":
            hint = "（安装嘉立创EDA专业版，或用 --cli 指定 lceda-pro.exe 路径，或设置 LCEDA_CLI 环境变量）"
        return f"导出制造包失败：{exc}{hint}"
    if isinstance(exc, OSError):
        return f"导出制造包失败：{exc}"
    return f"导出制造包失败（{type(exc).__name__}）：{exc}"


# ---------------------------------------------------------------------------
# 工具实现（与 MCPServer 注册分离，便于测试直接替换依赖）
# ---------------------------------------------------------------------------


async def _check_package(
    access: SignoffAccess,
    check_func: Callable[..., Any],
    package_path: str,
    *,
    with_artwork: bool = True,
    out_dir: str = "",
) -> dict[str, Any]:
    try:
        target = access.resolve_read(package_path)
        package = _locate_package(target)
        run_dir = access.resolve_write(out_dir) if str(out_dir or "").strip() else None
        started = time.perf_counter()
        result = await asyncio.to_thread(check_func, package, out_dir=run_dir, with_artwork=bool(with_artwork))
        elapsed_ms = int((time.perf_counter() - started) * 1000)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": _read_error(exc)}
    except Exception as exc:  # noqa: BLE001 - MCP 客户端只接受结构化失败
        return {"ok": False, "error": f"签核未完成（{type(exc).__name__}）：{exc}"}

    report = getattr(result, "report", None)
    if report is None:
        return {"ok": False, "error": "签核实现没有返回报告对象，无法给出结论。"}
    findings = list(getattr(report, "findings", []) or [])
    artifacts = dict(getattr(result, "artifacts", None) or {})
    return {
        "ok": True,
        "package_dir": str(package),
        "project": getattr(report, "project", ""),
        "verdict": getattr(report, "verdict", "UNKNOWN"),
        "verdict_label": VERDICT_LABELS.get(getattr(report, "verdict", ""), ""),
        "counts": _counts_payload(report),
        "findings": [_finding_brief(f) for f in _sorted_findings(findings)[:MAX_FINDINGS]],
        "findings_total": len(findings),
        "findings_truncated": len(findings) > MAX_FINDINGS,
        "stats": _stats_payload(report, elapsed_ms),
        "report_paths": artifacts,
    }


async def _collect_package(
    access: SignoffAccess,
    collect_func: Callable[..., Any],
    project_path: str,
) -> dict[str, Any]:
    try:
        project = access.resolve_read(project_path)
        out_root = access.require_out_root()
        result = await asyncio.to_thread(collect_func, project, out_root)
    except Exception as exc:  # noqa: BLE001 - 导出失败统一转成可操作提示
        return {"ok": False, "error": _collect_error(exc)}

    payload = result.as_dict() if hasattr(result, "as_dict") else dict(result)
    files = dict(payload.get("files") or {})
    unchanged_raw = files.pop("original_unchanged", "")
    unchanged = str(unchanged_raw).strip().lower() in {"true", "1", "yes", "是"}
    return {
        "ok": True,
        "out_dir": str(payload.get("out_dir") or ""),
        "package_dir": str(payload.get("package_dir") or ""),
        "manifest": str(payload.get("manifest") or ""),
        "files": files,
        "steps": payload.get("steps") or [],
        "warnings": payload.get("warnings") or [],
        "original_unchanged": unchanged,
    }


async def _run_benchmark(
    access: SignoffAccess,
    benchmark_func: Callable[..., Any],
    package_path: str,
    *,
    kinds: list[str] | None = None,
    out_dir: str = "",
) -> dict[str, Any]:
    try:
        target = access.resolve_read(package_path)
        package = _locate_package(target)
        run_dir = access.resolve_write(out_dir) if str(out_dir or "").strip() else None
        chosen = _normalize_kinds(kinds)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": _read_error(exc)}

    try:
        summary = await asyncio.to_thread(
            benchmark_func, package, out_dir=run_dir, kinds=set(chosen) if chosen else None
        )
    except Exception as exc:  # noqa: BLE001 - 基准失败也返回结构化错误
        return {"ok": False, "error": f"缺陷注入基准未完成（{type(exc).__name__}）：{exc}"}

    clean = dict(summary.get("clean") or {})
    clean_brief = {
        "verdict": clean.get("verdict"),
        "findings": clean.get("findings"),
        "error_or_blocker": clean.get("error_or_blocker"),
        "runtime_ms": clean.get("runtime_ms"),
    }
    bad = clean.get("bad") or []
    if bad:
        # 误报明细只给前 5 条精简信息，避免一次回传过大。
        clean_brief["examples"] = [
            {"code": item.get("code"), "severity": item.get("severity"), "message": item.get("message")}
            for item in bad[:5]
        ]
    per_kind = {
        kind: {
            "detected": int(stat.get("detected", 0)),
            "total": int(stat.get("total", 0)),
            "recall": stat.get("recall"),
        }
        for kind, stat in (summary.get("by_kind") or {}).items()
    }
    report_paths = (
        {"json": str(run_dir / "benchmark.json"), "md": str(run_dir / "benchmark.md")} if run_dir else {}
    )
    return {
        "ok": True,
        "package_dir": str(package),
        "kinds": sorted(chosen) if chosen else "all",
        "clean": clean_brief,
        "total": summary.get("total"),
        "detected": summary.get("detected"),
        "recall": summary.get("recall"),
        "per_kind": per_kind,
        "avg_ms": summary.get("avg_runtime_ms"),
        "report_paths": report_paths,
    }


def _normalize_kinds(kinds: list[str] | None) -> set[str]:
    if kinds is None:
        return set()
    if not isinstance(kinds, (list, tuple, set)):
        raise ValueError("kinds 必须是字符串数组，例如 [\"cpl_rotation\"]。")
    picked = {str(item).strip() for item in kinds if str(item).strip()}
    if not picked:
        raise ValueError("kinds 不能是空数组；不传该参数表示跑全部变异类型。")
    unknown = sorted(picked - set(KNOWN_BENCH_KINDS))
    if unknown:
        raise ValueError(
            f"未知的缺陷变异类型：{'、'.join(unknown)}；可选：{'、'.join(KNOWN_BENCH_KINDS)}。"
        )
    return picked


# ---------------------------------------------------------------------------
# MCP 服务装配
# ---------------------------------------------------------------------------


def create_signoff_server(
    roots: list[str | Path],
    *,
    out_root: str | Path | None = DEFAULT_OUT_ROOT,
    collect_func: Callable[..., Any] | None = None,
    check_func: Callable[..., Any] | None = None,
    benchmark_func: Callable[..., Any] | None = None,
    cli: str | None = None,
) -> MCPServer:
    """装配 stdio MCP 服务；三个 func 参数用于测试注入，默认走真实实现。"""
    access = SignoffAccess(roots, out_root=out_root)

    collector = collect_func
    if collector is None:

        def _default_collect(project: Path, out_dir: Path) -> Any:
            from signoff.collect import collect

            return collect(project, out_dir, cli=cli)

        collector = _default_collect

    checker = check_func
    if checker is None:

        def _default_check(package: Path, **kwargs: Any) -> Any:
            from signoff.check import run_check

            return run_check(package, **kwargs)

        checker = _default_check

    bench = benchmark_func
    if bench is None:

        def _default_benchmark(package: Path, **kwargs: Any) -> Any:
            from signoff.benchmark import run_benchmark

            return run_benchmark(package, **kwargs)

        bench = _default_benchmark

    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    export = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    server = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS)

    @server.tool(annotations=readonly)
    async def signoff_check_package(
        package_path: str,
        with_artwork: bool = True,
        out_dir: str = "",
    ) -> dict[str, Any]:
        """对已导出的制造包做离线签核（纯本地，不调用 EDA）。

        package_path 可以是制造包目录，也可以是 signoff_collect 的输出目录（内含 package/ 子目录）。
        with_artwork=False 时跳过 Gerber 反推连通性，只做源侧对账（更快）。
        out_dir 非空时把 JSON/Markdown/HTML 报告写到 --out-root 下的该目录，并在 report_paths 返回路径。
        """
        return await _check_package(
            access, checker, package_path, with_artwork=with_artwork, out_dir=out_dir
        )

    @server.tool(annotations=export)
    async def signoff_collect(project_path: str) -> dict[str, Any]:
        """用嘉立创EDA专业版 CLI 导出制造包到 --out-root 下的时间戳目录（本服务唯一的写操作）。

        导出前会复制工程副本再打开，并对比工程文件哈希确认原工程未被改动（original_unchanged）。
        CLI 不可用时返回可操作提示（安装专业版、用 --cli 指定 lceda-pro.exe 或设置 LCEDA_CLI）。
        """
        return await _collect_package(access, collector, project_path)

    @server.tool(annotations=readonly)
    async def signoff_benchmark(
        package_path: str,
        kinds: list[str] | None = None,
        out_dir: str = "",
    ) -> dict[str, Any]:
        """跑缺陷注入基准：在真实制造包上做单点变异，量化召回率、误报与耗时。

        kinds 省略时跑全部变异类型；传数组时只跑指定类型（建议先用 ["cpl_rotation"] 确认链路）。
        out_dir 非空时把 benchmark.json / benchmark.md 写到 --out-root 下的该目录。
        """
        return await _run_benchmark(access, bench, package_path, kinds=kinds, out_dir=out_dir)

    @server.tool(annotations=readonly)
    async def signoff_explain_codes() -> dict[str, Any]:
        """返回全部签核问题代码（S1_S2_*、PAD_*、ARTWORK_*、CPL_*、BOM_* 等）的中文含义表。

        用于向用户解释签核结果；不读文件、不调用 EDA。
        """
        return _explain_payload()

    return server


def _load_env_file() -> None:
    """可选加载仓库根目录的 .env；没装 python-dotenv 时静默跳过。

    python-dotenv 只是便利项，不是运行必需：宿主通常已经在环境变量里给了凭据，
    缺包时不能让整个 MCP 服务起不来。
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(Path(__file__).resolve().with_name(".env"), override=False)


def main() -> None:
    _load_env_file()
    parser = argparse.ArgumentParser(description="投板签核（tapeout-signoff）stdio MCP 服务")
    parser.add_argument(
        "--allowed-root",
        action="append",
        default=[],
        help="授权读取的工程根目录，可重复；也可用 EDA_MCP_ALLOWED_ROOTS（JSON 字符串数组）",
    )
    parser.add_argument(
        "--out-root",
        default=DEFAULT_OUT_ROOT_TEXT,
        help=f"输出根目录，只有该目录内允许写（默认 {DEFAULT_OUT_ROOT_TEXT}）",
    )
    parser.add_argument("--cli", default=None, help="嘉立创EDA专业版 CLI 路径（默认自动查找，也可设 LCEDA_CLI）")
    arguments = parser.parse_args()
    try:
        env_roots = json.loads(os.getenv("EDA_MCP_ALLOWED_ROOTS", "[]"))
        if not isinstance(env_roots, list) or not all(isinstance(item, str) for item in env_roots):
            raise ValueError
    except ValueError:
        parser.error("EDA_MCP_ALLOWED_ROOTS 必须是 JSON 字符串数组。")
    try:
        server = create_signoff_server(
            arguments.allowed_root or env_roots,
            out_root=arguments.out_root,
            cli=arguments.cli,
        )
    except (ValueError, OSError) as exc:
        parser.error(f"服务初始化失败：{exc}")
    # stdio 协议专用 stdout；诊断不打印密钥或业务图纸内容。
    server.run(transport="stdio")


if __name__ == "__main__":
    main()