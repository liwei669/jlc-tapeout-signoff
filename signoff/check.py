"""签核主流程：读一包制造文件，跑全部检查，产出报告。

数据来源与代号：
- S1  原理图网表（sch_netlist.asc，PADS 格式）——设计意图
- S2  PCB 焊盘（pads.json，嘉立创EDA API）——PCB 设计真值
- S2.5 IPC-D-356A（ipc356a.txt，逐焊盘网络/坐标）——导出器真值（与 Gerber 同源，只做对账/锚点）
- S3  Gerber + 钻孔反推的物理连通性——板厂实际会做出来的东西
- S4  CPL/BOM/叠层——贴片与工艺真值
"""
from __future__ import annotations

import fnmatch
import math
import os
import re
import time
import traceback
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import compare, raster, roles, topology
from .models import (
    merge_case_variant_nets,
    BOTTOM,
    THROUGH,
    TOP,
    BomTable,
    Finding,
    NetGraph,
    Pad,
    PadTable,
    PlacementTable,
    Report,
    graph_from_pads,
)
from .package import PackageData, load_package
from .report import write_reports

MIL_MM = 0.0254


@dataclass
class CheckResult:
    package: Path | None
    report: Report
    artifacts: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)


def _pin_map(table: PadTable) -> dict[tuple[str, str], Pad]:
    return {p.key: p for p in table.pads}


def _net_of(graph: NetGraph, pin: tuple[str, str]) -> str:
    for name, group in graph.nets.items():
        if pin in group:
            return name
    return ""


def _analyse_pour_ring(conn: raster.ArtworkConnectivity, pad) -> dict[int, dict]:
    """分析焊盘四周的同网络铺铜：返回 pid -> {hits, spokes, rule}。

    规则：
    - solid：环上 >=18/24 方向是铜（实心直连）；
    - thermal：环上有 >=2 段连续铜（辐条）且总覆盖 >=4/24（热焊盘）；
    - 其他：没有铺铜连接（反焊盘隔离或真孤立）。
    """
    detail: dict[int, dict] = {}
    if not getattr(conn, "pours", None):
        return detail
    half = max(pad.w or 0, pad.h or 0) / 2
    layers = raster._pad_layers(pad, sorted(conn.labels))
    for index, pour in enumerate(conn.pours):
        if pour.get("layer") not in layers:
            continue
        pour_net = pour.get("net")
        # 已知归属别的网络的铺铜，不能算作"同网络铺铜包围"
        if pour_net is not None and pad.net and pour_net != pad.net:
            continue
        region = pour.get("region")
        if region is None:
            continue
        best_hits = 0
        best_spokes = 0
        for radius in (half + 0.55, half + 0.75, half + 0.95):
            ring = []
            for k in range(24):
                angle = k * math.pi / 12.0
                x = pad.x + radius * math.cos(angle)
                y = pad.y + radius * math.sin(angle)
                ring.append(1 if raster._point_in_region(x, y, region) else 0)
            hits = sum(ring)
            spoke = 0
            run = 0
            for value in ring + ring[:1]:
                if value:
                    run += 1
                else:
                    if run >= 2:
                        spoke += 1
                    run = 0
            # 环形首尾相接：若首尾都是铜，合并成一段
            if ring[0] and ring[-1]:
                spoke = max(0, spoke)
            if hits > best_hits or (hits == best_hits and spoke > best_spokes):
                best_hits, best_spokes = hits, spoke
        if best_hits >= 18:
            detail[index] = {"hits": best_hits, "spokes": best_spokes, "rule": "solid"}
        elif best_spokes >= 2 and best_hits >= 4:
            detail[index] = {"hits": best_hits, "spokes": best_spokes, "rule": "thermal"}
    return detail


def _pour_ids_around(conn: raster.ArtworkConnectivity, pad) -> set[int]:
    """焊盘中心虽不在铺铜多边形里（隔离孔/热焊盘），但四周有同网络铺铜连接时返回这些铺铜编号。

    规则见 `_analyse_pour_ring`：实心直连或热焊盘辐条都算连接，反焊盘隔离不算。
    """
    return set(_analyse_pour_ring(conn, pad))


def _pour_connects_all(conn: raster.ArtworkConnectivity, pads: list) -> bool:
    """这些焊盘是否落在同一块同网络铺铜上（铺铜是同一块铜 → 物理上连通）。"""
    if not pads:
        return False
    sets = []
    for pad in pads:
        if pad is None or not pad.plated:
            return False
        ids = _pour_ids_around(conn, pad)
        if not ids:
            return False
        sets.append(ids)
    common = set.intersection(*sets)
    return bool(common)


def _artwork_findings(
    graph_s1: NetGraph,
    conn: raster.ArtworkConnectivity,
    mechanical_refs: set[str] | None = None,
    *,
    ambiguous_refs: set[str] | None = None,
    two_pin_refs: set[str] | None = None,
    stats: dict | None = None,
    images: dict | None = None,
) -> list[Finding]:
    """把 artwork 的物理连通域与 S1 网络划分对照，区分开路/短路/焊盘缺失/对位偏差。

    mechanical_refs 里的位号是结构件/安装孔：它们的"焊盘"是孔环，不是可焊焊盘，
    逐焊盘找 Gerber 闪光必然误报，这里直接跳过这类位号。
    """
    findings: list[Finding] = []
    mechanical = mechanical_refs or set()
    ambiguous = ambiguous_refs or set()
    two_pin = two_pin_refs or set()
    stats = stats if stats is not None else {}
    skipped_ambiguous = 0
    pad_map = _pin_map(conn.pads)
    node_pins: dict[int, list[tuple[str, str]]] = {}
    for pin, nodes in sorted(conn.pad_nodes.items()):
        for gid in nodes:
            node_pins.setdefault(gid, []).append(pin)

    # 1) 焊盘在 artwork 上没有铜：漏画焊盘、整层偏出
    for pin in sorted(graph_s1.pins()):
        sample = pad_map.get(pin)
        if sample is None or conn.pad_nodes.get(pin):
            continue
        if sample.refdes in mechanical:
            continue
        findings.append(
            Finding(
                code="ARTWORK_PAD_NO_COPPER",
                severity="error",
                message=f"焊盘 {sample.refdes}.{sample.pin}（{sample.net}）在 artwork 对应层上没有采样到铜",
                net=sample.net,
                refdes=sample.refdes,
                pin=sample.pin,
                x=sample.x,
                y=sample.y,
                layer=sample.side,
                expected="焊盘所在层应有铜",
                actual="采样点为空",
                evidence={"side": sample.side, "plated": sample.plated, "size": [sample.w, sample.h]},
            )
        )

    # 2) 同一个焊盘自己被拉开（多层焊盘只连上了一层）
    for pin, nodes in conn.pad_nodes.items():
        if len(nodes) < 2:
            continue
        sample = pad_map.get(pin)
        findings.append(
            Finding(
                code="ARTWORK_OPEN",
                severity="error",
                message=f"焊盘 {pin[0]}.{pin[1]} 的各层落在 {len(nodes)} 个互不连通的铜岛上（孔没把层连起来）",
                net=sample.net if sample else "",
                refdes=pin[0],
                pin=pin[1],
                x=sample.x if sample else None,
                y=sample.y if sample else None,
                expected="同一焊盘各层应由金属化孔连通",
                actual=f"{len(nodes)} 个独立节点",
                evidence={"nodes": nodes},
            )
        )

    # 3) 开路：S1 的同一个网络，在 artwork 上跨了多个连通域
    #    只对"每个引脚都能在 artwork 上采到铜"的网络下结论：采样不到的网络
    #    （例如平面网络焊盘未出现在 IPC-356 里）无法判断，跳过并计数。
    skipped_nets = 0
    for net, pins in sorted(graph_s1.nets.items()):
        if len(pins) < 2:
            continue
        if any(p not in pad_map or not conn.pad_nodes.get(p) for p in pins):
            skipped_nets += 1
            continue
        nodes: dict[int, list[tuple[str, str]]] = {}
        for pin in sorted(pins):
            for gid in conn.pad_nodes.get(pin, []):
                nodes.setdefault(gid, []).append(pin)
        if len(nodes) > 1:
            ordered = sorted(nodes.items(), key=lambda kv: (len(kv[1]), kv[0]))
            gid, isolated = ordered[0]
            isolated = sorted(isolated)
            # 位号重复时 (位号, 引脚号) 对应的物理焊盘不唯一，artwork 采样配对不可靠，
            # 这类开路结论不输出（重复位号已在别处显式诊断）。
            if any(pin[0] in ambiguous for pin in pins):
                skipped_ambiguous += 1
                continue
            sample = pad_map.get(isolated[0])
            isolated_pads = [pad_map.get(pin) for pin in isolated]
            blocks = [sorted(pins) for _, pins in ordered]
            all_pads = [pad_map.get(pin) for block in blocks for pin in block]
            # 整网分裂块都是"落在同网络铺铜隔离孔里"的直连/花焊盘焊盘：本版铺铜不进栅格，
            # 这是建模边界而不是真开路，降级为 info 让用户核对铺铜，不再报 error。
            pour_surrounded = (
                len(blocks) > 2
                and all(pad is not None and pad.plated for pad in all_pads)
                and all(bool(_pour_ids_around(conn, pad)) for pad in all_pads)
            )
            # 只要求"被隔离的那一块"靠同网络铺铜包围：整网所有焊盘都被铺铜包围太严，
            # 会把"只有一两个焊盘通过铺铜连接"的 GND/电源网络误判成开路。
            pour_bound_isolated = bool(isolated_pads) and all(
                pad is not None and bool(_pour_ids_around(conn, pad)) for pad in isolated_pads
            )
            if pour_surrounded or pour_bound_isolated:
                findings.append(
                    Finding(
                        code="ARTWORK_POUR_CONNECTED",
                        severity="warn",
                        message=(
                            f"网络 {net} 在纯铜图元模型里分成 {len(nodes)} 块，"
                            + (
                                "这些焊盘四周都被同一块同网络铺铜包围"
                                if pour_surrounded
                                else "被隔离的焊盘四周被同网络铺铜包围"
                            )
                            + "（直连/花焊盘，铺铜未进入本版铜连通性模型）；判为建模边界，需人工确认铺铜连通性"
                        ),
                        net=net,
                        refdes=sample.refdes if sample else "",
                        pin=sample.pin if sample else "",
                        x=sample.x if sample else None,
                        y=sample.y if sample else None,
                        expected=f"同一网络 {len(pins)} 个引脚全部连通",
                        actual=f"纯铜模型 {len(nodes)} 块，铺铜直连",
                        evidence={
                            "blocks": len(blocks),
                            "pour_connected": True,
                            "rule": "all_pads_pour_surrounded" if pour_surrounded else "isolated_block_pour_surrounded",
                            "sample_pins": [f"{r}.{p}" for r, p in isolated[:6]],
                        },
                    )
                )
                continue
            # 隔离块里只有两脚无源器件（LED 阴极、滤波电容、限流电阻）时，
            # 影响的是指示或局部去耦，不阻断整板功能：降为 warn 交人工确认，
            # 而不是把一块已制造、功能正常的板判成 FAIL。
            low_impact = bool(isolated) and all(pin[0] in two_pin for pin in isolated)
            findings.append(
                Finding(
                    code="ARTWORK_OPEN_LOW_IMPACT" if low_impact else "ARTWORK_OPEN",
                    severity="warn" if low_impact else "error",
                    message=(
                        f"网络 {net} 在 artwork 上分裂成 {len(nodes)} 块，被隔离的只有两脚无源器件"
                        f"（{'、'.join(f'{r}.{p}' for r, p in isolated[:6])}）；"
                        "影响的是指示/局部去耦，需确认这些器件是否必装"
                        if low_impact
                        else f"网络 {net} 在 artwork 上分裂成 {len(nodes)} 块，图纸连通性与设计意图不一致（开路风险）"
                    ),
                    net=net,
                    refdes=sample.refdes if sample else "",
                    pin=sample.pin if sample else "",
                    x=sample.x if sample else None,
                    y=sample.y if sample else None,
                    expected=f"同一网络 {len(pins)} 个引脚全部连通",
                    actual="断开于 " + "、".join(f"{r}.{p}" for r, p in isolated),
                    evidence={
                        "node": gid,
                        "isolated_pins": [f"{r}.{p}" for r, p in isolated],
                        "all_nodes": {str(k): [f"{r}.{p}" for r, p in v] for k, v in nodes.items()},
                    },
                )
            )

    if skipped_ambiguous:
        stats["artwork_skipped_duplicate_identity"] = skipped_ambiguous
    if skipped_nets:
        findings.append(
            Finding(
                code="ARTWORK_OPEN_SKIPPED",
                severity="info",
                message=f"{skipped_nets} 个网络的引脚未全部出现在 artwork 采样里（IPC-356 未覆盖），本次不对这些网络下开路结论",
                expected="全部网络可采样",
                actual=f"{skipped_nets} 个网络跳过",
            )
        )

    # 4) 短路：artwork 的同一个连通域，被 S1 划成了多个网络
    for gid, pins in node_pins.items():
        nets: dict[str, list[tuple[str, str]]] = {}
        for pin in pins:
            name = _net_of(graph_s1, pin)
            if name:
                nets.setdefault(name, []).append(pin)
        if len(nets) > 1:
            # 位号重复时焊盘身份不唯一，采样配对可能把不同物理器件的焊盘认成同一个，
            # 这类"短路"不能作为板级结论输出（重复位号已在别处显式诊断）。
            if any(pin[0] in ambiguous for pin in pins):
                skipped_ambiguous += 1
                continue
            names = sorted(nets)
            first = pad_map.get(sorted(pins)[0])
            findings.append(
                Finding(
                    code="ARTWORK_SHORT",
                    severity="blocker",
                    message=f"artwork 上 {len(names)} 个不同网络连成了同一块铜（短路）：{' + '.join(names)}",
                    net=" + ".join(names),
                    refdes=first.refdes if first else "",
                    pin=first.pin if first else "",
                    x=first.x if first else None,
                    y=first.y if first else None,
                    expected="不同网络必须电气隔离",
                    actual=f"连通域 {gid} 包含 " + "、".join(f"{n}({len(v)}脚)" for n, v in sorted(nets.items())),
                    evidence={n: [f"{r}.{p}" for r, p in v] for n, v in nets.items()},
                )
            )

    # 5) 焊盘闪光缺失/明显偏小：漏画焊盘、焊盘被裁、只有引线没有盘
    #    覆盖率按"最近焊盘闪光面积 / IPC 焊盘面积"算；IPC 的焊盘尺寸口径常含
    #    阻焊开窗余量，正常也会小于 100%，所以只有明显偏小才算缺陷。
    sampling_only = getattr(conn, "sampling_only", set()) or set()
    region_drawn = getattr(conn, "pad_region_drawn", set()) or set()
    for pin, cover in conn.pad_coverage.items():
        if cover >= 0.75:
            continue
        if pin[0] in mechanical:
            continue
        # 过孔测试点只是采样点，铜环中心本来就不等于测试点坐标，不能按焊盘判
        if pin in sampling_only or str(pin[0]).upper().startswith("VIA"):
            continue
        # 区域绘制焊盘（带孔多边形/大焊盘）：没有独立闪光，覆盖率已按铜像素算过
        if pin in region_drawn:
            continue
        sample = pad_map.get(pin)
        detail = conn.pad_layer_geometry.get(pin, {})
        worst_layer = min(detail, key=lambda k: detail[k][0]) if detail else ""
        findings.append(
            Finding(
                code="ARTWORK_PAD_INCOMPLETE" if cover < 0.25 else "ARTWORK_PAD_SMALL",
                severity="error" if cover < 0.25 else "warn",
                message=(
                    f"焊盘 {pin[0]}.{pin[1]} 在 artwork 上找不到对应闪光（覆盖率 {cover * 100:.0f}%）"
                    if cover < 0.25
                    else f"焊盘 {pin[0]}.{pin[1]} 的闪光面积只有 IPC 焊盘的 {cover * 100:.0f}%，口径差异需确认"
                ),
                net=sample.net if sample else "",
                refdes=pin[0],
                pin=pin[1],
                x=sample.x if sample else None,
                y=sample.y if sample else None,
                layer=worst_layer,
                expected="100%",
                actual=f"{cover * 100:.0f}%",
                evidence={"coverage": cover, "per_layer": detail},
            )
        )

    if region_drawn:
        findings.append(
            Finding(
                code="ARTWORK_PAD_REGION_DRAWN",
                severity="info",
                message=(
                    f"{len(region_drawn)} 个焊盘用区域轮廓绘制（没有独立闪光，例如带孔多边形焊盘、"
                    "异形大焊盘）：覆盖率按铜像素计算，不参与闪光位置/偏移判定，需人工确认铜环完整"
                ),
                expected="焊盘有独立闪光",
                actual=f"{len(region_drawn)} 个区域绘制焊盘",
                evidence={"count": len(region_drawn), "pads": sorted(f"{r}.{p}" for r, p in region_drawn)[:20]},
            )
        )

    # 6) 焊盘中心偏移：整层对位偏差（连通性可能还通，但焊接会偏）
    flash_indexes_local = {
        name: raster._FlashIndex(img) for name, img in (images or {}).items() if getattr(img, "flashes", None)
    }
    for pin, (dx, dy) in conn.pad_offset.items():
        mag = (dx * dx + dy * dy) ** 0.5
        if mag <= 0.15:
            continue
        if pin[0] in mechanical:
            continue
        if pin in sampling_only or str(pin[0]).upper().startswith("VIA"):
            continue
        if pin in region_drawn:
            continue
        # 铜中心是按采样铜块算的：走线/铺铜/热焊盘辐条会把重心拉偏，不是焊盘真的移了。
        # 闪光坐标（Gerber 图元位置）才是判定"焊盘位置"的权威证据：
        # 闪光位置正常就跳过这条，避免把"有走线连进来的焊盘"全报成偏移。
        sample = pad_map.get(pin)
        if sample is not None and flash_indexes_local:
            # 只看"铜中心偏移最大的那一层"的闪光：通孔焊盘顶层正常、底层偏了，
            # 不能因为顶层合格就放过这层的偏移。
            worst_layer = conn.pad_offset_layer.get(pin) or ""
            layers = [worst_layer] if worst_layer in flash_indexes_local else _pad_layers_of(sample)
            flash_offset = None
            for layer in layers:
                index = flash_indexes_local.get(layer)
                if index is None:
                    continue
                flash = index.closest(sample.x, sample.y, 2.0)
                if flash is None:
                    continue
                offset = ((flash.x - sample.x) ** 2 + (flash.y - sample.y) ** 2) ** 0.5
                flash_offset = offset if flash_offset is None else min(flash_offset, offset)
            if flash_offset is not None and flash_offset <= 0.12:
                continue
        sample = pad_map.get(pin)
        findings.append(
            Finding(
                code="ARTWORK_PAD_OFFSET",
                severity="error" if mag > 0.3 else "warn",
                message=f"焊盘 {pin[0]}.{pin[1]} 的铜中心相对设计位置偏移 {mag:.3f}mm（层偏/对位误差）",
                net=sample.net if sample else "",
                refdes=pin[0],
                pin=pin[1],
                x=sample.x if sample else None,
                y=sample.y if sample else None,
                layer=conn.pad_offset_layer.get(pin, ""),
                expected="<=0.15 mm",
                actual=f"({dx:+.3f}, {dy:+.3f}) mm",
                evidence={"offset_mm": [dx, dy], "per_layer": conn.pad_layer_geometry.get(pin, {})},
            )
        )
    return findings


