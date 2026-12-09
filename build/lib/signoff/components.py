"""S4a：PCB 侧的器件位姿（设计真值）。

来源 `eda.pcb_PrimitiveComponent.get()`，字段里 x/y 是 mil、rotation 是度、
layer 1=顶层 2=底层、designator 是位号。它和 CPL 贴片文件是两条导出路径，
所以可以用来对账"贴片文件有没有把位姿导错"。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import BOTTOM, TOP, UNKNOWN, Pin

MIL_MM = 0.0254
LAYER_SIDE = {1: TOP, 2: BOTTOM}


@dataclass(frozen=True)
class BoardComponent:
    refdes: str
    x: float
    y: float
    rotation: float
    side: str = UNKNOWN
    footprint: str = ""
    pads: tuple[Pin, ...] = ()
    source: str = "pcb_components"
    # PCB 器件属性里的"是否进 BOM"。选贴/不贴件（安装孔、测试点、选贴容阻）这里是 False，
    # 它们本来就不该出现在 BOM 里；早期版本忽略这个字段，导致成片假"BOM 缺料"。
    add_into_bom: bool = True


@dataclass
class ComponentTable:
    components: list[BoardComponent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source: str = "pcb_components"

    def by_refdes(self) -> dict[str, BoardComponent]:
        return {c.refdes: c for c in self.components if c.refdes}

    def refdes_set(self) -> set[str]:
        return {c.refdes for c in self.components if c.refdes}

    def not_in_bom(self) -> set[str]:
        """标记为不进 BOM 的位号（addIntoBom=false）。"""
        return {c.refdes for c in self.components if c.refdes and not c.add_into_bom}


def parse_components_json(payload: dict, source: str = "pcb_components") -> ComponentTable:
    table = ComponentTable(source=source)
    items = payload.get("items") if isinstance(payload, dict) else None
    if items is None:
        table.warnings.append("components.json 缺少 items 字段")
        return table
    for item in items:
        raw = item.get("raw") if isinstance(item, dict) else None
        if not isinstance(raw, dict):
            table.warnings.append(f"器件 {item.get('primitiveId') if isinstance(item, dict) else '?'} 读取失败，已跳过")
            continue
        refdes = (raw.get("designator") or "").strip()
        if not refdes:
            table.warnings.append(f"器件 primitiveId={raw.get('primitiveId')} 没有位号，已跳过")
            continue
        try:
            x = float(raw.get("x", 0.0)) * MIL_MM
            y = float(raw.get("y", 0.0)) * MIL_MM
            rotation = float(raw.get("rotation", 0.0))
        except (TypeError, ValueError):
            table.warnings.append(f"器件 {refdes} 坐标无法解析，已跳过")
            continue
        pads = tuple(
            (refdes, str(p.get("padNumber", "")))
            for p in (raw.get("pads") or [])
            if isinstance(p, dict) and p.get("padNumber") not in (None, "")
        )
        footprint = ""
        fp = raw.get("footprint")
        if isinstance(fp, dict):
            footprint = (fp.get("name") or "").strip()
        # addIntoBom 可能缺失（老导出包），缺失时按 True 处理，保持旧行为
        add_into_bom = raw.get("addIntoBom")
        add_into_bom = True if add_into_bom is None else bool(add_into_bom)
        table.components.append(
            BoardComponent(
                refdes=refdes,
                x=x,
                y=y,
                rotation=rotation,
                side=LAYER_SIDE.get(raw.get("layer"), UNKNOWN),
                footprint=footprint,
                pads=pads,
                source=source,
                add_into_bom=add_into_bom,
            )
        )
    return table