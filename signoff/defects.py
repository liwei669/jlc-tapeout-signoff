"""缺陷注入：在真实制造数据上做"外科手术"，验证签核能不能抓住。

每个变异体只改一处，且提供 undo()，跑完立刻还原，避免变异互相污染。
变异只改内存对象，不写回工程、不碰原始文件。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

import numpy as np

from .models import BOTTOM, THROUGH, TOP, Draw, Flash, Hole, Pad, _is_unknown_net
from .package import PackageData

ARTWORK_CODES = (
    "ARTWORK_OPEN",
    "ARTWORK_SHORT",
    "ARTWORK_PAD_NO_COPPER",
    "ARTWORK_PAD_INCOMPLETE",
    "ARTWORK_PAD_OFFSET",
    "ARTWORK_PAD_POSITION",
)


@dataclass
class Mutant:
    name: str
    kind: str
    codes: tuple[str, ...]
    apply: Callable[[PackageData], None]
    undo: Callable[[PackageData], None]
    detail: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "expected_codes": list(self.codes), "detail": self.detail}


def _offset_image(image, dx: float, dy: float):
    flashes = [replace(f, x=f.x + dx, y=f.y + dy) for f in image.flashes]
    draws = [replace(d, x1=d.x1 + dx, y1=d.y1 + dy, x2=d.x2 + dx, y2=d.y2 + dy) for d in image.draws]
    regions = [
        replace(
            g,
            points=tuple((x + dx, y + dy) for x, y in g.points),
            holes=tuple(tuple((px + dx, py + dy) for px, py in hole) for hole in g.holes),
        )
        for g in image.regions
    ]
    return flashes, draws, regions


def _shift_layer(data: PackageData, layer: str, dx: float, dy: float) -> Mutant:
    img = data.images[layer]
    original = (list(img.flashes), list(img.draws), list(img.regions))
    original_sequence = list(getattr(img, "sequence", []) or [])

    def apply() -> None:
        f, d, g = _offset_image(img, dx, dy)
        # 平移后要同步 sequence：绘制顺序（实心/挖空交替）决定栅格结果
        mapping = {id(a): b for a, b in zip(img.flashes, f)}
        mapping.update({id(a): b for a, b in zip(img.draws, d)})
        mapping.update({id(a): b for a, b in zip(img.regions, g)})
        img.flashes, img.draws, img.regions = f, d, g
        if original_sequence:
            img.sequence = [mapping.get(id(feature), feature) for feature in original_sequence]

    def undo() -> None:
        img.flashes, img.draws, img.regions = original
        if original_sequence:
            img.sequence = list(original_sequence)

    return Mutant(
        name=f"layer_shift_{layer}_{dx:+.2f}_{dy:+.2f}",
        kind="layer_shift",
        codes=ARTWORK_CODES,
        apply=apply,
        undo=undo,
        detail=f"{layer} 层铜整体偏移 ({dx:+.2f}, {dy:+.2f}) mm，模拟层偏/对位错误",
    )


def _shift_drills(data: PackageData, dx: float, dy: float, plated_only: bool = True) -> Mutant:
    original = [(df.holes, list(df.holes)) for df in data.drills]

    def apply() -> None:
        for df in data.drills:
            df.holes = [
                replace(h, x=h.x + dx, y=h.y + dy) if (h.plated or not plated_only) else h for h in df.holes
            ]

    def undo() -> None:
        for df, (_, holes) in zip(data.drills, original):
            df.holes = holes

    return Mutant(
        name=f"drill_shift_{dx:+.2f}_{dy:+.2f}",
        kind="drill_shift",
        codes=("DRILL_HOLE_OFFSET", "DRILL_HOLE_MISSING") + ARTWORK_CODES,
        apply=apply,
        undo=undo,
        detail=f"金属化孔整体偏移 ({dx:+.2f}, {dy:+.2f}) mm，模拟钻孔对位错误",
    )


def _delete_pth(data: PackageData) -> Mutant:
    original = [(df, list(df.holes)) for df in data.drills]

    def apply() -> None:
        for df in data.drills:
            df.holes = [h for h in df.holes if not h.plated]

    def undo() -> None:
        for df, holes in original:
            df.holes = holes

    return Mutant(
        name="drill_delete_plated",
        kind="drill_delete",
        codes=("DRILL_HOLE_MISSING",) + ARTWORK_CODES,
        apply=apply,
        undo=undo,
        detail="删掉全部金属化孔，模拟钻孔文件漏孔/漏导出",
    )


def _bridge_pads(data: PackageData, a: Pad, b: Pad) -> Mutant:
    layer = a.side if a.side in (TOP, BOTTOM) else TOP
    img = data.images[layer]
    seg = Draw(x1=a.x, y1=a.y, x2=b.x, y2=b.y, width=0.25, layer=layer)

    def apply() -> None:
        img.draws = list(img.draws) + [seg]

    def undo() -> None:
        img.draws = [d for d in img.draws if d is not seg]

    return Mutant(
        name=f"bridge_{a.refdes}.{a.pin}__{b.refdes}.{b.pin}",
        kind="short_bridge",
        codes=("ARTWORK_SHORT",),
        apply=apply,
        undo=undo,
        detail=f"在 {layer} 层把 {a.refdes}.{a.pin}({a.net}) 与 {b.refdes}.{b.pin}({b.net}) 用 0.25mm 线连起来",
    )


def _point_in_polygon(x: float, y: float, points: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            t = (y - y1) / (y2 - y1)
            if x < x1 + t * (x2 - x1):
                inside = not inside
    return inside


def _covered_by_region(img, x: float, y: float) -> bool:
    """焊盘中心是否落在实心铺铜里：落在里面时删焊盘闪光不构成缺陷。"""
    for region in img.regions:
        if _point_in_polygon(x, y, list(region.points)):
            return True
    return False


def _remove_flash(data: PackageData, pad: Pad) -> Mutant:
    layer = pad.side if pad.side in (TOP, BOTTOM) else TOP
    img = data.images[layer]
    original = list(img.flashes)

    def apply() -> None:
        keep = []
        for f in img.flashes:
            if abs(f.x - pad.x) < 0.05 and abs(f.y - pad.y) < 0.05:
                continue
            keep.append(f)
        img.flashes = keep

    def undo() -> None:
        img.flashes = original

    return Mutant(
        name=f"pad_flash_missing_{pad.refdes}.{pad.pin}",
        kind="pad_missing",
        codes=("ARTWORK_PAD_INCOMPLETE", "ARTWORK_PAD_NO_COPPER", "ARTWORK_PAD_OFFSET", "ARTWORK_OPEN"),
        apply=apply,
        undo=undo,
        detail=f"删掉 {pad.refdes}.{pad.pin} 在 {layer} 层的焊盘闪光，模拟漏焊盘",
    )


def _rotate_cpl(data: PackageData, refdes: str, delta: float) -> Mutant:
    placements = data.cpl.placements
    idx = next((i for i, p in enumerate(placements) if p.refdes == refdes), None)
    if idx is None:
        raise ValueError(refdes)
    original = placements[idx]

    def apply() -> None:
        placements[idx] = replace(original, rotation=(original.rotation + delta) % 360.0)

    def undo() -> None:
        placements[idx] = original

    return Mutant(
        name=f"cpl_rotate_{refdes}_{delta:+.0f}",
        kind="cpl_rotation",
        codes=("CPL_ROTATION_MISMATCH",),
        apply=apply,
        undo=undo,
        detail=f"把 {refdes} 的贴片旋转角改 {delta:+.0f}°，模拟 CPL 转错",
    )


def _drop_bom_line(data: PackageData) -> Mutant:
    original = list(data.bom.lines)
    idx = max(range(len(original)), key=lambda i: len(original[i].refdes))

    def apply() -> None:
        data.bom.lines = [l for i, l in enumerate(original) if i != idx]

    def undo() -> None:
        data.bom.lines = original

    refs = ",".join(original[idx].refdes)
    return Mutant(
        name="bom_drop_line",
        kind="bom_drop",
        codes=("BOM_COMPONENT_MISSING", "BOM_REFDES_MISSING"),
        apply=apply,
        undo=undo,
        detail=f"删掉 BOM 一行（{refs}），模拟 BOM 漏料",
    )


def _flip_cpl_side(data: PackageData, refdes: str) -> Mutant:
    placements = data.cpl.placements
    idx = next((i for i, p in enumerate(placements) if p.refdes == refdes), None)
    if idx is None:
        raise ValueError(refdes)
    original = placements[idx]
    other = "B" if (original.side or "").upper().startswith("T") else "T"

    def apply() -> None:
        placements[idx] = replace(original, side=other)

    def undo() -> None:
        placements[idx] = original

    return Mutant(
        name=f"cpl_side_{refdes}",
        kind="cpl_side",
        codes=("CPL_SIDE_MISMATCH",),
        apply=apply,
        undo=undo,
        detail=f"把 {refdes} 的贴片板面从 {original.side} 改成 {other}，模拟贴错面",
    )


def _shift_cpl(data: PackageData, refdes: str, dx: float, dy: float) -> Mutant:
    placements = data.cpl.placements
    idx = next((i for i, p in enumerate(placements) if p.refdes == refdes), None)
    if idx is None:
        raise ValueError(refdes)
    original = placements[idx]

    def apply() -> None:
        placements[idx] = replace(original, x=original.x + dx, y=original.y + dy)

    def undo() -> None:
        placements[idx] = original

    return Mutant(
        name=f"cpl_shift_{refdes}_{dx:+.2f}_{dy:+.2f}",
        kind="cpl_position",
        codes=("CPL_POSITION_MISMATCH",),
        apply=apply,
        undo=undo,
        detail=f"把 {refdes} 的贴片坐标平移 ({dx:+.2f}, {dy:+.2f}) mm，模拟坐标导错",
    )


def _drop_cpl_row(data: PackageData) -> Mutant:
    original = list(data.cpl.placements)
    idx = len(original) // 2
    ref = original[idx].refdes

    def apply() -> None:
        data.cpl.placements = [p for i, p in enumerate(original) if i != idx]

    def undo() -> None:
        data.cpl.placements = original

    return Mutant(
        name=f"cpl_drop_{ref}",
        kind="cpl_drop",
        codes=("CPL_COMPONENT_MISSING", "CPL_REFDES_MISSING"),
        apply=apply,
        undo=undo,
        detail=f"删掉贴片坐标里 {ref} 一行，模拟 CPL 漏件",
    )


def _drop_net_pin(data: PackageData, net: str, pin) -> Mutant:
    original = dict(data.s1.nets)
    group = set(original[net])
    group.discard(pin)

    def apply() -> None:
        nets = dict(data.s1.nets)
        if group:
            nets[net] = frozenset(group)
        else:
            nets.pop(net, None)
        data.s1 = replace(data.s1, nets=nets)

    def undo() -> None:
        data.s1 = replace(data.s1, nets=original)

    return Mutant(
        name=f"s1_drop_pin_{pin[0]}.{pin[1]}",
        kind="netlist_drop",
        codes=("S1_S2_PIN_MISSING", "S1_S2_NET_SPLIT", "S1_S2_PIN_EXTRA", "S1_S2_NET_MERGE", "S1_S2_TOPOLOGY_MISMATCH"),
        apply=apply,
        undo=undo,
        detail=f"从原理图网表 {net} 里删掉引脚 {pin[0]}.{pin[1]}，模拟改版后网表不同步",
    )


def _drop_stackup_layer(data: PackageData) -> Mutant:
    layers = data.stackup.get("layers") or []
    copper_index = next((i for i, item in enumerate(layers) if (item.get("kind") or "").lower() == "copper" and i > 0), None)
    removed = None

    def apply() -> None:
        nonlocal removed
        if copper_index is None:
            return
        removed = data.stackup["layers"].pop(copper_index)

    def undo() -> None:
        if removed is not None:
            data.stackup["layers"].insert(copper_index, removed)

    return Mutant(
        name="stackup_copper_layer_drop",
        kind="stackup_mismatch",
        codes=("STACKUP_COPPER_LAYER_MISMATCH",),
        apply=apply,
        undo=undo,
        detail="叠层里删掉一层铜，模拟叠层配置与 Gerber 不一致",
    )


def _drop_ipc_records(data: PackageData) -> Mutant:
    original = list(data.ipc.pads)

    def apply() -> None:
        data.ipc.pads = [pad for index, pad in enumerate(original) if index % 7 != 0]

    def undo() -> None:
        data.ipc.pads = original

    return Mutant(
        name="ipc_coverage_drop",
        kind="ipc_coverage",
        codes=("IPC_COVERAGE_PARTIAL",),
        apply=apply,
        undo=undo,
        detail="删掉约 1/7 的 IPC-356 焊盘记录，模拟测试点文件覆盖不全",
    )


def _shift_pad_coordinate(data: PackageData) -> Mutant:
    target = None
    index = None
    for i, pad in enumerate(data.pads.pads):
        if pad.side in (TOP, BOTTOM) and pad.net and not _is_unknown_net(pad.net):
            target, index = pad, i
            break
    shifted = replace(target, x=target.x + 0.3) if target else None

    def apply() -> None:
        if index is not None and shifted is not None:
            data.pads.pads[index] = shifted

    def undo() -> None:
        if index is not None and target is not None:
            data.pads.pads[index] = target

    return Mutant(
        name="pad_coord_shift_+0.30",
        kind="pad_coord_shift",
        codes=("PAD_COORD_MISMATCH",),
        apply=apply,
        undo=undo,
        detail="只把 PCB 侧一个焊盘坐标挪 0.3mm，模拟焊盘坐标导出错",
    )


def _mark_multi_board(data: PackageData) -> Mutant:
    original = dict(data.pcb_info or {})

    def apply() -> None:
        data.pcb_info = {
            "boards": [{"name": "Board1"}, {"name": "Board2"}],
            "pcbs": [{"name": "PCB1"}, {"name": "PCB2"}],
            "current": {"name": "PCB1", "board": "Board1"},
        }

    def undo() -> None:
        data.pcb_info = original

    return Mutant(
        name="multi_board_marker",
        kind="multi_board",
        codes=("MULTI_BOARD_PARTIAL",),
        apply=apply,
        undo=undo,
        detail="把单板制造包标记为多 Board 工程，模拟一次只导出一个 PCB 的场景",
    )


def _pick_pad_pairs(data: PackageData, layer: str, limit: int) -> list[tuple[Pad, Pad]]:
    pads = [
        p for p in data.ipc.pads if p.side == layer and not _is_unknown_net(p.net)
    ]
    best: list[tuple[float, Pad, Pad]] = []
    for i, a in enumerate(pads):
        for b in pads[i + 1 :]:
            if a.net == b.net or not a.net or not b.net:
                continue
            dist = ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5
            if 0.2 < dist < 3.0:
                best.append((dist, a, b))
    best.sort(key=lambda t: t[0])
    return [(a, b) for _, a, b in best[:limit]]


def build_mutants(data: PackageData) -> list[Mutant]:
    mutants: list[Mutant] = []
    comp_by_refdes = {}
    if data.components is not None:
        comp_by_refdes = {c.refdes: c for c in data.components.components if c.refdes}
    for layer in (TOP, BOTTOM):
        if layer not in data.images:
            continue
        for dx, dy in ((0.2, 0.0), (0.5, 0.0), (0.0, 0.4), (0.3, 0.3)):
            mutants.append(_shift_layer(data, layer, dx, dy))
    for dx, dy in ((0.4, 0.0), (1.2, 0.0), (0.8, -0.8), (0.0, 1.5)):
        mutants.append(_shift_drills(data, dx, dy))
    mutants.append(_delete_pth(data))

    for layer in (TOP, BOTTOM):
        if layer not in data.images:
            continue
        for a, b in _pick_pad_pairs(data, layer, 4):
            mutants.append(_bridge_pads(data, a, b))

    seen_refs: set[str] = set()
    for pad in data.ipc.pads:
        if pad.side not in (TOP, BOTTOM) or pad.refdes in seen_refs:
            continue
        img = data.images.get(pad.side)
        if img is None or _covered_by_region(img, pad.x, pad.y):
            continue  # 铺铜直接盖住焊盘，删闪光不是缺陷
        seen_refs.add(pad.refdes)
        mutants.append(_remove_flash(data, pad))
        if len(seen_refs) >= 4:
            break

    # 180° 变异体只挑"多位脚或带极性"的器件：两脚对称件 180° 电气等价，
    # 拿它测会变成在测 CPL/位姿的 0-180 口径差，而不是缺陷。
    all_refs = list(dict.fromkeys(p.refdes for p in data.cpl.placements))
    asymmetric, symmetric = [], []
    for refdes in all_refs:
        comp = comp_by_refdes.get(refdes)
        pads = getattr(comp, "pads", ()) if comp is not None else ()
        footprint = (getattr(comp, "footprint", "") or "").upper() if comp is not None else ""
        polar = any(token in footprint for token in ("LED", "DIODE", "POLAR", "TANT", "SOD", "SMA"))
        if len(pads) != 2 or polar:
            asymmetric.append(refdes)
        else:
            symmetric.append(refdes)
    for refdes in (asymmetric or all_refs)[:4]:
        mutants.append(_rotate_cpl(data, refdes, 180.0))
    # 90° 对任何器件都错（焊盘对不上），两脚件也照测
    for refdes in (asymmetric + symmetric)[:4]:
        mutants.append(_rotate_cpl(data, refdes, 90.0))
    refs = list(dict.fromkeys(p.refdes for p in data.cpl.placements))
    for refdes in refs[:2]:
        mutants.append(_flip_cpl_side(data, refdes))
    for refdes in refs[2:4]:
        mutants.append(_shift_cpl(data, refdes, 0.3, 0.0))
    mutants.append(_drop_bom_line(data))
    mutants.append(_drop_cpl_row(data))

    # 叠层 / IPC 覆盖 / 坐标 / 多 Board：真实工程里最常见的四类"源侧不一致"
    mutants.append(_drop_stackup_layer(data))
    if data.ipc is not None:
        mutants.append(_drop_ipc_records(data))
    if data.pads is not None:
        mutants.append(_shift_pad_coordinate(data))
    mutants.append(_mark_multi_board(data))

    # 网表侧变异：挑一个多引脚网络删掉一个脚
    for net, pins in list(data.s1.nets.items()):
        if len(pins) >= 3:
            pin = sorted(pins)[0]
            mutants.append(_drop_net_pin(data, net, pin))
            break
    return mutants