def _pair_by_position(
    left: list, right: list
) -> list[tuple[object, object]]:
    """把同一 (位号, 引脚) 下的多个焊盘按坐标就近配对。

    一个引脚号可能对应多个物理焊盘（拨码开关的 4 个公共脚、连接器屏蔽脚、多个 GND 脚）。
    只按 (位号, 引脚) 取唯一值会把它们配错，实测 6 层 FPGA 板上 SW4.4 因此误报
    7.199mm 的坐标不一致。这里对多焊盘情况做贪心最近配对，配对后再比坐标。
    """
    pairs: list[tuple[float, object, object]] = []
    for a in left:
        for b in right:
            distance = math.hypot(a.x - b.x, a.y - b.y)
            pairs.append((distance, a, b))
    pairs.sort(key=lambda item: item[0])
    used_left: set[int] = set()
    used_right: set[int] = set()
    matched: list[tuple[object, object]] = []
    for _, a, b in pairs:
        if id(a) in used_left or id(b) in used_right:
            continue
        used_left.add(id(a))
        used_right.add(id(b))
        matched.append((a, b))
    return matched


def _split_ambiguous(findings: list, refs: set[str], stats: dict, stage: str) -> list:
    """把"涉及重复位号"的结论从结果里摘出来，只统计数量，不输出假差异。"""
    if not refs:
        return findings
    kept = []
    dropped = 0
    for finding in findings:
        if _touches_refdes(finding, refs):
            dropped += 1
            continue
        kept.append(finding)
    if dropped:
        stats[f"{stage}_skipped_duplicate_identity"] = dropped
    return kept


def _duplicate_refdes(data) -> dict[str, int]:
    """找出"同一位号对应多个物理器件"的情况（PCB 位姿与 CPL 两源取最大值）。

    真实开源板上确实存在：一块板里 12 个 C1、5 个 C2。这时 `(位号, 引脚号)`
    不再是唯一的物理对象身份，按位号做的集合运算会把不同器件压成一个。
    """
    counts: dict[str, int] = {}
    components = getattr(data, "components", None)
    if components is not None:
        for comp in components.components:
            if comp.refdes:
                counts[comp.refdes] = counts.get(comp.refdes, 0) + 1
    cpl = getattr(data, "cpl", None)
    if cpl is not None:
        per_ref: dict[str, int] = {}
        for place in cpl.placements:
            if place.refdes:
                per_ref[place.refdes] = per_ref.get(place.refdes, 0) + 1
        for ref, count in per_ref.items():
            counts[ref] = max(counts.get(ref, 0), count)
    return {ref: count for ref, count in sorted(counts.items()) if count > 1}


def _pin_refdes(text: str) -> str:
    value = str(text or "")
    return value.rsplit(".", 1)[0] if "." in value else value


def _touches_refdes(finding, refs: set[str]) -> bool:
    """这条结论是否依赖了身份不唯一的位号。"""
    if not refs:
        return False
    if (finding.refdes or "") in refs:
        return True
    evidence = finding.evidence or {}
    for key in ("pins_moved", "pins_merged", "pins_kept", "pins_from_primary"):
        for pin in evidence.get(key) or []:
            if _pin_refdes(pin) in refs:
                return True
    for part in (finding.net or "").replace(" + ", ",").split(","):
        if _pin_refdes(part) in refs:
            return True
    return False


def _check_cpl_instances(cpl, board, duplicates: dict[str, int]) -> list[Finding]:
    """重复位号：按坐标把 CPL 行与器件实例一一配对，逐个实例检查。

    按位号取最后一个实例会漏掉前面的每一个物理器件（实测：把真实 v1.0 主板的
    第一个 C1 旋转 90° 后，旧实现完全没有反应）。
    """
    findings: list[Finding] = []
    comps_all = list(board.components) if board is not None else []
    for ref, count in sorted(duplicates.items()):
        comps = [c for c in comps_all if c.refdes == ref]
        places = [p for p in cpl.placements if p.refdes == ref]
        if len(comps) != len(places):
            findings.append(
                Finding(
                    code="CPL_INSTANCE_COUNT_MISMATCH",
                    severity="error",
                    message=(
                        f"位号 {ref} 在 PCB 上有 {len(comps)} 个物理器件，贴片文件里却有 {len(places)} 行；"
                        "位号重复时无法一一对应，会漏贴或错贴"
                    ),
                    refdes=ref,
                    expected=f"{len(comps)} 行",
                    actual=f"{len(places)} 行",
                    evidence={"components": len(comps), "placements": len(places), "duplicate_count": count},
                )
            )
            continue
        remaining = list(range(len(comps)))
        for place in sorted(places, key=lambda p: (round(p.y, 3), round(p.x, 3))):
            index = min(
                remaining,
                key=lambda i: ((comps[i].x - place.x) ** 2 + (comps[i].y - place.y) ** 2, i),
            )
            remaining.remove(index)
            comp = comps[index]
            label = f"{ref}#{index + 1}"
            position = _cpl_position_finding(label, comp, place, None)
            if position is not None:
                findings.append(position)
            diff = abs((place.rotation - comp.rotation + 180.0) % 360.0 - 180.0)
            if diff > 1.0:
                symmetric = _is_symmetric_180(label, comp, diff)
                findings.append(
                    Finding(
                        code="CPL_ROTATION_SYMMETRIC" if symmetric else "CPL_ROTATION_MISMATCH",
                        severity="info" if symmetric else "error",
                        message=(
                            f"{label}（重复位号 {ref} 的第 {index + 1} 个实例）贴片旋转角 {place.rotation:.1f}° "
                            f"与 PCB 位姿 {comp.rotation:.1f}° 相差 180.0°，两脚对称件电气等价"
                            if symmetric
                            else f"{label}（重复位号 {ref} 的第 {index + 1} 个实例）贴片旋转角 "
                            f"{place.rotation:.1f}° 与 PCB 位姿 {comp.rotation:.1f}° 相差 {diff:.1f}°，会贴错方向"
                        ),
                        refdes=label,
                        x=place.x,
                        y=place.y,
                        expected=f"{comp.rotation:.1f}°",
                        actual=f"{place.rotation:.1f}°",
                        evidence={"duplicate_refdes": ref, "instance": index + 1},
                    )
                )
            side = (place.side or "").strip().upper()[:1]
            expect = {"top": "T", "bottom": "B"}.get(comp.side, "")
            if side and expect and side != expect:
                findings.append(
                    Finding(
                        code="CPL_SIDE_MISMATCH",
                        severity="error",
                        message=f"{label} 在 PCB 上位于{'顶层' if expect == 'T' else '底层'}，贴片文件却标为 {place.side}",
                        refdes=label,
                        x=place.x,
                        y=place.y,
                        expected=expect,
                        actual=place.side,
                        evidence={"duplicate_refdes": ref, "instance": index + 1},
                    )
                )
    return findings


