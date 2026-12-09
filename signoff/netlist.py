"""PADS ASCII / 嘉立创EDA 导出的焊盘与网表解析。

三个入口：

- ``parse_pads_json``：解析 EDA PCB API 导出的焊盘 JSON（items + details 两段，
  通过 primitiveId 合并）。坐标单位 mil，统一乘 0.0254 转成毫米。
- ``parse_pads_netlist``：解析 PADS ASCII 网表的 ``*SIGNAL*`` 段。引脚形如
  ``U2.1`` / ``U3.B6`` / ``U3.A1B12``，按第一个 '.' 拆成（位号，引脚名），
  引脚名里的字母、大小写、A1B12 这类复合名都原样保留。
- ``parse_sch_netlist_json``：解析 EDA 的网表 JSON。它可能是 ``{steps, text}``
  包一层、里面才是真正的网表 JSON，也可能是顶层直接给 ``nets``；顶层没有
  ``nets`` 时回退到 ``components[*].pinInfoMap`` 还原网络。真实数据优先用 asc。

``NetGraph`` 在 models.py 里已定稿、没有 warnings 字段，所以这里的解析告警
同时走两层：标准的 :mod:`warnings`，以及挂在图对象上的 ``warnings`` 属性
（``getattr(graph, "warnings", [])`` 可读）。不修改 models.py。
"""
from __future__ import annotations

import json
import warnings as _warnings

from signoff.models import (
    BOTTOM,
    THROUGH,
    TOP,
    UNKNOWN,
    NetGraph,
    Pad,
    PadTable,
    Pin,
    _is_unknown_net,
)

MIL_TO_MM = 0.0254


def _ensure_text(text: str, warnings_list: list[str] | None = None) -> str:
    """把 bytes 也吃下：先认 UTF-16 BOM，再按 UTF-8 处理。"""
    if isinstance(text, (bytes, bytearray)):
        raw = bytes(text)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16", errors="replace")
        return raw.decode("utf-8-sig", errors="replace")
    return str(text).lstrip("\ufeff")


def _attach_warnings(graph: NetGraph, messages: list[str]) -> NetGraph:
    """把告警同时送到 warnings 模块和图对象上（NetGraph 没有 warnings 字段）。"""
    if not messages:
        return graph
    for msg in messages:
        _warnings.warn(msg, RuntimeWarning, stacklevel=3)
    try:
        object.__setattr__(graph, "warnings", list(messages))
    except Exception:  # pragma: no cover - 理论上不会发生
        pass
    return graph


