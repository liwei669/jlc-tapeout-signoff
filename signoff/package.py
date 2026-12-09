"""制造包的数据容器：把"读文件"与"做判断"分开，便于缺陷注入基准测试。

这里同时负责三件"现场脏活"（真实导出文件里一定会遇到）：
1. 编码：CPL/BOM 是 UTF-16LE 带 BOM，其余是 UTF-8；
2. 引脚别名：IPC-356 用 U3.T1/T2，PCB 数据用 U3.B1A12/A1B12，按坐标匹配统一；
3. 板面：IPC-356 末尾的 S 字段在嘉立创导出里不可靠（SMD 全标 S2，但实际在顶层），
   以 PCB 焊盘 layer（1=top/2=bottom/12=through）为准，并把可疑点写进 warnings。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import components, excellon, gerber, ipc356, manufacturing, netlist
from .models import BOTTOM, THROUGH, TOP, Draw, Flash, Pad, PadTable, Region, replace_image_features

LAYER_SIDE = {1: TOP, 2: BOTTOM, 12: THROUGH}


@dataclass
class PackageData:
    images: dict = field(default_factory=dict)
    drills: list = field(default_factory=list)
    ipc_raw: PadTable | None = None
    ipc_scale: float | None = None
    origin_offset: tuple[float, float] | None = None
    cpl_offset: tuple[float, float] | None = None
    ipc: PadTable | None = None
    ipc_vias: PadTable | None = None
    pads: PadTable | None = None
    s1: object | None = None
    cpl: object | None = None
    bom: object | None = None
    components: object | None = None
    stackup: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)
    # 导出时的工程结构（Board/PCB 列表）；多 Board 工程要靠它判断对账口径
    pcb_info: dict = field(default_factory=dict)

    def clone(self) -> "PackageData":
        import copy

        return copy.deepcopy(self)

    def sampling_pads(self) -> PadTable:
        """artwork 采样点：元件焊盘 + 过孔测试点。

        几何以 pads.json（PCB 侧真实焊盘）为准，IPC-356 只提供身份（位号/引脚/网络）兜底：
        实测 RA6E2 U1.2 的 IPC 记录缺 Y 尺寸、pads.json 是 1.9×5.4mm 的多边形焊盘，
        只信 IPC 会把焊盘尺寸算成 0，孔径与区域绘制判据一起失效。
        """
        geometry = {pad.key: pad for pad in (self.pads.pads if self.pads else ()) if pad.key}
        pads: list[Pad] = []
        for pad in self.ipc.pads if self.ipc else ():
            source = geometry.get(pad.key)
            if source is not None:
                pads.append(
                    replace(
                        pad,
                        x=source.x,
                        y=source.y,
                        w=source.w,
                        h=source.h,
                        rotation=source.rotation,
                        side=source.side or pad.side,
                        plated=source.plated,
                        hole_diameter=source.hole_diameter,
                        polygon=source.polygon,
                    )
                )
            else:
                pads.append(pad)
        if self.ipc_vias:
            pads.extend(self.ipc_vias.pads)
        return PadTable(pads=pads, source="ipc+via+pcb_geometry")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text_any(path: Path) -> str:
    """按 BOM 自动识别编码；嘉立创的 CPL/BOM 是 UTF-16LE 带 BOM。"""
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _load_json(path: Path) -> dict:
    return json.loads(read_text_any(path))


def _nearest_pad(pool: list[Pad], x: float, y: float, tol: float = 0.02) -> Pad | None:
    best: Pad | None = None
    best_d = tol
    for pad in pool:
        d = max(abs(pad.x - x), abs(pad.y - y))
        if d <= best_d:
            best, best_d = pad, d
    return best


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def detect_origin_offset(
    exported: PadTable,
    reference: PadTable,
    *,
    tol: float = 0.02,
    min_pairs: int = 10,
    threshold: float = 0.05,
) -> tuple[float, float] | None:
    """检测"导出文件用了另一个原点"造成的整体平移。

    真实板上见过：IPC-356 与 CPL 的坐标被平移了同一个 (0.38, 0.47) mm，而
    pads.json / 器件位姿用的是板坐标。不补偿就会退化成上百条"每个焊盘都偏了"
    的假报，真正的单点错误被淹没；补偿后作为一条 warning 报出来才对用户有用。
    """
    ref_by = {(p.refdes, p.pin): p for p in reference.pads}
    deltas = [
        (ref_by[(p.refdes, p.pin)].x - p.x, ref_by[(p.refdes, p.pin)].y - p.y)
        for p in exported.pads
        if (p.refdes, p.pin) in ref_by
    ]
    if len(deltas) < min_pairs:
        return None
    mx = _median([d[0] for d in deltas])
    my = _median([d[1] for d in deltas])
    if abs(mx) <= threshold and abs(my) <= threshold:
        return None
    hit = sum(1 for dx, dy in deltas if abs(dx - mx) <= tol and abs(dy - my) <= tol)
    if hit / len(deltas) < 0.9:
        return None
    return (round(mx, 4), round(my, 4))


def shift_table(table: PadTable, dx: float, dy: float) -> PadTable:
    return PadTable(
        pads=[replace(p, x=p.x + dx, y=p.y + dy) for p in table.pads],
        source=table.source,
        warnings=list(table.warnings),
        vias=[replace(p, x=p.x + dx, y=p.y + dy) for p in (getattr(table, "vias", []) or [])],
    )


def shift_artwork(images: dict, drills: list, dx: float, dy: float) -> None:
    """把 Gerber/钻孔整体平移到 PCB 板坐标（导出器与 API 用的原点常常不同）。

    必须同时平移 Region 的挖空多边形（holes）：只移外轮廓会让挖空留在原地，
    出现平移前该处无铜、平移后该处有铜的假铜。列表顺序即绘制顺序，replace 保序。
    """

    def move_points(points):
        return tuple((px + dx, py + dy) for px, py in points)

    def move(feature):
        if isinstance(feature, Flash):
            return replace(feature, x=feature.x + dx, y=feature.y + dy)
        if isinstance(feature, Draw):
            return replace(feature, x1=feature.x1 + dx, y1=feature.y1 + dy, x2=feature.x2 + dx, y2=feature.y2 + dy)
        if isinstance(feature, Region):
            holes = tuple(move_points(hole) for hole in feature.holes)
            return replace(feature, points=move_points(feature.points), holes=holes)
        return feature

    for image in images.values():
        replace_image_features(image, move)
    for drill in drills:
        drill.holes = [replace(h, x=h.x + dx, y=h.y + dy) for h in drill.holes]


def load_package(package: Path | str) -> PackageData:
    package = Path(package)
    if not package.is_dir():
        raise FileNotFoundError(f"制造包目录不存在：{package}")

    def track(name: str) -> Path:
        p = package / name
        if not p.exists():
            raise FileNotFoundError(f"制造包缺少 {name}：{p}")
        return p

    data = PackageData()
    for name in ("gerber.zip", "ipc356a.txt", "pads.json", "sch_netlist.asc", "cpl.csv", "bom.csv", "stackup.json"):
        p = track(name)
        data.inputs[name] = {"size": p.stat().st_size, "sha256": _sha256(p)}

    data.images = gerber.load_gerber_zip(package / "gerber.zip")
    data.drills = excellon.load_drills_zip(package / "gerber.zip")
    data.ipc_raw = ipc356.parse_ipc356(read_text_any(package / "ipc356a.txt"), source="ipc356a")
    data.pads = netlist.parse_pads_json(_load_json(package / "pads.json"), source="pcb_pads")
    # IPC-356 的单位取决于导出设置（0.0001in / 0.001in / 0.001mm 都见过），
    # 用 PCB 焊盘的坐标范围反推真实单位，否则后面逐焊盘核对会整板错位
    data.ipc_scale = ipc356.detect_units(data.ipc_raw, data.pads)
    if data.ipc_scale is not None and abs(data.ipc_scale - ipc356.DEFAULT_MM_PER_UNIT) > 1e-9:
        data.ipc_raw = ipc356.rescale_table(data.ipc_raw, data.ipc_scale / ipc356.DEFAULT_MM_PER_UNIT)
        data.warnings.append(
            f"IPC-356 坐标单位按 {data.ipc_scale:.6g} mm/单位 解析（与默认 0.0001in 不同，已按 PCB 焊盘范围反推）"
        )
    # 引脚别名（U3.T1->B1A12）与板面以 pads.json 为准；过孔单独保留作采样点
    data.ipc, data.aliases = ipc356.canonicalize_pins(data.ipc_raw, data.pads)
    data.ipc_vias = PadTable(pads=list(getattr(data.ipc_raw, "vias", []) or []), source="ipc356a-via")

    # 导出原点与板坐标不一致时先对齐 IPC 坐标，再对齐 CPL 坐标（同一块板通常同一个偏移）
    offset = detect_origin_offset(data.ipc, data.pads)
    if offset is not None:
        data.origin_offset = offset
        data.ipc = shift_table(data.ipc, *offset)
        data.ipc_vias = shift_table(data.ipc_vias, *offset)
        shift_artwork(data.images, data.drills, *offset)
        data.warnings.append(
            f"IPC-356/Gerber 坐标原点与 PCB 板坐标相差 ({offset[0]:+.3f}, {offset[1]:+.3f}) mm，已统一到板坐标后再核对"
        )
    data.warnings.extend(getattr(data.ipc_raw, "warnings", []) or [])
    if data.aliases:
        shown = "、".join(f"{k}->{v}" for k, v in list(data.aliases.items())[:6])
        data.warnings.append(f"IPC-356 与 PCB 数据存在 {len(data.aliases)} 个引脚命名别名（按坐标对齐）：{shown}")
    if data.ipc_vias.pads:
        data.warnings.append(f"IPC-356 中的 {len(data.ipc_vias.pads)} 个过孔测试点只用于 artwork 采样，不参与网络比对")
    data.s1 = netlist.parse_pads_netlist(read_text_any(package / "sch_netlist.asc"), source="sch_netlist")
    data.cpl = manufacturing.parse_cpl_csv(read_text_any(package / "cpl.csv"), source="cpl")
    data.bom = manufacturing.parse_bom_csv(read_text_any(package / "bom.csv"), source="bom")
    data.stackup = _load_json(package / "stackup.json")
    pcb_info_path = package / "pcb_info.json"
    if pcb_info_path.exists():
        data.inputs["pcb_info.json"] = {"size": pcb_info_path.stat().st_size, "sha256": _sha256(pcb_info_path)}
        data.pcb_info = _load_json(pcb_info_path)

    # 器件位姿是可选源：老制造包里没有时，贴片旋转/位置只能降级为不校验
    comp_path = package / "components.json"
    if comp_path.exists():
        data.inputs["components.json"] = {"size": comp_path.stat().st_size, "sha256": _sha256(comp_path)}
        data.components = components.parse_components_json(_load_json(comp_path), source="pcb_components")
        # CPL 与 PCB 器件位姿同样可能各用一套原点
        ref = PadTable(
            pads=[
                Pad(net="", refdes=c.refdes, pin="1", x=c.x, y=c.y, side=c.side, source="pcb_components")
                for c in data.components.components
            ],
            source="pcb_components",
        )
        cpl_ref = PadTable(
            pads=[
                Pad(net="", refdes=p.refdes, pin="1", x=p.x, y=p.y, side=p.side, source="cpl")
                for p in (data.cpl.placements if data.cpl else [])
            ],
            source="cpl",
        )
        cpl_offset = detect_origin_offset(cpl_ref, ref, min_pairs=5)
        if cpl_offset is not None and data.cpl is not None:
            data.cpl_offset = cpl_offset
            data.cpl.placements = [
                replace(p, x=p.x + cpl_offset[0], y=p.y + cpl_offset[1]) for p in data.cpl.placements
            ]
            data.warnings.append(
                f"CPL 坐标原点与 PCB 器件位姿相差 ({cpl_offset[0]:+.3f}, {cpl_offset[1]:+.3f}) mm，已对齐后再核对"
            )
    else:
        data.warnings.append("制造包缺少 components.json（PCB 器件位姿），贴片位姿对账降级为跳过")
    return data