def _fold_coordinate_shifts(findings: list[Finding]) -> list[Finding]:
    """把"整板/整封装一起平移"的坐标差异折叠成一条结论。

    反馈实证：RGY 灯板 37 个焊盘同时报坐标不一致，而 IPC 与 pads.json 的 detail 坐标
    逐脚相同——差异来自封装原点/锚点口径，不是 37 个焊盘各自跑偏；
    HelloWord 的 247 条贴片偏移则是拼板原点整体平移 341.399mm。
    折叠规则：
    1) 同一器件内所有焊盘偏移一致（<=0.03mm）且数量 >=2 -> 一条 PAD_COORD_ANCHOR_SHIFT（warn）；
    2) 全板偏移一致且涉及 >=5 个焊盘 -> 一条 PAD_COORD_BOARD_OFFSET（warn）。
    折叠后保留代表坐标、计数与逐条明细作为证据。
    """
    if len(findings) <= 2:
        return findings
    parsed: list[tuple[Finding, float, float, float, float]] = []
    for finding in findings:
        parts = (finding.actual or "").replace("(", "").replace(")", "").replace(",", " ").split()
        other = (finding.expected or "").replace("(", "").replace(")", "").replace(",", " ").split()
        try:
            parsed.append((finding, float(parts[0]), float(parts[1]), float(other[0]), float(other[1])))
        except (ValueError, IndexError):
            return findings

    # 整体缩放：38 个焊盘一起差同一个比例（实测 2.5396 = mil/0.001in 口径错位），
    # 平移分桶下每个 dx/dy 都不同，永远折不起来。这里先按"坐标比值"识别。
    ratios: list[float] = []
    for _, actual_x, actual_y, expected_x, expected_y in parsed:
        for actual_value, expected_value in ((actual_x, expected_x), (actual_y, expected_y)):
            if abs(actual_value) < 2.0 or abs(expected_value) < 2.0:
                continue  # 靠近原点的坐标比值噪声大
            ratios.append(expected_value / actual_value)
    if len(ratios) >= 5:
        ratios.sort()
        median = ratios[len(ratios) // 2]
        if median > 0:
            close = [value for value in ratios if abs(value / median - 1.0) <= 0.01]
            if len(close) >= 0.9 * len(ratios):
                samples = [f"{f.refdes}.{f.pin}" for f, *_ in parsed[:10]]
                kept_scale = [
                    Finding(
                        code="PAD_COORD_SCALE_MISMATCH",
                        severity="warn",
                        message=(
                            f"{len(parsed)} 个焊盘的 IPC-356 与 PCB 坐标相差同一个比例 "
                            f"×{median:.4f}（{len(close)}/{len(ratios)} 个采样点在 ±1% 内）："
                            "这是导出单位/缩放口径不一致（例如 0.0001in 与 0.001in、mil 与 mm 混用），"
                            "不是每个焊盘各自跑偏；请确认两套导出的单位后重导"
                        ),
                        expected="同一坐标单位",
                        actual=f"整体缩放 ×{median:.4f}",
                        evidence={
                            "scale": round(median, 6),
                            "ratio_samples": [round(value, 6) for value in close[:10]],
                            "count": len(parsed),
                            "samples": samples,
                        },
                    )
                ]
                return kept_scale

    buckets: dict[tuple[float, float], list[Finding]] = {}
    for finding, actual_x, actual_y, expected_x, expected_y in parsed:
        dx = round(actual_x - expected_x, 2)
        dy = round(actual_y - expected_y, 2)
        buckets.setdefault((dx, dy), []).append(finding)
    vector, group = max(buckets.items(), key=lambda item: len(item[1]))
    if len(group) < 2:
        return findings
    by_ref: dict[str, list[Finding]] = {}
    for finding in group:
        by_ref.setdefault(finding.refdes, []).append(finding)
    kept = [finding for finding in findings if finding not in group]
    # 只有偏移横跨多个器件时才是整板/拼板基准问题；单个器件内的一致偏移是封装锚点问题
    if len(by_ref) > 1 and len(group) >= 5:
        kept.append(
            Finding(
                code="PAD_COORD_BOARD_OFFSET",
                severity="warn",
                message=(
                    f"{len(group)} 个焊盘在 IPC-356 与 PCB 数据里的坐标整体相差 "
                    f"({vector[0]:.3f}, {vector[1]:.3f}) mm（同一偏移向量）"
                    "：更像两套导出的坐标原点/拼板基准不同，不是逐个焊盘跑偏；需确认基准后重导"
                ),
                expected="同一坐标系",
                actual=f"整体偏移 ({vector[0]:.3f}, {vector[1]:.3f})",
                evidence={
                    "offset_mm": list(vector),
                    "count": len(group),
                    "refdes": sorted(by_ref)[:20],
                    "samples": [f"{f.refdes}.{f.pin}" for f in group[:10]],
                },
            )
        )
        return kept
    for ref, items in sorted(by_ref.items()):
        if len(items) < 2:
            kept.extend(items)
            continue
        kept.append(
            Finding(
                code="PAD_COORD_ANCHOR_SHIFT",
                severity="warn",
                message=(
                    f"{ref} 的 {len(items)} 个焊盘在 IPC-356 与 PCB 数据里整体相差 "
                    f"({vector[0]:.3f}, {vector[1]:.3f}) mm：更像封装原点/锚点口径不同，"
                    "不是每个焊盘各自跑偏；需确认封装原点后重导"
                ),
                refdes=ref,
                expected="同一锚点",
                actual=f"整体偏移 ({vector[0]:.3f}, {vector[1]:.3f})",
                evidence={
                    "offset_mm": list(vector),
                    "pads": [f"{f.refdes}.{f.pin}" for f in items[:20]],
                    "count": len(items),
                },
            )
        )
    return kept


def _check_pad_coordinates(ipc: PadTable, pads: PadTable) -> list[Finding]:
    """IPC-356 与 pads.json 的焊盘坐标对账；整片同向偏移折叠成一条。"""
    findings: list[Finding] = []
    ipc_groups: dict[tuple[str, str], list] = {}
    for pad in ipc.pads:
        ipc_groups.setdefault(pad.key, []).append(pad)
    pcb_groups: dict[tuple[str, str], list] = {}
    for pad in pads.pads:
        pcb_groups.setdefault(pad.key, []).append(pad)

    for pin, ipc_list in ipc_groups.items():
        pcb_list = pcb_groups.get(pin)
        if not pcb_list:
            continue
        for a, b in _pair_by_position(ipc_list, pcb_list):
            dx = abs(a.x - b.x)
            dy = abs(a.y - b.y)
            if max(dx, dy) <= 0.05:
                continue
            findings.append(
                Finding(
                    code="PAD_COORD_MISMATCH",
                    severity="error",
                    message=f"焊盘 {a.refdes}.{a.pin} 在 IPC-356 与 PCB 数据中的坐标不一致（{dx:.3f}, {dy:.3f} mm）",
                    net=a.net,
                    refdes=a.refdes,
                    pin=a.pin,
                    x=a.x,
                    y=a.y,
                    expected=f"({b.x:.3f}, {b.y:.3f})",
                    actual=f"({a.x:.3f}, {a.y:.3f})",
                    evidence={"ipc": a.__dict__, "pcb": b.__dict__},
                )
            )
    return _fold_coordinate_shifts(findings)


def _check_refdes_sets(cpl: PlacementTable, bom: BomTable, pads: PadTable) -> list[Finding]:
    findings: list[Finding] = []
    pcb_refs = {p.refdes for p in pads.pads if p.refdes}
    cpl_refs = set(cpl.by_refdes())
    bom_refs = bom.refdes_set()
    for ref in sorted(cpl_refs - pcb_refs):
        findings.append(Finding(code="CPL_REFDES_EXTRA", severity="warn", message=f"贴片坐标里有 {ref}，PCB 焊盘里找不到", refdes=ref))
    for ref in sorted(pcb_refs - cpl_refs):
        findings.append(Finding(code="CPL_REFDES_MISSING", severity="warn", message=f"PCB 上有 {ref}，贴片坐标里缺失", refdes=ref))
    for ref in sorted(bom_refs - pcb_refs):
        findings.append(Finding(code="BOM_REFDES_EXTRA", severity="warn", message=f"BOM 里有 {ref}，PCB 焊盘里找不到", refdes=ref))
    for ref in sorted(pcb_refs - bom_refs):
        findings.append(Finding(code="BOM_REFDES_MISSING", severity="error", message=f"PCB 上有 {ref}，BOM 里缺失（会漏贴）", refdes=ref))
    return findings


def _check_stackup(stackup: dict, images: dict) -> list[Finding]:
    findings: list[Finding] = []
    layers = stackup.get("layers") or []
    copper = [l for l in layers if (l.get("kind") or "").lower() == "copper"]
    gerber_copper = [k for k in images if k == TOP or k == BOTTOM or k.startswith("inner")]
    if copper and gerber_copper and len(copper) != len(gerber_copper):
        findings.append(
            Finding(
                code="STACKUP_COPPER_LAYER_MISMATCH",
                severity="warn",
                message=f"叠层铜层数 {len(copper)} 与 Gerber 铜层数 {len(gerber_copper)} 不一致",
                expected=str(len(copper)),
                actual=str(len(gerber_copper)),
            )
        )
    # 多层板按「通孔连通所有铜层」的假设建模（内层已在栅格中建模）。
    # 盲孔/埋孔无法从当前导出物拿到层跨度，必须显式声明这条假设，
    # 否则跨层结论会被误读成“全部校验过”。
    if len(copper) > 2:
        findings.append(
            Finding(
                code="STACKUP_MULTILAYER_ASSUMPTION",
                severity="warn",
                message=(
                    f"该板 {len(copper)} 层铜：已按“通孔连通所有铜层”的假设建模，"
                    "盲孔/埋孔未建模；若板上存在盲埋孔，跨层连通结论需人工复核"
                ),
                expected="通孔全连通假设成立",
                actual=f"{len(copper)} 层铜",
            )
        )
    total = stackup.get("totalThickness")
    unit = (stackup.get("unit") or "mil").lower()
    if isinstance(total, (int, float)) and total > 0:
        mm = total * MIL_MM if unit.startswith("mil") else float(total)
        if not (0.4 <= mm <= 6.0):
            findings.append(
                Finding(
                    code="STACKUP_THICKNESS_SUSPECT",
                    severity="warn",
                    message=f"叠层总厚度 {mm:.3f}mm 超出常见范围（0.4–6.0mm）",
                    expected="0.4–6.0 mm",
                    actual=f"{mm:.3f} mm",
                )
            )
    return findings


PIN_CODES = {"S1_S2_PIN_MISSING", "S1_S2_PIN_EXTRA"}
# 这两个码是"按引脚号硬比"的副产物：两极元件脚号镜像会同时报分裂+合并，
# 但拓扑其实没变。等价性由 topology.compare_topology 负责，这里直接丢弃。
PIN_ARTIFACT_CODES = {"S1_S2_NET_SPLIT", "S1_S2_NET_MERGE"}


def _downgrade_pin_findings(findings: list[Finding], cap: int = 10) -> list[Finding]:
    """引脚级差异降级为 warning 并限量。

    原因：嘉立创EDA 的原理图网表与 PCB 焊盘在"多单元符号、电源符号、位号命名"
    上允许不同叫法（例如原理图 VIN 与 PCB 上的 IN），这类差异需要人工确认，
    但不能直接判定为投板错误；真正的错误由拓扑等价（器件端点集合）负责。
    """
    out: list[Finding] = []
    extra: list[Finding] = []
    for f in findings:
        if f.code in PIN_ARTIFACT_CODES:
            continue
        if f.code in PIN_CODES:
            measured = replace(f, severity="warn")
            (out if len(out) < cap else extra).append(measured)
        else:
            out.append(f)
    if extra:
        out.append(
            Finding(
                code="S1_S2_PIN_NOTE",
                severity="info",
                message=f"另有 {len(extra)} 条引脚级命名/单元差异未逐条列出（需人工确认是否同一焊盘的不同叫法）",
                expected="原理图网表与 PCB 焊盘命名一致",
                actual=f"{len(extra)} 条未列出",
            )
        )
    return out


def _restrict_graph(graph: NetGraph, pins: set) -> NetGraph:
    """只保留给定引脚后的划分：用于两源覆盖范围不同时做"交集对账"。"""
    nets: dict[str, frozenset] = {}
    for name, group in graph.nets.items():
        kept = frozenset(p for p in group if p in pins)
        if len(kept) >= 2:
            nets[name] = kept
    return NetGraph(nets=nets, source=graph.source)


def _check_drill_vs_pads(
    drills, ipc: PadTable | None, ipc_vias: PadTable | None, mechanical_refs: set[str] | None = None
) -> list[Finding]:
    """钻孔文件 vs 焊盘/过孔：删孔与孔偏的独立几何证据。

    这条检查不依赖铜连通性建模，所以不会被 artwork 门控降级：
    焊盘在 IPC 里是金属化孔的、钻孔文件里那个位置没有孔（或孔偏了），
    就是板厂做不出来的事实，而不是"模型判不了"。
    """
    findings: list[Finding] = []
    plated: list = []
    seen_holes: set[tuple[float, float, float]] = set()
    for drill in drills or ():
        for hole in getattr(drill, "holes", ()) or ():
            if not getattr(hole, "plated", False):
                continue
            # 同一块板可能同时导出 PTH 与 PTH_Via 两个钻孔文件，孔会重复出现；
            # 不去重会把"同一个槽孔的两个端"误当成"两个不同孔"。
            key = (round(hole.x, 3), round(hole.y, 3), round(float(hole.diameter), 3))
            if key in seen_holes:
                continue
            seen_holes.add(key)
            plated.append(hole)
    mechanical = mechanical_refs or set()
    anchors: list = []
    if ipc is not None:
        anchors.extend(
            pad
            for pad in ipc.pads
            if str(getattr(pad, "side", "")) == THROUGH and (pad.refdes or "") not in mechanical
        )
    if ipc_vias is not None:
        anchors.extend(pad for pad in ipc_vias.pads if (pad.refdes or "") not in mechanical)
    # 结构孔/安装孔常常是非金属化孔（或同一位号多焊盘共用孔环），不能按"金属化孔焊盘"要求钻孔
    anchors = [pad for pad in anchors if pad.refdes or pad.pin]
    # 尺寸退化（w/h 为 0）的焊盘是导出异常，不是可钻的焊盘：模块的邮票孔/半孔常这样导出
    anchors = [
        pad
        for pad in anchors
        if float(getattr(pad, "w", 0) or 0) > 0.01 and float(getattr(pad, "h", 0) or 0) > 0.01
    ]
    if anchors and not plated:
        # 有金属化孔焊盘/过孔，但钻孔文件里一个金属化孔都没有：钻孔文件漏导出或整批被删。
        findings.append(
            Finding(
                code="DRILL_HOLE_MISSING",
                severity="error",
                message=(
                    f"{len(anchors)} 个金属化孔焊盘/过孔在钻孔文件里找不到任何金属化孔"
                    "（钻孔文件漏导出、或全部被删）——板厂无法钻孔，全板不通"
                ),
                expected=f"至少 {len(anchors)} 个金属化孔",
                actual="0 个",
                evidence={"anchors": len(anchors), "plated_holes": 0},
            )
        )
        return findings
    if not plated or not anchors:
        return findings
    for pad in anchors:
        near = [
            (math.hypot(hole.x - pad.x, hole.y - pad.y), hole)
            for hole in plated
            if abs(hole.x - pad.x) <= 2.0 and abs(hole.y - pad.y) <= 2.0
        ]
        if not near:
            near = [(math.hypot(hole.x - pad.x, hole.y - pad.y), hole) for hole in plated]
        near.sort(key=lambda item: item[0])
        # 长圆/腰形孔由多个钻孔叠成：两端孔到焊盘中心的距离几乎相等、方向相反。
        # 单个孔心必然偏离焊盘中心，不能据此判孔偏。
        if len(near) >= 2:
            is_slot = False
            candidates = near[:4]
            for i in range(len(candidates)):
                for j in range(i + 1, len(candidates)):
                    d1, h1 = candidates[i]
                    d2, h2 = candidates[j]
                    if abs(d1 - d2) > 0.1:
                        continue
                    dot = (h1.x - pad.x) * (h2.x - pad.x) + (h1.y - pad.y) * (h2.y - pad.y)
                    if dot < 0:
                        is_slot = True
                        break
                if is_slot:
                    break
            if is_slot:
                continue
        best = near[0] if near else None
        if best is None:
            continue
        offset, hole = best
        if offset > 1.0:
            findings.append(
                Finding(
                    code="DRILL_HOLE_MISSING",
                    severity="error",
                    message=(
                        f"{pad.refdes}.{pad.pin} 是金属化孔焊盘，但钻孔文件里 1mm 内没有对应的孔"
                        f"（最近的孔在 {offset:.2f}mm 外）——板厂做不出这个孔，会漏钻或孔位错"
                    ),
                    net=pad.net,
                    refdes=pad.refdes,
                    pin=pad.pin,
                    x=pad.x,
                    y=pad.y,
                    expected="孔位于焊盘中心",
                    actual=f"最近孔偏移 {offset:.3f}mm",
                    evidence={"nearest_hole_mm": round(offset, 4)},
                )
            )
            continue
        if offset > 0.35:
            severity = "error"
        elif offset > 0.15:
            severity = "warn"
        else:
            continue
        findings.append(
            Finding(
                code="DRILL_HOLE_OFFSET",
                severity=severity,
                message=f"{pad.refdes}.{pad.pin} 的钻孔中心相对焊盘中心偏移 {offset:.3f}mm（孔偏会削环宽/破盘）",
                net=pad.net,
                refdes=pad.refdes,
                pin=pad.pin,
                x=pad.x,
                y=pad.y,
                expected="<=0.15 mm",
                actual=f"{offset:.3f} mm",
                evidence={"nearest_hole_mm": round(offset, 4)},
            )
        )
    return findings


def _check_topology(s1: NetGraph, s2: NetGraph) -> list[Finding]:
    """S1 ↔ S2 的拓扑等价检查（两极元件不看引脚编号）。

    同名网络在两源里端点不同 => error（真的接错）；
    只有一边才有的网络 => warn（常见于位号命名差异，例如原理图 IN 与 PCB 的 VIN）。
    """
    findings: list[Finding] = []
    diffs = topology.compare_topology(s1, s2, "S1", "S2")
    s1_nets = set(s1.nets)
    s2_nets = set(s2.nets)
    # 全板层面的位号差异（原理图有、PCB 没有，或反之）：这类差异会让端点集合
    # 天然不同（例如原理图 IN 与 PCB 的 VIN），只能提示，不能判错。
    refs1 = {r for r, _ in s1.pins()}
    refs2 = {r for r, _ in s2.pins()}
    unmapped_refs = (refs1 - refs2) | (refs2 - refs1)
    for diff in diffs:
        other = s2_nets if diff.side == "S1" else s1_nets
        same_name = diff.net in other
        renamed = bool({e.refdes for e in diff.endpoints} & unmapped_refs) or bool(diff.unmapped_refdes)
        # S2 侧引脚号有时导出成"*"或空（2 脚阻容/连接器常见）：无法逐脚对账，
        # 这类端点差异不能算"接错"，降为提示并注明是引脚号导出缺失。
        # 引脚号导出为 * / 空的位号：这些位号在另一侧可能用真实引脚号，二者无法逐脚比。
        # 用"两侧引脚集合的对称差"判断：只有差异端点全部落在这种位号上时才降级。
        other_graph = s2 if diff.side == "S1" else s1
        this_graph = s1 if diff.side == "S1" else s2
        wildcard_refs = {
            ref
            for graph in (s1, s2)
            for ref, pin in graph.pins()
            if str(pin) in ("", "*")
        }
        mine = set(this_graph.nets.get(diff.net) or ())
        theirs = set(other_graph.nets.get(diff.net) or ())
        sym_diff = (mine - theirs) | (theirs - mine)
        def _ref_of(pin):
            return str(getattr(pin, "refdes", pin[0] if isinstance(pin, (tuple, list)) else pin))

        wildcard = bool(sym_diff) and all(_ref_of(e) in wildcard_refs for e in sym_diff)
        severity = "error" if (same_name and not renamed and not wildcard) else "warn"
        shown = "、".join(str(e) for e in sorted(diff.endpoints, key=str)[:8])
        findings.append(
            Finding(
                code="S1_S2_TOPOLOGY_MISMATCH" if same_name else "S1_S2_NET_ONLY_IN_ONE_SOURCE",
                severity=severity,
                message=(
                    f"网络 {diff.net} 在 {diff.side} 侧的端点集合与另一侧不一致"
                    + (
                        "（涉及位号的引脚号导出为 * / 空，无法逐脚对账，需人工确认）"
                        if wildcard
                        else ""
                    )
                    + (
                        f"（涉及位号命名差异：{'、'.join(sorted({e.refdes for e in diff.endpoints} & unmapped_refs) or diff.unmapped_refdes)}，需人工确认）"
                        if renamed
                        else "（同名网络但连接不同，需人工确认）"
                    )
                ),
                net=diff.net,
                expected=f"{len(diff.endpoints)} 个端点",
                actual=shown,
                evidence={
                    "side": diff.side,
                    "endpoints": [str(e) for e in sorted(diff.endpoints, key=str)],
                    "unmapped_refdes": list(diff.unmapped_refdes),
                },
            )
        )
    return findings


# 只有"由连通性推导"的结论会因建模失效而不可信；焊盘位置、偏移、覆盖率
# 是独立几何证据（Gerber 闪光坐标 vs IPC 坐标），不应被同一个门控一并降级。
CONNECTIVITY_ARTWORK_CODES = frozenset({"ARTWORK_SHORT", "ARTWORK_OPEN", "ARTWORK_POUR_CONNECTED"})

# 模型门控触发时一并降级的焊盘几何类结论：它们同样来自"铺铜/平面层建模不可信"的那套
# 栅格与闪光匹配，继续按 error 报会把"判不了"读成"大面积缺铜/偏位"
# （反馈实证：HelloWord 228 网络、RGY 111 条 error、蓝牙 70% 孔冲突）。
GEOMETRY_ARTWORK_CODES = frozenset(
    {
        "ARTWORK_PAD_INCOMPLETE",
        "ARTWORK_PAD_SMALL",
        "ARTWORK_PAD_NO_COPPER",
        "ARTWORK_PAD_OFFSET",
    }
)
# 注意：ARTWORK_PAD_POSITION 不在这里。它比的是 Gerber 闪光坐标与 IPC 坐标，
# 不依赖铺铜模型；整层偏移（0.2/0.5mm 变异体）正是靠它抓出来的，门控不能把它一起洗掉。
GATED_DOWNGRADE_CODES = CONNECTIVITY_ARTWORK_CODES | GEOMETRY_ARTWORK_CODES


def _downgrade_connectivity(findings: list) -> list:
    """门控触发时把 artwork 推导类结论降为 info（含焊盘几何）。

    连通性与焊盘几何都建立在同一套"铺铜栅格 + 闪光匹配"上：
    模型失效时两者一起不可信，只降连通性会把缺铜/偏位误报留在 error 里。
    """
    return [
        replace(f, severity="info")
        if f.code in GATED_DOWNGRADE_CODES and f.severity in ("blocker", "error")
        else f
        for f in findings
    ]


def _flash_verified_shift(conn, images, mechanical: set[str]) -> tuple[tuple[float, float], int] | None:
    """检测"整层偏移"：大量焊盘的铜中心偏移与 Gerber 闪光偏移一致。

    只按铜中心分桶会把"走线拉偏重心"（0.2-0.3mm，真实板很常见）误判成层偏，
    从而跳过模型门控。真实层偏一定同时移动闪光坐标；重心假象不移动闪光。
    返回 (偏移向量, 命中焊盘数)，命中不足 5 个时返回 None。
    """
    if not images:
        return None
    indexes: dict[str, object] = {}
    for name in ("top", "bottom"):
        image = images.get(name)
        if image is not None and getattr(image, "flashes", None):
            indexes[name] = raster._FlashIndex(image)
    if not indexes:
        return None
    by_pin = {pad.key: pad for pad in (conn.pads.pads if conn is not None and getattr(conn, "pads", None) else ())}
    buckets: dict[tuple[str, float, float], int] = {}
    for pin, (dx, dy) in (getattr(conn, "pad_offset", {}) or {}).items():
        if pin[0] in mechanical:
            continue
        if (dx * dx + dy * dy) ** 0.5 <= 0.2:
            continue
        sample = by_pin.get(pin)
        if sample is None:
            continue
        layer = (getattr(conn, "pad_offset_layer", {}) or {}).get(pin) or sample.side
        index = indexes.get(layer)
        if index is None:
            continue
        flash = index.nearest(sample.x, sample.y, 3.0)
        if flash is None:
            continue
        fdx = flash.x - sample.x
        fdy = flash.y - sample.y
        # 闪光必须与铜中心同向同幅，才说明是整层偏移而不是重心测量假象
        if abs(fdx - dx) > 0.05 or abs(fdy - dy) > 0.05:
            continue
        key = (layer, round(fdx, 2), round(fdy, 2))
        buckets[key] = buckets.get(key, 0) + 1
    if not buckets:
        return None
    best_key, count = max(buckets.items(), key=lambda item: item[1])
    # 闪光核验已经是强判据（重心假象的闪光不会跟着偏）：幅度 >=0.4mm 命中 2 个即可定性，
    # 小幅度偏移需要 3 个（大孔位焊盘可能没有自己的闪光，实测 H1 这类会少一个）。
    magnitude = (best_key[1] ** 2 + best_key[2] ** 2) ** 0.5
    # 0.2mm 量级属于导出/对位正常公差（实测成熟板也有 0.2mm），不足以否定整块模型；
    # 只有 >=0.4mm 的闪光级整层偏移才按真实层偏处理、跳过模型门控。
    if magnitude < 0.4:
        return None
    if count < 2:
        return None
    return (best_key[1], best_key[2]), count


CONNECTIVITY_CHECK_CODES = ("ARTWORK_OPEN", "ARTWORK_SHORT")


def _fine_verify(
    graph_s1: NetGraph,
    images,
    drills,
    pads,
    findings: list[Finding],
    config,
    stats: dict,
    *,
    budget_pixels: int = 4_000_000,
    **kwargs,
) -> list[Finding]:
    """对连通性结论做一次半分辨率复核，压掉栅格量化造成的假开路/假短路。

    只在存在 connectivity error 时执行；像素超预算时跳过并记录原因（不静默）。
    细栅格仍复现 -> 保留原级别；不复现 -> 降为 warn 并标注"疑似量化粘连"。
    """
    critical = [
        f for f in findings if f.code in CONNECTIVITY_CHECK_CODES and f.severity in ("blocker", "error")
    ]
    if not critical or config is None:
        return findings
    fine_res = max(0.02, round(config.resolution_mm / 2, 4))
    copper = [img for name, img in images.items() if name in ("top", "bottom") or name.startswith("inner")]
    xs = [p.x for img in copper for p in img.flashes]
    ys = [p.y for img in copper for p in img.flashes]
    if not xs:
        return findings
    span_x = max(xs) - min(xs) + 2 * config.margin_mm
    span_y = max(ys) - min(ys) + 2 * config.margin_mm
    pixels = (span_x / fine_res) * (span_y / fine_res)
    if pixels > budget_pixels:
        stats["fine_verify"] = "skipped_pixel_budget"
        stats["fine_verify_pixels"] = int(pixels)
        return findings
    fine_config = replace(config, resolution_mm=fine_res, max_pixels=budget_pixels)
    try:
        fine_conn = raster.build_connectivity(images, drills, pads, fine_config)
        fine_findings = _artwork_findings(graph_s1, fine_conn, images=images, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 复核失败不影响主结论
        stats["fine_verify"] = f"failed:{type(exc).__name__}:{exc}"
        return findings
    reproduced = {(f.code, f.net) for f in fine_findings}
    downgraded = 0
    out: list[Finding] = []
    for finding in findings:
        if (
            finding.code in CONNECTIVITY_CHECK_CODES
            and finding.severity in ("blocker", "error")
            and (finding.code, finding.net) not in reproduced
        ):
            downgraded += 1
            out.append(
                replace(
                    finding,
                    severity="warn",
                    message=finding.message + f"（{fine_res}mm 复核未复现，疑似栅格量化粘连，需人工确认）",
                    evidence={**(finding.evidence or {}), "fine_verify": "not_reproduced", "fine_resolution_mm": fine_res},
                )
            )
        else:
            out.append(finding)
    stats["fine_verify"] = "ran"
    stats["fine_resolution_mm"] = fine_res
    stats["fine_verify_downgraded"] = downgraded
    return out


def _gate_artwork(
    findings: list[Finding],
    s1: NetGraph | None,
    stats: dict,
    limit: float = 0.05,
    conn=None,
    mechanical: set[str] | None = None,
    images: dict | None = None,
) -> list[Finding]:
    """artwork 建模置信度门控。

    连通性重建依赖"铜的多边形语义"：铺铜隔离带、热焊盘、异形焊盘在不同导出设置下
    写法差异很大，模型在某些板上会系统性失效。判断办法是自洽性检验——如果
    artwork 与设计侧（S1 网络划分）冲突的网络比例超过阈值，就说明是模型不适用，
    这时把全部 artwork 结论降级为 warning 并显式说明，而不是刷一屏 error/blocker。
    """
    if s1 is None:
        return findings
    shift = _flash_verified_shift(conn, images, mechanical or set())
    if shift is not None:
        # 闪光与铜中心同向同幅地整体偏移：这是真实层偏/对位缺陷，不是建模失效，
        # 不做门控，让几何证据按原级别输出。
        stats["artwork_uniform_offset_mm"] = [shift[0][0], shift[0][1]]
        stats["artwork_uniform_offset_pads"] = shift[1]
        return findings
    nets = len([n for n in s1.nets if len(s1.nets[n]) >= 2])
    art_codes = {f.code for f in findings if f.code.startswith("ARTWORK_") and f.severity in ("blocker", "error")}
    conflicts = len([f for f in findings if f.code in ("ARTWORK_OPEN", "ARTWORK_SHORT") and f.severity in ("blocker", "error")])
    ratio = conflicts / nets if nets else 0.0
    stats["artwork_conflict_ratio"] = round(ratio, 4)
    art_stats = stats.get("artwork") or {}
    plated_holes = int(art_stats.get("plated_holes") or 0)
    conflict_holes = int(art_stats.get("holes_conflict") or 0)
    hole_ratio = (conflict_holes / plated_holes) if plated_holes else 0.0
    stats["artwork_hole_conflict_ratio"] = round(hole_ratio, 4)
    # 单条短路把大量网络连成一块铜：真实缺陷几乎总是两三个网络，几十个网络连成一片
    # 更可能是平面层/铺铜隔离带没被建模出来（实测 4 层 H616 板：一条 ARTWORK_SHORT
    # 牵出 119 个网络）。这种情况必须降级，否则会误报一个足以拦停投板的 blocker。
    mega_nets = 8
    mega_shorts = [
        f
        for f in findings
        if f.code == "ARTWORK_SHORT"
        and len([part for part in (f.net or "").split("+") if part.strip()]) >= mega_nets
    ]
    if mega_shorts:
        stats["artwork_gated"] = True
        stats["artwork_gate_reason"] = "mega_short"
        worst = max(mega_shorts, key=lambda f: len((f.net or "").split("+")))
        mega_count = len([part for part in (worst.net or "").split("+") if part.strip()])
        out = _downgrade_connectivity(findings)
        out.append(
            Finding(
                code="ARTWORK_MODEL_LOW_CONFIDENCE",
                severity="warn",
                message=(
                    f"有一条 artwork 短路把 {mega_count} 个网络连成同一块铜（超过 {mega_nets} 个），"
                    "判为平面层/铺铜隔离带建模失效而非真实缺陷；本次物理连通性结论不可信（判不了），但焊盘位置/偏移/覆盖率等独立几何证据保留原严重程度，需人工复核铺铜"
                ),
                expected="短路应只涉及少量网络",
                actual=f"单条短路涉及 {mega_count} 个网络",
                evidence={"gate_reason": "mega_short", "nets": mega_count, "codes": sorted(art_codes)},
            )
        )
        return out
    # 3 到 7 个网络的单条短路：真实桥接缺陷几乎都只涉及 2 个相邻网络，
    # 一条短路牵出 3 个以上网络更可能是铺铜/平面层建模歧义
    # （实测 4 层 H616 板：GND + VCC_DRAM + 一条信号被并成一块铜）。
    multi_net_shorts = [
        f
        for f in findings
        if f.code == "ARTWORK_SHORT"
        and 3 <= len([part for part in (f.net or "").split("+") if part.strip()]) < mega_nets
    ]
    if multi_net_shorts:
        stats["artwork_gated"] = True
        stats["artwork_gate_reason"] = "multi_net_short"
        worst = max(multi_net_shorts, key=lambda f: len((f.net or "").split("+")))
        net_count = len([part for part in (worst.net or "").split("+") if part.strip()])
        out = _downgrade_connectivity(findings)
        out.append(
            Finding(
                code="ARTWORK_MODEL_LOW_CONFIDENCE",
                severity="warn",
                message=(
                    f"有一条 artwork 短路把 {net_count} 个网络连成同一块铜"
                    "（真实桥接缺陷通常只涉及 2 个相邻网络），判为铺铜/平面层建模歧义；"
                    "本次 artwork 结论全部降级为提示，需人工复核"
                ),
                expected="短路应只涉及相邻的少量网络",
                actual=f"单条短路涉及 {net_count} 个网络",
                evidence={"gate_reason": "multi_net_short", "nets": net_count, "codes": sorted(art_codes)},
            )
        )
        return out

    # 孔跨网络采样比例过高时，跨层连接模型本身不可信：
    # 实测样本板 0/110、H616 板 661/877、ZU15EG 板 4252/6442；超过 30% 时，
    # 即使只有一两条 artwork 缺陷，也不该直接当投板结论。
    threatening = [
        f
        for f in findings
        if f.code in ("ARTWORK_OPEN", "ARTWORK_SHORT") and f.severity in ("blocker", "error")
    ]
    if hole_ratio > 0.3 and threatening:
        stats["artwork_gated"] = True
        stats["artwork_gate_reason"] = "hole_conflict"
        out = _downgrade_connectivity(findings)
        out.append(
            Finding(
                code="ARTWORK_MODEL_LOW_CONFIDENCE",
                severity="warn",
                message=(
                    f"{conflict_holes}/{plated_holes} 个金属化孔在各层采样到的网络不一致"
                    f"（{hole_ratio * 100:.0f}%），跨层连接模型不可信；本次 artwork 结论全部降级为提示，需人工复核"
                ),
                expected="孔在各层应采样到同一网络",
                actual=f"{conflict_holes}/{plated_holes}",
                evidence={
                    "gate_reason": "hole_conflict",
                    "conflict": conflict_holes,
                    "plated": plated_holes,
                    "codes": sorted(art_codes),
                },
            )
        )
        return out

    # 只报一两个网络不一致时更可能是真缺陷（注入的桥连/开路），不是模型失效；
    # 模型系统性失效会成片冲突，因此门控要求"至少 3 个网络"且比例超阈值。
    if conflicts < 3 or ratio <= limit:
        return findings
    stats["artwork_gated"] = True
    stats["artwork_downgraded_codes"] = sorted(
        {f.code for f in findings if f.code in CONNECTIVITY_ARTWORK_CODES and f.severity in ("blocker", "error")}
    )
    out = _downgrade_connectivity(findings)
    out.append(
        Finding(
            code="ARTWORK_MODEL_LOW_CONFIDENCE",
            severity="warn",
            message=(
                f"artwork 连通性与设计侧在 {conflicts}/{nets} 个网络上不一致（{ratio * 100:.0f}%），"
                "说明本板的铺铜/异形铜建模不适用；本次 artwork 结论全部降级为提示，不做投板判定"
            ),
            expected="artwork 与设计侧网络划分一致",
            actual=f"{conflicts} 个网络冲突",
            evidence={"conflict_ratio": round(ratio, 4), "nets": nets, "codes": sorted(art_codes)},
        )
    )
    return out


def _pin_aliases(ipc: PadTable, pads: PadTable, tolerance: float = 0.15) -> dict[tuple[str, str], str]:
    """同一器件、同一坐标但名字不同的引脚，匹成别名：IPC 引脚名 -> S2 引脚名。

    真实导出里连接器常见：IPC-356 用数字/字母编号（T1、SHIELD0），pads.json 用
    另一套名字（SHIELD0、T1）。同名对账会变成"多一个脚/少一个脚"，其实同一块焊盘。
    """
    by_ref: dict[str, list] = {}
    for pad in pads.pads:
        by_ref.setdefault(pad.refdes, []).append(pad)
    aliases: dict[tuple[str, str], str] = {}
    for pad in ipc.pads:
        peers = by_ref.get(pad.refdes) or []
        if not peers:
            continue
        if any(peer.pin == pad.pin for peer in peers):
            continue  # 名字本来就对得上
        best = None
        for peer in peers:
            dist = ((peer.x - pad.x) ** 2 + (peer.y - pad.y) ** 2) ** 0.5
            if best is None or dist < best[0]:
                best = (dist, peer)
        if best is not None and best[0] <= tolerance:
            aliases[pad.key] = best[1].pin
    return aliases


def _apply_pin_aliases(ipc: PadTable, aliases: dict) -> PadTable:
    if not aliases:
        return ipc
    return PadTable(
        pads=[replace(pad, pin=aliases[pad.key]) if pad.key in aliases else pad for pad in ipc.pads],
        source=ipc.source,
    )


def _check_ipc_coverage(ipc: PadTable, pads: PadTable, s1: NetGraph | None, stats: dict) -> list[Finding]:
    """IPC-356 是"测试点文件"，未必覆盖全部引脚；先量覆盖率，再决定能不能拿它做网表对账。

    CH224K 上覆盖率 100%（51/51），可以直接对账；智能家居板上导出器只给了
    部分网络（GND 平面上的引脚没有测试点），此时对账降级为"仅坐标核对"，
    避免把导出器的删减当成开路错误。
    """
    findings: list[Finding] = []
    s2_graph = merge_case_variant_nets(graph_from_pads(pads.pads, source="pcb_pads"))
    s2_pins = set(s2_graph.pins())
    ipc_graph_all = merge_case_variant_nets(graph_from_pads(ipc.pads, source="ipc"))
    # 只统计"带真实网络"的引脚：IPC 里被标成 N/C 的焊盘没有测试点，不能算作覆盖
    ipc_pins = set(ipc_graph_all.pins())
    if not s2_pins:
        return findings
    common = s2_pins & ipc_pins
    coverage = len(common) / len(s2_pins)
    stats["ipc_coverage"] = round(coverage, 4)
    stats["ipc_common_pins"] = len(common)
    if coverage >= 0.999:
        findings.extend(compare.compare_graphs(s2_graph, ipc_graph_all, "S2", "IPC356"))
        return findings
    # 覆盖不全：只对两源都有的引脚做等价性判断，避免把导出器裁掉的引脚当成开路
    ipc_graph = _restrict_graph(ipc_graph_all, common)
    findings.extend(
        compare.compare_graphs(_restrict_graph(s2_graph, common), ipc_graph, "S2_交集", "IPC356_交集")
    )
    if coverage >= 0.9:
        findings.append(
            Finding(
                code="IPC_COVERAGE_PARTIAL",
                severity="info",
                message=(
                    f"IPC-356 只覆盖 {coverage * 100:.1f}% 的 PCB 引脚（{len(common)}/{len(s2_pins)}），"
                    "通常是因为平面网络上的引脚没有测试点；本次只对交集做网表对账，其余差异不判定"
                ),
                expected="100% 引脚覆盖率",
                actual=f"{coverage * 100:.1f}%",
                evidence={"common": len(common), "pcb_pins": len(s2_pins), "ipc_pins": len(ipc_pins)},
            )
        )
    else:
        findings.append(
            Finding(
                code="IPC_COVERAGE_PARTIAL",
                severity="warn",
                message=(
                    f"IPC-356 只覆盖 {coverage * 100:.1f}% 的 PCB 引脚（{len(common)}/{len(s2_pins)}），"
                    "拿它做整板对账会大量误报；本版只对交集做对账，坐标核对仍逐焊盘进行"
                ),
                expected="100% 引脚覆盖率",
                actual=f"{coverage * 100:.1f}%",
                evidence={"common": len(common), "pcb_pins": len(s2_pins), "ipc_pins": len(ipc_pins)},
            )
        )
    return findings


def _check_flash_positions(
    images: dict,
    ipc: PadTable,
    mechanical_refs: set[str] | None = None,
    region_drawn: set[tuple[str, str]] | None = None,
) -> list[Finding]:
    """S3 交叉：IPC 给出的焊盘坐标 vs Gerber 里实际闪光的坐标。

    铺铜会盖住焊盘，所以"铜面积"看不出层偏；但闪光位置是导出器写的死数，
    和 IPC 一比就能抓住整层偏移、焊盘坐标导错。

    三类问题在成熟板上会制造假报，这里逐条处理：
    1) 结构孔/安装孔：孔环不是可焊焊盘，整块位号跳过；
    2) 同一坐标多个空号焊盘：同一个闪光会被反复匹配，按坐标去重；
    3) 没有焊盘号的模块封装（如 68 脚模块）：逐焊盘就近匹配是噪声，
       改为"整颗封装点集匹配"——所有焊盘都能就近找到闪光就不报，
       找不到才报一条封装级 finding。
    """
    findings: list[Finding] = []
    mechanical = mechanical_refs or set()
    region_keys = region_drawn or set()
    indexes: dict[str, raster._FlashIndex] = {}
    for layer in (raster.TOP, raster.BOTTOM):
        image = images.get(layer)
        if image is not None and image.flashes:
            indexes[layer] = raster._FlashIndex(image)

    groups: dict[str, list] = {}
    for pad in ipc.pads:
        groups.setdefault(pad.refdes or "", []).append(pad)

    for refdes, pads in sorted(groups.items()):
        if refdes in mechanical:
            continue
        numbers = [str(getattr(pad, "pin", "") or "").strip() for pad in pads]
        module_like = len(pads) >= 4 and not any(numbers)
        if module_like:
            finding = _flash_footprint_finding(refdes, pads, indexes)
            if finding is not None:
                findings.append(finding)
            continue
        # 同坐标多焊盘（结构孔常见）：只保留一个，避免同一个闪光被重复匹配
        seen: set[tuple[float, float]] = set()
        for pad in pads:
            key = (round(pad.x, 2), round(pad.y, 2))
            if key in seen:
                continue
            seen.add(key)
            if (pad.refdes, str(pad.pin)) in region_keys:
                continue  # 区域绘制焊盘没有自己的闪光，最近闪光可能是别人的盘
            finding = _flash_pad_finding(pad, indexes)
            if finding is not None:
                findings.append(finding)
    return findings


def _pad_layers_of(pad) -> list[str]:
    side = (pad.side or "").lower()
    if side in (raster.TOP, raster.BOTTOM):
        return [side]
    if side == raster.THROUGH:
        return [raster.TOP, raster.BOTTOM]
    return []


def _nearest_flash_offset(pad, indexes: dict, limit: float = 2.0) -> float | None:
    """焊盘到最近闪光的距离；对应层没有闪光时返回 None。"""
    best: float | None = None
    for layer in _pad_layers_of(pad):
        index = indexes.get(layer)
        if index is None:
            continue
        flash = index.closest(pad.x, pad.y, limit)
        if flash is None:
            continue
        offset = ((flash.x - pad.x) ** 2 + (flash.y - pad.y) ** 2) ** 0.5
        best = offset if best is None else min(best, offset)
    return best


def _flash_pad_finding(pad, indexes: dict) -> Finding | None:
    best = _nearest_flash_offset(pad, indexes)
    # 栅格 0.05mm，单像素量化就是 0.05；阈值必须高于量化误差，
    # 0.1mm 内视为同位置，0.1-0.3mm 提示，>0.3mm 才判对位错误。
    if best is None or best <= 0.1:
        return None
    return Finding(
        code="ARTWORK_PAD_POSITION",
        severity="error" if best > 0.3 else "warn",
        message=f"焊盘 {pad.refdes}.{pad.pin} 的 Gerber 闪光位置与 IPC 坐标相差 {best:.3f}mm（层偏/坐标导错）",
        net=pad.net,
        refdes=pad.refdes,
        pin=pad.pin,
        x=pad.x,
        y=pad.y,
        layer=(pad.side or ""),
        expected=f"({pad.x:.3f}, {pad.y:.3f})",
        actual=f"最近闪光偏移 {best:.3f}mm",
        evidence={"nearest_flash_mm": round(best, 4)},
    )


def _flash_footprint_finding(refdes: str, pads: list, indexes: dict) -> Finding | None:
    """模块类封装（无焊盘号）整体匹配：整颗封装的闪光位置是否整体偏移。

    逐焊盘就近匹配在无焊盘号时没有身份信息，两三个焊盘互相抢同一个闪光就会刷出
    0.1–1.4mm 的假偏移。这里只回答一个问题：这颗封装的焊盘群整体，是否都能在
    Gerber 上找到对应的闪光。偏离超过 1mm 的焊盘占比 >20% 才报一条封装级 finding。
    """
    offsets: list[float] = []
    missing = 0
    for pad in pads:
        offset = _nearest_flash_offset(pad, indexes)
        if offset is None:
            missing += 1
        else:
            offsets.append(offset)
    total = len(pads)
    if not total:
        return None
    bad = [value for value in offsets if value > 1.0]
    if missing / total > 0.2 or len(bad) / total > 0.2:
        anchor = pads[0]
        return Finding(
            code="ARTWORK_FOOTPRINT_POSITION",
            severity="warn",
            message=(
                f"封装 {refdes} 的 {total} 个焊盘在 Gerber 上整体匹配不佳"
                f"（{missing} 个附近无闪光，{len(bad)} 个偏移 >1mm）；"
                "该封装无焊盘号，逐焊盘身份无法确认，需人工目视核对"
            ),
            net=anchor.net,
            refdes=refdes,
            pin="",
            x=anchor.x,
            y=anchor.y,
            layer=(anchor.side or ""),
            expected=f"{total} 个焊盘都能就近找到闪光",
            actual=f"{missing} 个无闪光、{len(bad)} 个偏移 >1mm",
            evidence={
                "pads": total,
                "missing": missing,
                "max_offset_mm": round(max(offsets), 4) if offsets else None,
            },
        )
    return None


def _pad_centroids(pads) -> dict[str, tuple[float, float]]:
    """按位号汇总焊盘几何中心（封装真值，不受器件位姿属性原点影响）。"""
    groups: dict[str, list] = {}
    for pad in (pads.pads if pads is not None else []):
        if pad.refdes:
            groups.setdefault(pad.refdes, []).append(pad)
    return {
        ref: (sum(p.x for p in items) / len(items), sum(p.y for p in items) / len(items))
        for ref, items in groups.items()
    }


def _cpl_position_finding(ref: str, comp, place, centroid: tuple[float, float] | None) -> Finding | None:
    """贴片坐标位置校验：优先拿焊盘几何中心当基准。

    真实板上踩过：器件位姿属性记录的原点与封装几何差 10.668mm，而 CPL 坐标与焊盘几何
    完全一致。若继续拿位姿当基准会误报"CPL 坐标错"。规则：
    - 位姿与焊盘几何中心差 >1mm，且 CPL 与焊盘几何一致（<0.05mm）→ 判位姿源口径问题，报 info；
    - 位姿与焊盘几何差 >1mm，但 CPL 也不在焊盘几何上 → 以焊盘几何为基准报 warn；
    - 否则沿用位姿基准，差 >0.1mm 报 warn。
    """
    pose_x, pose_y = comp.x, comp.y
    if centroid is not None:
        pose_gap = math.hypot(pose_x - centroid[0], pose_y - centroid[1])
        place_to_pose = math.hypot(place.x - pose_x, place.y - pose_y)
        place_gap = math.hypot(place.x - centroid[0], place.y - centroid[1])
        # 只有"CPL 明显更贴近焊盘几何、位姿才是离群点"时才换基准；
        # 若 CPL 与位姿一致（封装原点口径差），原来的校验本来就不该报，保持静默。
        if pose_gap > 1.0 and place_gap + 0.05 < place_to_pose:
            if place_gap <= 0.05:
                return Finding(
                    code="CPL_POSE_ORIGIN_MISMATCH",
                    severity="info",
                    message=(
                        f"{ref} 器件位姿属性与焊盘几何中心相差 {pose_gap:.3f}mm，"
                        f"CPL 坐标与焊盘几何一致；位置校验以焊盘几何为准，无需改贴片文件"
                    ),
                    refdes=ref,
                    x=place.x,
                    y=place.y,
                    expected=f"({centroid[0]:.3f}, {centroid[1]:.3f})",
                    actual=f"({place.x:.3f}, {place.y:.3f})",
                )
            return Finding(
                code="CPL_POSITION_MISMATCH",
                severity="warn",
                message=(
                    f"{ref} 贴片坐标与焊盘几何中心相差 {place_gap:.3f}mm"
                    f"（器件位姿属性与焊盘几何也差 {pose_gap:.3f}mm，以焊盘几何为准）"
                ),
                refdes=ref,
                x=place.x,
                y=place.y,
                expected=f"({centroid[0]:.3f}, {centroid[1]:.3f})",
                actual=f"({place.x:.3f}, {place.y:.3f})",
            )
    dist = math.hypot(pose_x - place.x, pose_y - place.y)
    if dist > 0.1:
        return Finding(
            code="CPL_POSITION_MISMATCH",
            severity="warn",
            message=f"{ref} 贴片坐标与 PCB 位姿相差 {dist:.3f}mm"
            + ("（超出 1mm，需确认封装原点）" if dist > 1.0 else "（可能是封装原点差异）"),
            refdes=ref,
            x=place.x,
            y=place.y,
            expected=f"({comp.x:.3f}, {comp.y:.3f})",
            actual=f"({place.x:.3f}, {place.y:.3f})",
        )
    return None


# 两脚对称封装（电阻/电容/电感/无极性二极管）旋转 180° 在电气上等价。
# CPL 与器件位姿的 0/180 约定在这类件上经常不一致，逐个报 error 会刷出成片假"贴反"。
_SYMMETRIC_2PAD = re.compile(
    r"(^|[^A-Z])(R|C|L|FB|BEAD)\d{0,4}([^A-Z]|$)|0402|0603|0805|1206|1210|2010|2512|SOD|SMA|SMB",
    re.I,
)


def _is_symmetric_180(ref: str, comp, diff: float) -> bool:
    """判断"相差 180° 也无所谓"的对称两脚件。"""
    if abs(diff - 180.0) > 1.0:
        return False
    pads = getattr(comp, "pads", ()) or ()
    if len(pads) != 2:
        return False
    footprint = (getattr(comp, "footprint", "") or "").upper()
    # 明确带极性的封装不降级
    if any(token in footprint for token in ("LED", "DIODE", "POLAR", "TANT", "ELEC", "CAP-POL")):
        return False
    digest = f"{ref} {footprint}"
    return bool(_SYMMETRIC_2PAD.search(digest))


def _fold_cpl_board_offset(findings: list[Finding]) -> list[Finding]:
    """贴片坐标整体平移（拼板原点差异）折叠成一条。

    反馈实证：HelloWord 的 PCB-Keyboard 一次报 247 条 CPL_POSITION_MISMATCH，
    全部是同一个 341.399mm 向量——这是拼板/板框原点差异，不是 247 个器件贴错。
    规则：同一偏移向量覆盖 >=5 个器件且占全部偏移器件的多数时，折叠为一条 warn。
    """
    if len(findings) <= 2:
        return findings
    buckets: dict[tuple[float, float], list[Finding]] = {}
    for finding in findings:
        parts = (finding.actual or "").replace("(", "").replace(")", "").replace(",", " ").split()
        pose = (finding.expected or "").replace("(", "").replace(")", "").replace(",", " ").split()
        try:
            dx = round(float(parts[0]) - float(pose[0]), 1)
            dy = round(float(parts[1]) - float(pose[1]), 1)
        except (ValueError, IndexError):
            return findings
        # 零向量不是"整板偏移"：这是 CPL_POSE_ORIGIN_MISMATCH 这类"坐标相同、语义不同"的
        # info，保留原级别，不能被折叠升级成 warn（实测 RA6E2 18 个器件被误折叠）。
        if abs(dx) < 0.05 and abs(dy) < 0.05:
            continue
        buckets.setdefault((dx, dy), []).append(finding)
    vector, group = max(buckets.items(), key=lambda item: len(item[1]))
    if len(group) < 5 or len(group) < 0.5 * len(findings):
        return findings
    kept = [finding for finding in findings if finding not in group]
    kept.append(
        Finding(
            code="CPL_BOARD_OFFSET",
            severity="warn",
            message=(
                f"{len(group)} 个器件的贴片坐标与 PCB 位姿整体相差 "
                f"({vector[0]:.1f}, {vector[1]:.1f}) mm（同一偏移向量）："
                "这是拼板/板框原点差异，不是逐个器件贴错；请确认 CPL 的基准原点后重导"
            ),
            expected="CPL 与 PCB 同原点",
            actual=f"整体偏移 ({vector[0]:.1f}, {vector[1]:.1f})",
            evidence={
                "offset_mm": list(vector),
                "count": len(group),
                "refdes": [f.refdes for f in group[:20]],
            },
        )
    )
    return kept


def _check_cpl_vs_board(
    cpl: PlacementTable, board, pads=None, duplicates: dict[str, int] | None = None, mechanical_refs: set[str] | None = None
) -> list[Finding]:
    """贴片文件 vs PCB 器件位姿：位号/坐标/旋转/板面四项对账。

    这是 S4 的核心对账——CPL 和器件位姿是两条独立导出路径，
    转错 90/180 度、坐标偏移、把底层件当顶层贴，都会在这里露出来。
    """
    findings: list[Finding] = []
    dup = duplicates or {}
    mechanical = mechanical_refs or set()
    comps = board.by_refdes() if board is not None else {}
    placements = cpl.by_refdes()
    # 重复位号由 _check_cpl_instances 按物理实例单独处理，这里跳过，避免"取最后一个"
    for ref in dup:
        comps.pop(ref, None)
        placements.pop(ref, None)
    # 结构件（安装孔/定位孔）：贴片坐标本来就以孔位为准，不参与位置/旋转/板面校验
    for ref in mechanical:
        comps.pop(ref, None)
        placements.pop(ref, None)
    for ref in sorted(set(comps) - set(placements)):
        findings.append(
            Finding(code="CPL_COMPONENT_MISSING", severity="error", message=f"PCB 上有器件 {ref}，贴片坐标缺失（会漏贴）", refdes=ref)
        )
    for ref in sorted(set(placements) - set(comps)):
        p = placements[ref]
        findings.append(
            Finding(
                code="CPL_COMPONENT_EXTRA",
                severity="warn",
                message=f"贴片坐标里有 {ref}，PCB 器件位姿里没有",
                refdes=ref,
                x=p.x,
                y=p.y,
            )
        )
    centroids = _pad_centroids(pads)
    for ref in sorted(set(comps) & set(placements)):
        comp, place = comps[ref], placements[ref]
        finding = _cpl_position_finding(ref, comp, place, centroids.get(ref))
        if finding is not None:
            findings.append(finding)
        diff = abs((place.rotation - comp.rotation + 180.0) % 360.0 - 180.0)
        if diff > 1.0:
            symmetric = _is_symmetric_180(ref, comp, diff)
            findings.append(
                Finding(
                    code="CPL_ROTATION_SYMMETRIC" if symmetric else "CPL_ROTATION_MISMATCH",
                    severity="info" if symmetric else "error",
                    message=(
                        f"{ref} 贴片旋转角 {place.rotation:.1f}° 与 PCB 位姿 {comp.rotation:.1f}° 相差 180.0°，"
                        "两脚对称件旋转 180° 电气上等价（极性件需人工确认）"
                        if symmetric
                        else f"{ref} 贴片旋转角 {place.rotation:.1f}° 与 PCB 位姿 {comp.rotation:.1f}° 相差 {diff:.1f}°，会贴错方向"
                    ),
                    refdes=ref,
                    x=place.x,
                    y=place.y,
                    expected=f"{comp.rotation:.1f}°",
                    actual=f"{place.rotation:.1f}°",
                )
            )
        side = (place.side or "").strip().upper()[:1]
        expect = {"top": "T", "bottom": "B"}.get(comp.side, "")
        if side and expect and side != expect:
            findings.append(
                Finding(
                    code="CPL_SIDE_MISMATCH",
                    severity="error",
                    message=f"{ref} 在 PCB 上位于{'顶层' if expect == 'T' else '底层'}，贴片文件却标为 {place.side}",
                    refdes=ref,
                    expected=expect,
                    actual=place.side,
                )
            )
    if dup:
        findings.extend(_check_cpl_instances(cpl, board, dup))
    return _fold_cpl_board_offset(findings)


def _check_bom_vs_board(bom: BomTable, board, roles_map: dict | None = None) -> list[Finding]:
    """BOM 对账：只对"应该出现在 BOM 里"的器件负责。

    真实开源板上踩过：选贴件、安装孔、测试点（PCB 属性 addIntoBom=false）本来就不进 BOM，
    早期版本不看这个属性，把 SF32 核心板上 20 个安装孔/测试点全报成"BOM 缺料"。
    现在：addIntoBom=false 与结构件直接排除，并且排除数量作为 info 明示，避免"悄悄少检"。
    """
    findings: list[Finding] = []
    if board is None:
        return findings
    roles_map = roles_map or {}
    board_refs = {c.refdes for c in board.components if c.refdes}
    if not board_refs:
        return findings

    excluded: dict[str, list[str]] = {}
    required: set[str] = set()
    for ref in sorted(board_refs):
        role = roles_map.get(ref)
        if role is not None and not role.in_bom:
            excluded.setdefault(role.role, []).append(ref)
            continue
        required.add(ref)

    bom_refs = bom.refdes_set()
    for ref in sorted(required - bom_refs):
        findings.append(
            Finding(code="BOM_COMPONENT_MISSING", severity="error", message=f"PCB 上有器件 {ref}，BOM 里缺失（会漏料）", refdes=ref)
        )
    for ref in sorted(bom_refs - board_refs):
        findings.append(Finding(code="BOM_COMPONENT_EXTRA", severity="warn", message=f"BOM 里有 {ref}，PCB 器件位姿里没有", refdes=ref))

    if excluded:
        parts = []
        for role, refs in sorted(excluded.items()):
            label = roles.ROLE_LABELS.get(role, role)
            shown = "、".join(refs[:8]) + ("…" if len(refs) > 8 else "")
            parts.append(f"{label} {len(refs)} 个（{shown}）")
        findings.append(
            Finding(
                code="BOM_SCOPE_EXCLUDED",
                severity="info",
                message="以下器件按角色不进 BOM，未参与对账：" + "；".join(parts),
                expected="BOM 只对需要装配的电气件对账",
                actual=f"排除 {sum(len(v) for v in excluded.values())} 个",
                evidence={"excluded": {k: v for k, v in excluded.items()}},
            )
        )
    return findings


def _timed(stats: dict, key: str, fn):
    t0 = time.time()
    try:
        return fn()
    finally:
        stats[f"{key}_ms"] = int((time.time() - t0) * 1000)


def _subset_s1_for_board(s1: NetGraph, board_refs: set[str]) -> tuple[NetGraph, int]:
    """多 Board 工程：把 S1 网表裁剪到"本 PCB 上的位号"，用于按板执行 S1↔S2。

    跨板网络（一端在本板、另一端在别的 Board）无法判定，单独返回计数，
    由调用方登记不可判——不猜、也不假装执行过。
    """
    kept: dict[str, frozenset] = {}
    cross = 0
    for net, pins in s1.nets.items():
        on_board = frozenset(pin for pin in pins if pin[0] in board_refs)
        if not on_board:
            continue
        if len(on_board) < len(pins):
            cross += 1
            continue
        kept[net] = on_board
    return NetGraph(kept, source=getattr(s1, "source", "")), cross


def _multi_board_scope(data: PackageData) -> dict | None:
    """多 Board/多 PCB 工程：原理图网表覆盖整个工程，与单板 PCB 不是一一对应。

    实测 09_RK3588_8L（45MB 工程，4 个 Board / 4 个 PCB）只导出其中一个 PCB，
    S1 有 4345 个引脚而 S2 只有 490 个焊盘，直接对账会刷出 793 条“仅一侧存在”，
    并误报 90 条同名网络拓扑差异。这类工程只能做“单板子集”检查：
    跳过 S1↔S2 与 S1↔artwork 的设计侧对账，改用 PCB 焊盘划分做 artwork 对照。
    """
    info = getattr(data, "pcb_info", None) or {}
    boards = info.get("boards") or []
    pcbs = info.get("pcbs") or []
    if len(boards) <= 1 and len(pcbs) <= 1:
        return None
    current = info.get("current") or {}
    return {
        "boards": len(boards),
        "pcbs": len(pcbs),
        "chosen": current.get("name") or "",
        "board": current.get("board") or "",
    }


def _match_any(refdes: str, patterns: list[str]) -> bool:
    """位号是否命中任一 glob 模式（大小写不敏感）。"""
    if not refdes or not patterns:
        return False
    upper = refdes.upper()
    return any(fnmatch.fnmatchcase(upper, pat.upper()) for pat in patterns)


def _apply_ignores(
    findings: list[Finding],
    report: Report,
    ignore_refdes: list[str] | None,
    ignore_codes: list[str] | None,
) -> list[Finding]:
    """按用户显式指定的位号/代码过滤，并把过滤结果作为 info 写进报告。"""
    refs = [p for p in (ignore_refdes or []) if p.strip()]
    codes = {c.strip().upper() for c in (ignore_codes or []) if c.strip()}
    if not refs and not codes:
        return findings
    kept: list[Finding] = []
    dropped_by_ref: dict[str, int] = {}
    dropped_by_code: dict[str, int] = {}
    for finding in findings:
        if finding.refdes and _match_any(finding.refdes, refs):
            dropped_by_ref[finding.refdes] = dropped_by_ref.get(finding.refdes, 0) + 1
            continue
        if finding.code.upper() in codes:
            dropped_by_code[finding.code] = dropped_by_code.get(finding.code, 0) + 1
            continue
        kept.append(finding)
    if dropped_by_ref or dropped_by_code:
        parts = []
        if dropped_by_ref:
            parts.append(
                "按位号排除 "
                + "、".join(f"{ref}({count} 条)" for ref, count in sorted(dropped_by_ref.items())[:10])
            )
        if dropped_by_code:
            parts.append(
                "按代码排除 " + "、".join(f"{code}({count} 条)" for code, count in sorted(dropped_by_code.items()))
            )
        report.findings.append(
            Finding(
                code="SCOPE_IGNORED",
                severity="info",
                message="已按用户指定范围排除：" + "；".join(parts),
                expected="默认不做任何排除",
                actual=f"排除 {sum(dropped_by_ref.values()) + sum(dropped_by_code.values())} 条",
                evidence={"by_refdes": dropped_by_ref, "by_code": dropped_by_code},
            )
        )
    return kept


def run_check_data(
    data: PackageData,
    *,
    project: str = "",
    out_dir: Path | str | None = None,
    with_artwork: bool = True,
    resolution_mm: float | None = None,
    ignore_refdes: list[str] | None = None,
    ignore_codes: list[str] | None = None,
    profile: str = "auto",
    include_regions: bool | None = None,
) -> CheckResult:
    if include_regions is None:
        # 默认用几何模型（铺铜进栅格）；SIGNOFF_ARTWORK_REGIONS=0 可回退到虚拟铺铜节点
        env_value = os.environ.get("SIGNOFF_ARTWORK_REGIONS", "")
        include_regions = env_value.strip().lower() not in {"0", "false", "no", "off"}
    report = Report(project=project or "package")
    stats: dict = {}
    images = data.images
    ipc = data.ipc
    pads = data.pads
    s1 = data.s1

    if profile and profile != "auto":
        stats["profile"] = profile
    stats.update(
        {
            "gerber_layers": sorted(images),
            "ipc_records": len(data.ipc_raw.pads) if data.ipc_raw else 0,
            "ipc_pins": len(ipc.pads) if ipc else 0,
            "ipc_vias": len(data.ipc_vias.pads) if data.ipc_vias else 0,
            "region_model": "geometry" if include_regions else "virtual_pours",
            "pcb_pads": len(pads.pads) if pads else 0,
            "s1_nets": len(s1.nets) if s1 else 0,
            "s1_pins": len(s1.pins()) if s1 else 0,
            "cpl_placements": len(data.cpl.placements) if data.cpl else 0,
            "bom_lines": len(data.bom.lines) if data.bom else 0,
        }
    )

    # 多 Board 工程只导出了其中一个 PCB：S1 覆盖整个工程，不能和单板对账
    multi_scope = _multi_board_scope(data)
    s2_graph = graph_from_pads(pads.pads, source="pcb_pads") if pads else None
    # 网络名大小写归一：VCC_3V3_mipi1 与 VCC_3V3_MIPI1 是同一个网络
    s1 = merge_case_variant_nets(s1)
    s2_graph = merge_case_variant_nets(s2_graph)

    # 物理对象身份：位号重复时 (位号, 引脚号) 不是唯一身份，按位号做的集合运算
    # 会把不同器件压成一个，从而误报"网络合并/分裂"。先诊断，再决定能不能下结论。
    duplicates = _duplicate_refdes(data)
    ambiguous_refs = set(duplicates)
    if duplicates:
        shown = "、".join(f"{ref}×{count}" for ref, count in list(duplicates.items())[:12])
        more = "" if len(duplicates) <= 12 else f" 等 {len(duplicates)} 个位号"
        report.findings.append(
            Finding(
                code="DUPLICATE_REFDES_IDENTITY",
                # 数据卫生问题：不影响板厂制造与整板功能，只影响"按位号"的对账可信度。
                # 因此是 warn（需重新编号，但不阻断投板），受影响的网表结论单独登记不可判。
                severity="warn",
                message=(
                    f"{len(duplicates)} 个位号对应多个物理器件（{shown}{more}）："
                    "同一位号+引脚号出现在不同坐标，位号无法唯一标识器件。"
                    "按位号做的网表/贴片对账对这些器件不可靠，需要先去重标注（重新编号）"
                ),
                expected="每个位号唯一对应一个物理器件",
                actual=f"{len(duplicates)} 个位号重复",
                evidence={"duplicates": dict(list(duplicates.items())[:50])},
            )
        )
        if not multi_scope:
            report.mark_unjudged(
                "DUPLICATE_REFDES_IDENTITY",
                "s1-s2",
                f"{len(duplicates)} 个位号重复，涉及这些位号的网表合并/分裂结论本次不予判定（身份不唯一）",
            )
        stats["duplicate_refdes"] = dict(list(duplicates.items())[:50])
    s1_effective = s1
    if multi_scope:
        stats["multi_board"] = multi_scope
        # 按板对账：把 S1 裁剪到本 PCB 的位号，能判的网络照常判，跨板网络只做范围说明。
        board_refs = {pad.refdes for pad in (pads.pads if pads else ()) if pad.refdes}
        cross_nets = 0
        subset = {
            "board_refs": len(board_refs),
            "nets_in_board": 0,
            "cross_board_nets": 0,
            "nets_total": len(s1.nets) if s1 else 0,
        }
        if s1 and board_refs:
            s1_effective, cross_nets = _subset_s1_for_board(s1, board_refs)
            subset.update(
                {
                    "nets_in_board": len(s1_effective.nets),
                    "cross_board_nets": cross_nets,
                }
            )
        elif s1:
            # 本板没有带位号的焊盘（机械板/纯结构板）：无法按板裁剪，
            # 但也不能引用不存在的统计（v0.15.0 在这里抛 KeyError 把两块板判成 UNKNOWN）。
            s1_effective = NetGraph({}, source=getattr(s1, "source", ""))
            report.mark_unjudged(
                "MULTI_BOARD_NO_REFDES_PADS",
                "s1-s2",
                "本 PCB 没有任何带位号的焊盘（机械板/结构板），S1↔S2 源侧对账不适用",
            )
            report.findings.append(
                Finding(
                    code="MULTI_BOARD_NO_REFDES_PADS",
                    severity="info",
                    message=(
                        "本 PCB 没有任何带位号的焊盘（机械板/结构板）：S1↔S2 源侧对账不适用，"
                        "其余检查照常执行"
                    ),
                    expected="原理图网表能与本板焊盘逐脚对账",
                    actual="本板无位号焊盘",
                )
            )
        stats["s1_board_subset"] = subset
        executed = bool(subset["nets_in_board"])
        report.findings.append(
            Finding(
                code="MULTI_BOARD_PARTIAL",
                severity="info",
                message=(
                    f"工程含 {multi_scope['boards']} 个 Board / {multi_scope['pcbs']} 个 PCB，"
                    f"本包只含其中的 {multi_scope['chosen'] or '一个 PCB'}"
                    "（原理图网表覆盖整个工程）；"
                    + (
                        f"S1 已按本 PCB 的 {subset['board_refs']} 个位号裁剪后执行对账"
                        f"（{subset['nets_in_board']} 个网络完全落在本板"
                        + (f"，另有 {cross_nets} 个跨板网络不判定" if cross_nets else "")
                        + "）"
                        if executed
                        else (
                            "本 PCB 没有带位号的焊盘，S1↔S2 源侧对账不适用（机械板/结构板）"
                            if subset["board_refs"] == 0
                            else f"S1 裁剪后本板 0 个网络（{cross_nets} 个网络跨板），S1↔S2 源侧对账不适用"
                        )
                    )
                    + "；artwork 用 PCB 焊盘划分对照，结论只覆盖该 PCB"
                ),
                expected="单 Board 工程或按 Board 分别导出",
                actual=f"{multi_scope['boards']} Board / {multi_scope['pcbs']} PCB",
                evidence={**multi_scope, "s1_subset": stats.get("s1_board_subset")},
            )
        )

    # 源侧一致性（多 Board 工程用裁剪后的本板子集；本板 0 网络时跳过）
    source_graph = s1_effective if (s1_effective is not None and s1_effective.nets) else None
    if source_graph is not None and s2_graph is not None:
        source_findings = _timed(stats, "topology_s1_s2", lambda: _check_topology(source_graph, s2_graph))
        # 引脚级差异只作提示：两极元件脚号镜像、位号命名差异都会落到这里
        source_findings.extend(
            _downgrade_pin_findings(
                _timed(stats, "compare_s1_s2", lambda: compare.compare_graphs(source_graph, s2_graph, "S1", "S2"))
            )
        )
        if multi_scope and source_graph is not None:
            # 跨板网络已在 S1 子集里被裁掉：它们在 S2 侧当然"只有一边有"，不能当差异报。
            allowed = set(source_graph.nets)
            before = len(source_findings)
            source_findings = [f for f in source_findings if not f.net or f.net in allowed]
            dropped = before - len(source_findings)
            if dropped:
                stats["s1_cross_net_findings_dropped"] = dropped
            # S1 是裁剪后的子集：端点集合天然不完整，同名网络的差异只能提示，
            # 不能判成"接错"（否则全板 GND/电源网络会集体变 error）。
            downgraded = 0
            adjusted = []
            for finding in source_findings:
                if finding.severity in ("blocker", "error"):
                    finding = replace(finding, severity="warn")
                    downgraded += 1
                adjusted.append(finding)
            source_findings = adjusted
            if downgraded:
                stats["s1_subset_downgraded"] = downgraded
        report.findings.extend(_split_ambiguous(source_findings, ambiguous_refs, stats, "s1_s2"))
    if ipc and pads:
        aliases = _pin_aliases(ipc, pads)
        if aliases:
            stats["pin_aliases"] = len(aliases)
            ipc = _apply_pin_aliases(ipc, aliases)
        bridge_findings = _timed(
            stats, "ipc_coverage", lambda: _check_ipc_coverage(ipc, pads, s1_effective, stats)
        )
        bridge_findings.extend(_timed(stats, "pad_coords", lambda: _check_pad_coordinates(ipc, pads)))
        report.findings.extend(_split_ambiguous(bridge_findings, ambiguous_refs, stats, "s2_ipc"))

    # 角色分类：先判断"这是什么"，再决定要不要检查。拿不准的不硬判。
    device_roles = roles.classify_table(data.components)
    device_roles = roles.classify_pads(pads, device_roles)
    # 两脚无源器件（R/C/L/LED）：开路影响的是指示或局部去耦，不阻断整板功能
    two_pin_refs = {
        comp.refdes
        for comp in (data.components.components if data.components is not None else ())
        if comp.refdes and len(getattr(comp, "pads", ()) or ()) == 2
    }
    stats["two_pin_refs"] = len(two_pin_refs)

    # 不逐焊盘判定的位号：结构件（孔环不是焊盘）+ 身份不足（UNKNOWN，焊盘号缺失无法逐脚核对）
    mechanical_refs = {
        ref for ref, role in device_roles.items() if role.role in (roles.MECHANICAL, roles.UNKNOWN_ROLE)
    }

    # 钻孔 vs 焊盘：独立几何证据，不受 artwork 门控影响；需要先有角色分类才能跳过结构孔
    if data.drills:
        report.findings.extend(
            _timed(
                stats,
                "drill_vs_pads",
                lambda: _check_drill_vs_pads(data.drills, ipc, data.ipc_vias, mechanical_refs),
            )
        )

    if device_roles:
        counts = {}
        for role in device_roles.values():
            counts[role.role] = counts.get(role.role, 0) + 1
        stats["device_roles"] = counts
        stats["mechanical_refdes"] = sorted(mechanical_refs)[:40]

    # 物理真值
    if with_artwork and ipc:
        raster_config = raster.RasterConfig(
        resolution_mm=resolution_mm or 0.05,
        include_regions=include_regions,
    )
        conn = _timed(
            stats,
            "artwork",
            lambda: raster.build_connectivity(images, data.drills, data.sampling_pads(), raster_config),
        )
        stats["artwork"] = conn.stats
        stats["resolution_mm"] = conn.stats.get("resolution_mm")
        if conn.stats.get("coarsened"):
            report.findings.append(
                Finding(
                    code="RASTER_RES_COARSENED",
                    severity="info",
                    message=(
                        f"板面积过大，栅格分辨率由 0.05mm 放粗到 {conn.stats.get('resolution_mm')}mm 以控制内存与耗时；"
                        "细于该分辨率的细颈/间隙判定能力相应下降"
                    ),
                    expected="0.05 mm",
                    actual=f"{conn.stats.get('resolution_mm')} mm",
                    evidence={"grid": conn.stats.get("grid"), "layers": conn.stats.get("layers")},
                )
            )
        design_graph = None if multi_scope else s1
        compare_graph = design_graph or s2_graph
        art = _timed(
            stats,
            "compare_s1_artwork",
            lambda: _artwork_findings(
                compare_graph,
                conn,
                mechanical_refs,
                ambiguous_refs=ambiguous_refs,
                two_pin_refs=two_pin_refs,
                stats=stats,
                images=images,
            ),
        )
        art.extend(
            _timed(
                stats,
                "pad_positions",
                lambda: _check_flash_positions(
                    images,
                    ipc,
                    mechanical_refs,
                    getattr(conn, "pad_region_drawn", set()) if conn is not None else set(),
                ),
            )
        )
        # 临界连接复核：连通性出现 error 时用半分辨率再判一次，压掉量化粘连造成的假开路/假短路
        art = _timed(
            stats,
            "fine_verify",
            lambda: _fine_verify(
                compare_graph,
                images,
                data.drills,
                data.sampling_pads(),
                art,
                raster_config,
                stats,
                ambiguous_refs=ambiguous_refs,
                two_pin_refs=two_pin_refs,
                mechanical_refs=mechanical_refs,
            ),
        )
        gated = _gate_artwork(
            art,
            compare_graph,
            stats,
            conn=conn,
            mechanical=mechanical_refs,
            images=images,
        )
        report.findings.extend(gated)
        # 孔的层跨度：钻孔文件名能证明是通孔/层对时，跨层连接是可证明的；
        # 只有"文件名既不是通孔也没有层对"时才登记不可判，不再对多层板无条件登记。
        copper_layers = sorted((stats.get("artwork") or {}).get("layers") or {})
        unknown_span_files = [
            str(getattr(drill, "source", ""))
            for drill in (data.drills or ())
            if any(getattr(h, "plated", False) for h in getattr(drill, "holes", ()) or ())
            and not getattr(drill, "span_known", True)
        ]
        stats["hole_span_unknown_files"] = unknown_span_files
        if len(copper_layers) > 2 and unknown_span_files and profile != "2l":
            report.mark_unjudged(
                "HOLE_SPAN_UNKNOWN",
                "artwork",
                f"本板有 {len(copper_layers)} 个铜层"
                f"（{'、'.join(copper_layers)}），"
                f"{len(unknown_span_files)} 个钻孔文件无法证明孔跨度（{('、'.join(unknown_span_files[:3]))}）；"
                "这些孔按「连通所有铜层」处理，未知跨度的层间连接本次不判定",
                {"copper_layers": copper_layers},
            )

        if stats.get("artwork_gated"):
            reason = stats.get("artwork_gate_reason") or "model_low_confidence"
            report.mark_unjudged(
                "ARTWORK_MODEL_LOW_CONFIDENCE",
                "artwork",
                f"物理铜连通性这次判不了（门控原因：{reason}）——"
                "平面层/铺铜/跨层建模在这块板上不可信，artwork 的短路与开路结论不参与通过判定，需人工复核铺铜",
                {
                    "gate_reason": reason,
                    "resolution_mm": stats.get("resolution_mm"),
                    "hole_conflict_ratio": stats.get("artwork_hole_conflict_ratio"),
                },
            )
        data.artwork = conn  # type: ignore[attr-defined]

    # 生产文件与工艺
    if data.components is not None:
        stats["board_components"] = len(data.components.components)
        if data.cpl:
            report.findings.extend(
        _timed(
            stats,
            "cpl_vs_board",
            lambda: _check_cpl_vs_board(data.cpl, data.components, data.pads, duplicates, mechanical_refs),
        )
    )
        if data.bom:
            report.findings.extend(_check_bom_vs_board(data.bom, data.components, device_roles))
    elif data.cpl and data.bom and pads:
        # 没有器件位姿源时退化为焊盘级对账（只能查位号集合，查不了旋转）
        report.findings.extend(_check_refdes_sets(data.cpl, data.bom, pads))
    report.findings.extend(_check_stackup(data.stackup, images))

    # 证据范围：缺证据或跳过物理检查时，必须显式登记为"不可判"。
    # 否则"没检查到问题"会被读成"完整检查后没有问题"——这是签核最危险的混淆。
    gaps: list[tuple[str, str, str]] = []
    if s1 is None or not s1.nets:
        gaps.append(("EVIDENCE_MISSING_S1", "s1", "原理图网表缺失或为空，S1 侧对账没有执行"))
    if pads is None or not pads.pads:
        gaps.append(("EVIDENCE_MISSING_PADS", "s2", "PCB 焊盘缺失或为空，S2 侧对账没有执行"))
    if ipc is None or not ipc.pads:
        gaps.append(("EVIDENCE_MISSING_IPC", "ipc356", "IPC-356 焊盘缺失或为空，S3 侧对账没有执行"))
    if not with_artwork:
        gaps.append(
            ("ARTWORK_CHECK_SKIPPED", "artwork", "--no-artwork：本次没有做物理铜连通性检查，结论只覆盖源侧")
        )
    for gap_code, gap_scope, gap_reason in gaps:
        report.mark_unjudged(gap_code, gap_scope, gap_reason)
    if gaps:
        report.findings.append(
            Finding(
                code="SIGNOFF_SCOPE_PARTIAL",
                severity="info",
                message="本次签核的证据范围不完整：" + "；".join(reason for _, _, reason in gaps),
                expected="四源齐全（S1/S2/S3/工艺）且物理连通性已检查",
                actual=f"缺少 {len(gaps)} 项证据或检查",
                evidence={"gaps": [{"code": code, "scope": scope, "reason": reason} for code, scope, reason in gaps]},
            )
        )
        stats["evidence_gaps"] = [code for code, _, _ in gaps]

    report.stats = stats
    report.inputs = data.inputs
    report.warnings.extend(data.warnings)
    report.findings = _apply_ignores(report.findings, report, ignore_refdes, ignore_codes)
    report.finalize()

    artifacts = {}
    crops: list[dict] = []
    if out_dir is not None:
        out_path = Path(out_dir)
        extra = {}
        conn = getattr(data, "artwork", None)
        if conn is not None:
            try:
                from .visual import render_board, render_finding_crops

                png = render_board(
                    conn,
                    out_path / "board.png",
                    findings=[f for f in report.findings if f.severity in ("blocker", "error")],
                    title=f"{report.project} 投板签核",
                )
                extra["board_png"] = png
                crops = render_finding_crops(conn, report.findings, out_path)
            except Exception as exc:  # 出图是辅助证据，失败不影响结论
                report.warnings.append(f"板面标注图生成失败：{type(exc).__name__}")
        artifacts = write_reports(report, out_path, extra=extra or None, crops=crops or None)
        if extra.get("board_png"):
            artifacts["png"] = extra["board_png"]
        if crops:
            artifacts["crops"] = str(out_path / "crops")
        try:
            from .pdf import render_signoff_pdf

            pdf_path = render_signoff_pdf(
                report,
                out_path / "signoff.pdf",
                board_png=extra.get("board_png"),
                crops=crops,
            )
            artifacts["pdf"] = pdf_path
        except Exception as exc:  # 一页签核单同样只是辅助产物，失败不影响结论
            report.warnings.append(f"签核单 PDF 生成失败：{type(exc).__name__}")
    return CheckResult(package=None, report=report, artifacts=artifacts, inputs=data.inputs)


def run_check(
    package: Path | str,
    *,
    out_dir: Path | str | None = None,
    with_artwork: bool = True,
    resolution_mm: float | None = None,
    ignore_refdes: list[str] | None = None,
    ignore_codes: list[str] | None = None,
    profile: str = "auto",
    include_regions: bool | None = None,
) -> CheckResult:
    package = Path(package)
    data = load_package(package)
    result = run_check_data(
        data,
        project=package.parent.name if package.name == "package" else package.name,
        out_dir=out_dir,
        with_artwork=with_artwork,
        resolution_mm=resolution_mm,
        ignore_refdes=ignore_refdes,
        ignore_codes=ignore_codes,
        profile=profile,
        include_regions=include_regions,
    )
    result.package = package
    return result


def check_with_guard(package: Path | str, **kwargs) -> CheckResult:
    """任何异常都变成报告里的 blocker，而不是崩掉整个签核。"""
    try:
        return run_check(package, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 报告必须留下失败原因
        report = Report(project=str(package), verdict="UNKNOWN")
        report.add(
            Finding(
                code="SIGNOFF_CRASH",
                severity="blocker",
                message=f"签核流程异常：{exc}",
                evidence={"traceback": traceback.format_exc()},
            )
        )
        report.stats = {"error": str(exc)}
        report.finalize()
        out = kwargs.get("out_dir")
        artifacts = write_reports(report, out) if out else {}
        return CheckResult(package=Path(package), report=report, artifacts=artifacts)