def _to_float(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace('"', "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _side_from_layer(
    layer: int | None, hole, metallization
) -> tuple[str, bool]:
    """由层号 / 孔 / 金属化标记推出（面，是否镀通）。

    样本里 layer=1 是顶层贴片焊盘，layer=12 是带钻孔的多层插件焊盘；
    其它层号按 ``innerN`` 处理。
    """
    plated = metallization is not False
    if hole:
        return THROUGH, plated
    if layer == 1:
        return TOP, plated
    if layer == 2:
        return BOTTOM, plated
    if layer is None:
        return UNKNOWN, plated
    if metallization:
        # 金属化的多层焊盘没有单独给 hole 字段时，按双面/通孔处理
        return THROUGH, plated
    return f"inner{layer}", plated


# ---------------------------------------------------------------------------
# pads.json
# ---------------------------------------------------------------------------

def parse_pads_json(data, source: str = "") -> PadTable:
    """解析 EDA PCB API 导出的焊盘 JSON（单位 mil，输出毫米）。

    结构：``items`` 给 designator/net/bbox，``details`` 给 x/y/rotation/pad/
    padNumber/layer/hole，两段用 ``primitiveId`` 一一对应。
    """
    warnings_list: list[str] = []
    table = PadTable(source=source or "pads.json")
    table.warnings = warnings_list

    payload = data
    if isinstance(payload, (bytes, bytearray)):
        payload = _ensure_text(payload)
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            warnings_list.append(f"焊盘 JSON 解析失败：{exc}")
            return table
    if not isinstance(payload, dict):
        warnings_list.append(f"焊盘 JSON 顶层不是对象，而是 {type(payload).__name__}")
        return table

    items = payload.get("items")
    details = payload.get("details")
    if not isinstance(items, list) or not items:
        warnings_list.append("焊盘 JSON 缺少 items 列表")
        return table
    if not isinstance(details, list):
        warnings_list.append("焊盘 JSON 缺少 details 列表")
        details = []
    if len(items) != len(details):
        warnings_list.append(
            f"items（{len(items)}）与 details（{len(details)}）数量不一致，按 primitiveId 合并"
        )

    detail_by_id: dict[str, dict] = {}
    for detail in details:
        if isinstance(detail, dict) and detail.get("primitiveId") is not None:
            detail_by_id[str(detail["primitiveId"])] = detail

    fallback_used = 0
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            warnings_list.append(f"items[{index}] 不是对象，已跳过")
            continue
        detail = None
        pid = item.get("primitiveId")
        if pid is not None:
            detail = detail_by_id.get(str(pid))
        if detail is None and index < len(details) and isinstance(details[index], dict):
            detail = details[index]
            fallback_used += 1
        if detail is None:
            warnings_list.append(f"items[{index}]（位号 {item.get('designator')}）找不到 details，已跳过")
            continue

        refdes = str(item.get("designator") or detail.get("designator") or "").strip()
        if not refdes:
            warnings_list.append(f"items[{index}] 缺少位号，已跳过")
            continue
        pin = detail.get("padNumber")
        pin = "" if pin is None else str(pin).strip()
        if not pin:
            warnings_list.append(f"{refdes} 有焊盘缺少引脚号，按空引脚保留")

        net = item.get("net")
        if net is None or str(net).strip() == "":
            net = detail.get("net")
        net = "" if net is None else str(net).strip()

        x_mil = _to_float(detail.get("x"))
        y_mil = _to_float(detail.get("y"))
        if x_mil is None or y_mil is None:
            warnings_list.append(f"{refdes}.{pin or '?'} 缺少坐标，已跳过")
            continue

        pad_spec = detail.get("pad")
        width = height = 0.0
        polygon: tuple[tuple[float, float], ...] = ()
        if isinstance(pad_spec, (list, tuple)) and pad_spec:
            shape = str(pad_spec[0]).upper()
            if shape == "POLYGON":
                # 点列形如 ["POLYGON", [x0, y0, "L", x1, y1, ...]]（单位 mil），
                # 也可能已拍平；两种都按数字对流式配对。
                raw = pad_spec[1] if len(pad_spec) == 2 and isinstance(pad_spec[1], (list, tuple)) else pad_spec[1:]
                coords: list[float] = []

                def _flatten(values) -> None:
                    for value in values:
                        if isinstance(value, (list, tuple)):
                            _flatten(value)
                        elif isinstance(value, (int, float)):
                            coords.append(float(value))

                _flatten(raw)
                points_mil = [
                    (coords[index], coords[index + 1]) for index in range(0, len(coords) - 1, 2)
                ]
                if points_mil:
                    polygon = tuple((x * MIL_TO_MM, y * MIL_TO_MM) for x, y in points_mil)
                    xs = [pt[0] for pt in points_mil]
                    ys = [pt[1] for pt in points_mil]
                    # w/h 保持 mil 口径，与其它形状一致（Pad 构造时统一乘 MIL_TO_MM）
                    width = max(xs) - min(xs)
                    height = max(ys) - min(ys)
            elif len(pad_spec) >= 3:
                width = _to_float(pad_spec[1]) or 0.0
                height = _to_float(pad_spec[2]) or 0.0
            elif len(pad_spec) == 2:
                width = height = _to_float(pad_spec[1]) or 0.0
        hole = detail.get("hole")
        hole_diameter = 0.0
        if isinstance(hole, (list, tuple)) and len(hole) >= 2:
            if str(hole[0]).upper() in ("ROUND", "CIRCLE"):
                hole_diameter = (_to_float(hole[1]) or 0.0) * MIL_TO_MM

        rotation = _to_float(detail.get("rotation")) or 0.0
        layer_value = _to_float(detail.get("layer"))
        layer = int(layer_value) if layer_value is not None else None
        side, plated = _side_from_layer(layer, hole, detail.get("metallization"))

        table.pads.append(
            Pad(
                net=net,
                refdes=refdes,
                pin=pin,
                x=x_mil * MIL_TO_MM,
                y=y_mil * MIL_TO_MM,
                w=width * MIL_TO_MM,
                h=height * MIL_TO_MM,
                rotation=rotation,
                side=side,
                plated=plated,
                source=table.source,
                hole_diameter=hole_diameter,
                polygon=polygon,
            )
        )

    if fallback_used:
        warnings_list.append(f"{fallback_used} 个焊盘缺少 primitiveId 对应关系，已按位置下标合并")

    empty_net = [f"{p.refdes}.{p.pin or '?'}" for p in table.pads if _is_unknown_net(p.net)]
    if empty_net:
        warnings_list.append(
            f"{len(empty_net)} 个焊盘没有网络名（NC/未连接）：{', '.join(empty_net)}"
        )
    if not table.pads:
        warnings_list.append("未解析出任何焊盘")
    return table


# ---------------------------------------------------------------------------
# PADS ASCII 网表
# ---------------------------------------------------------------------------

_PIN_SEPARATOR = "."


def _pin_from_token(token: str) -> Pin | None:
    """把 ``U3.A1B12`` 这类引脚 token 拆成（位号，引脚名）。"""
    token = token.strip()
    if not token or _PIN_SEPARATOR not in token:
        return None
    refdes, pin = token.split(_PIN_SEPARATOR, 1)
    refdes = refdes.strip()
    pin = pin.strip()
    if not refdes or not pin:
        return None
    return (refdes, pin)


def parse_pads_netlist(text: str, source: str = "") -> NetGraph:
    """解析 PADS ASCII 网表的 ``*SIGNAL*`` 段。

    ``*PART*`` 段只用于记录位号/封装，不参与网络划分，这里直接忽略；
    ``*END*`` 之后停止。同名的 ``*SIGNAL*`` 会做并集并写告警。
    """
    warnings_list: list[str] = []
    text = _ensure_text(text) if not isinstance(text, str) else text.lstrip("\ufeff")
    nets: dict[str, set[Pin]] = {}
    current: str | None = None

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("*SIGNAL*"):
            name = line[len("*SIGNAL*"):].strip()
            if not name:
                warnings_list.append(f"第 {line_no} 行 *SIGNAL* 没有网络名，已跳过")
                current = None
                continue
            if name in nets:
                warnings_list.append(f"网络 {name} 在网表里重复出现，已做并集")
            current = name
            nets.setdefault(name, set())
            continue
        if upper.startswith("*PART*"):
            # *PART* 段只记录位号/封装，不参与网络划分（current 置空后逐行忽略）
            current = None
            continue
        if upper.startswith("*END*"):
            current = None
            break
        if line.startswith("*"):
            # *REMARK* / *NET* 等段标记
            current = None
            continue
        if current is None:
            continue
        for token in line.split():
            pin = _pin_from_token(token)
            if pin is None:
                warnings_list.append(f"第 {line_no} 行引脚 token 无法解析：{token!r}（网络 {current}）")
                continue
            nets[current].add(pin)

    if not nets:
        warnings_list.append("PADS ASCII 网表里没有解析出任何 *SIGNAL* 网络")

    graph = NetGraph(
        nets={name: frozenset(pins) for name, pins in nets.items()},
        source=source or "pads-asc",
    )
    return _attach_warnings(graph, warnings_list)


# ---------------------------------------------------------------------------
# EDA 网表 JSON
# ---------------------------------------------------------------------------

def _unwrap_json(payload: dict, warnings_list: list[str]) -> dict:
    """解开 ``{steps, text}`` 这类导出包装，返回真正的网表 JSON 对象。"""
    seen = 0
    while isinstance(payload, dict) and seen < 3:
        seen += 1
        if "components" in payload or "nets" in payload:
            return payload
        inner = payload.get("text")
        if not isinstance(inner, str) or not inner.strip():
            return payload
        if "*SIGNAL*" in inner.upper():
            warnings_list.append("JSON 包装里的 text 实际是 PADS ASCII 网表，按 PADS 格式解析")
            return {"_pads_text": inner}
        try:
            parsed = json.loads(inner)
        except json.JSONDecodeError:
            warnings_list.append("JSON 包装里的 text 不是可解析的 JSON")
            return payload
        if not isinstance(parsed, dict):
            return payload
        payload = parsed
    return payload


def _pins_from_value(value) -> list[Pin]:
    """从 nets 条目的各种形态里抽引脚列表。"""
    pins: list[Pin] = []
    if isinstance(value, str):
        pin = _pin_from_token(value)
        if pin:
            pins.append(pin)
        return pins
    if isinstance(value, dict):
        if isinstance(value.get("pins"), (list, tuple)):
            for entry in value["pins"]:
                pins.extend(_pins_from_value(entry))
        elif value.get("refdes") is not None and value.get("pin") is not None:
            pins.append((str(value["refdes"]).strip(), str(value["pin"]).strip()))
        return pins
    if isinstance(value, (list, tuple, set, frozenset)):
        for entry in value:
            pins.extend(_pins_from_value(entry))
    return pins


def _nets_from_components(payload: dict) -> dict[str, set[Pin]]:
    """顶层没有 nets 时，用 components[*].pinInfoMap 还原网络。"""
    nets: dict[str, set[Pin]] = {}
    components = payload.get("components")
    if isinstance(components, dict):
        component_list = list(components.values())
    elif isinstance(components, list):
        component_list = components
    else:
        return nets
    for component in component_list:
        if not isinstance(component, dict):
            continue
        props = component.get("props") or {}
        refdes = str(props.get("Designator") or component.get("designator") or "").strip()
        if not refdes:
            continue
        pin_map = component.get("pinInfoMap") or component.get("pins") or {}
        if not isinstance(pin_map, dict):
            continue
        for key, info in pin_map.items():
            if not isinstance(info, dict):
                continue
            pin = str(info.get("number") or info.get("pin") or key).strip()
            net = str(info.get("net") or "").strip()
            if not net or not pin:
                continue
            nets.setdefault(net, set()).add((refdes, pin))
    return nets


def parse_sch_netlist_json(data, source: str = "") -> NetGraph:
    """解析 EDA 网表 JSON：优先用顶层 ``nets``，没有则回退到 components 引脚表。

    - ``nets`` 为空/缺失且 components 也还原不出网络时，返回空图并写告警
      （真实数据请优先用 ``parse_pads_netlist`` 解析 asc）。
    """
    warnings_list: list[str] = []
    src = source or "sch_netlist.json"

    payload = data
    if isinstance(payload, (bytes, bytearray)):
        payload = _ensure_text(payload)
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            warnings_list.append(f"网表 JSON 解析失败：{exc}")
            return _attach_warnings(NetGraph(nets={}, source=src), warnings_list)

    if not isinstance(payload, dict):
        warnings_list.append(f"网表 JSON 顶层不是对象，而是 {type(payload).__name__}")
        return _attach_warnings(NetGraph(nets={}, source=src), warnings_list)

    payload = _unwrap_json(payload, warnings_list)

    # 包装里的 text 其实是 PADS ASCII 的兜底路径
    if "_pads_text" in payload:
        graph = parse_pads_netlist(payload["_pads_text"], source=src)
        inner_warnings = list(getattr(graph, "warnings", []))
        return _attach_warnings(
            NetGraph(nets=graph.nets, source=graph.source), warnings_list + inner_warnings
        )

    nets: dict[str, set[Pin]] = {}
    raw_nets = payload.get("nets")
    if isinstance(raw_nets, dict):
        for name, value in raw_nets.items():
            net_name = str(name).strip()
            pins = _pins_from_value(value)
            if not net_name:
                warnings_list.append(f"网表 JSON 里有空网络名（跳过 {len(pins)} 个引脚）")
                continue
            if not pins:
                warnings_list.append(f"网表 JSON 里网络 {net_name} 没有引脚，已跳过")
                continue
            nets.setdefault(net_name, set()).update(pins)
    elif isinstance(raw_nets, list):
        for entry in raw_nets:
            if not isinstance(entry, dict):
                continue
            net_name = str(entry.get("name") or entry.get("net") or "").strip()
            pins = _pins_from_value(entry.get("pins") or entry)
            if not net_name or not pins:
                continue
            nets.setdefault(net_name, set()).update(pins)

    if not nets:
        nets = _nets_from_components(payload)
        if nets:
            warnings_list.append(
                f"顶层 nets 为空，已回退到 components.pinInfoMap 还原出 {len(nets)} 个网络"
            )

    if not nets:
        msg = "网表 JSON 里没有可用的 nets（nets 为空且 components 还原不出网络），返回空图"
        warnings_list.append(msg)
        return _attach_warnings(NetGraph(nets={}, source=src), warnings_list)

    graph = NetGraph(
        nets={name: frozenset(pins) for name, pins in nets.items()},
        source=src,
    )
    return _attach_warnings(graph, warnings_list)