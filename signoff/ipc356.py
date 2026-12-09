"""IPC-D-356A 网表解析：把 327 / 317 记录变成焊盘事实表（坐标统一为毫米）。

真实样本 `signoff/fixtures/ch224k/ipc356a.txt` 实测列位（1 基列号）：

    1-3     记录类型（327 / 317 / 378 / 389 / 999）
    4-19    网络名（左对齐，如 VDD、$1N1168、N/C）
    21-26   位号（6 列）
    27-32   引脚字段（带前导 '-'，如 "-2"、"-B4A9"；过孔记录只有一个 '-'）
    33-37   中点/钻孔标记（317 记录形如 D0236）
    38      镀层标记 P / N
    39-41   访问码（A00 / A01）
    42      X 标记
    43-49   X 坐标（符号位 + 6 位数字，单位 0.0001 inch）
    50      Y 标记
    51-57   Y 坐标（同上）
    58      X 尺寸标记
    59-62   X 尺寸（4 位，单位 0.0001 inch）
    63      Y 尺寸标记
    64-67   Y 尺寸（4 位）
    68      R 标记
    69-71   旋转角（3 位，度）
    72      分隔空格
    73-74   S + 面标记（0 未标注 / 1 top / 2 bottom / 3 双面，样本中过孔为 3）

注意：真实样本相对 IPC-D-356A 规范文本整体右移（规范里位号 20-25、引脚 26-29、
X 从 36 起），所以这里以真实样本为准做按列位主解析，并提供整行正则兜底；
兜底路径同样产出毫米坐标，行首多一个空格等 ±1 列漂移都能吃下。

坐标单位固定按 0.0001 inch 处理：mm = 原始值 * 0.0001 * 25.4；
若文件头 `P  UNITS` 声明的不是 0（0.0001 inch），写一条 warning 提示可能有偏差。
"""
from __future__ import annotations

import math
import re
from dataclasses import replace

from signoff.models import BOTTOM, THROUGH, TOP, UNKNOWN, Pad, PadTable

# 0.0001 inch -> mm
UNIT_TO_MM = 0.0001 * 25.4
DEFAULT_MM_PER_UNIT = UNIT_TO_MM

# 各版本导出设置见过的坐标单位（mm/原始单位）：0.0001in、0.001in、1um、10um
UNIT_CANDIDATES = (UNIT_TO_MM, 0.001 * 25.4, 0.001, 0.01)

PAD_RECORD_TYPES = ("327", "317")
PATH_RECORD_TYPES = ("378",)  # 导体路径，不是焊盘
EDGE_RECORD_TYPES = ("389",)  # 板框，不是焊盘
CONTINUATION_TYPES = ("078", "089")  # 上两类记录的续行

# 面标记：0 未标注；1 主面（top）；2 次面（bottom）；3 双面（过孔/通孔）
SIDE_BY_MARKER = {"1": TOP, "2": BOTTOM, "3": THROUGH}

# 记录总宽（含尾部面标记）实测 74 列；短行用空格补齐后按列位切
_RECORD_WIDTH = 74

_UNITS_RE = re.compile(r"^P\s+UNITS\s+(?P<mode>\S+)\s*(?P<value>\S*)", re.IGNORECASE)

# 列位校验失败时的整行兜底：不依赖绝对列位，只依赖字段之间的标记字符
_FLEX_RE = re.compile(
    r"^\s*(?P<rtype>3\d{2})"
    r"(?P<net>.{1,16}?)\s{2,}"
    r"(?P<refdes>\S{1,8})\s+"
    r"(?P<pin>-\S*)\s*"
    r"(?P<mid>D\s*\d{3,5})?"
    r"(?P<plating>[PN])"
    r"(?P<access>[A-Z]\d{2})"
    r"X(?P<x>[ +-]?\d{6})"
    r"Y(?P<y>[ +-]?\d{6})"
    r"(?:X(?P<w>[ +-]?\d{4}))?"
    r"(?:Y(?P<h>[ +-]?\d{4}))?"
    r"(?:R(?P<rotation>[ +-]?\d{1,3}))?"
    r"\s*S(?P<side>\d)",
    re.IGNORECASE,
)


def _to_int(raw: str | None) -> int | None:
    """把记数字段转 int；空白/只有符号返回 None。"""
    if raw is None:
        return None
    s = raw.replace(" ", "").replace("\t", "")
    if not s or s in {"+", "-"}:
        return None
    try:
        return int(s)
    except ValueError:
        return None


def _normalize_pin(raw: str) -> str:
    """IPC 记录里引脚带前导 '-'（如 "-2"、"-B4A9"），去掉后得到真实引脚名。"""
    pin = (raw or "").strip()
    if pin.startswith("-"):
        pin = pin[1:]
    return pin.strip()


def _fixed_fields(line: str) -> dict[str, str]:
    """按真实样本列位切分一条 3xx 记录，返回尚未解释的原始字段。"""
    padded = line.ljust(_RECORD_WIDTH)
    return {
        "rtype": padded[0:3],
        "net": padded[3:19],
        "refdes": padded[20:26],
        "pin": padded[26:32],
        "mid": padded[32:37],
        "plating": padded[37:38],
        "access": padded[38:41],
        "x_mark": padded[41:42],
        "x": padded[42:49],
        "y_mark": padded[49:50],
        "y": padded[50:57],
        "w_mark": padded[57:58],
        "w": padded[58:62],
        "h_mark": padded[62:63],
        "h": padded[63:67],
        "r_mark": padded[67:68],
        "rotation": padded[68:71],
        "s_mark": padded[72:73],
        "side": padded[73:74],
    }


def _fixed_valid(fields: dict[str, str]) -> bool:
    """列位解析结果是否像一条完整记录（防止列位漂移后静默解析出垃圾）。"""
    if fields.get("rtype", "") not in PAD_RECORD_TYPES:
        return False
    # 正则兜底得到的字段没有独立标记键，缺省视为已匹配
    if fields.get("x_mark", "X") != "X" or fields.get("y_mark", "Y") != "Y":
        return False
    if _to_int(fields.get("x")) is None or _to_int(fields.get("y")) is None:
        return False
    if not (fields.get("refdes") or "").strip():
        return False
    if fields.get("s_mark", "S") != "S":
        return False
    return True


def _flex_fields(line: str) -> dict[str, str] | None:
    """正则兜底：返回与 _fixed_fields 同键的原始字段（缺失键为空串）。"""
    m = _FLEX_RE.match(line)
    if not m:
        return None
    groups = m.groupdict()
    return {
        "rtype": groups.get("rtype") or "",
        "net": groups.get("net") or "",
        "refdes": groups.get("refdes") or "",
        "pin": groups.get("pin") or "",
        "mid": groups.get("mid") or "",
        "plating": groups.get("plating") or "",
        "access": groups.get("access") or "",
        "x": groups.get("x") or "",
        "y": groups.get("y") or "",
        "w": groups.get("w") or "",
        "h": groups.get("h") or "",
        "rotation": groups.get("rotation") or "",
        "side": groups.get("side") or "",
    }


def _make_pad(fields: dict[str, str], source: str, line_no: int, warnings: list[str]) -> Pad | None:
    """把一条记录的原始字段解释成 Pad；无法解释时写 warning 并返回 None。"""
    refdes = fields["refdes"].strip()
    pin = _normalize_pin(fields["pin"])
    net = fields["net"].strip()
    x = _to_int(fields["x"])
    y = _to_int(fields["y"])
    if not refdes:
        warnings.append(f"第 {line_no} 行缺少位号，已跳过")
        return None
    if x is None or y is None:
        warnings.append(f"第 {line_no} 行坐标缺失，已跳过：{refdes}.{pin or '?'}")
        return None
    if not pin and refdes.upper() != "VIA":
        warnings.append(f"第 {line_no} 行引脚号为空（位号 {refdes}），按空引脚保留")

    plating = (fields["plating"] or "").strip().upper()
    if not plating:
        warnings.append(f"第 {line_no} 行未标注镀层，按镀通孔处理：{refdes}.{pin or '?'}")
    plated = plating != "N"

    rotation = _to_int(fields["rotation"])
    rotation_deg = float(rotation) if rotation is not None else 0.0

    size_x = _to_int(fields["w"])
    size_y = _to_int(fields["h"])

    marker = (fields["side"] or "").strip()
    side = SIDE_BY_MARKER.get(marker, UNKNOWN)
    # S0 在规范里就是「未标注」，不要为它刷告警；其它未知值才提示
    if marker and marker != "0" and marker not in SIDE_BY_MARKER:
        warnings.append(f"第 {line_no} 行面标记 S{marker} 未知，按 unknown 处理")

    return Pad(
        net=net,
        refdes=refdes,
        pin=pin,
        x=x * UNIT_TO_MM,
        y=y * UNIT_TO_MM,
        w=(size_x or 0) * UNIT_TO_MM,
        h=(size_y or 0) * UNIT_TO_MM,
        rotation=rotation_deg,
        side=side,
        plated=plated,
        source=source,
    )


def parse_ipc356(text: str, source: str = "") -> PadTable:
    """解析 IPC-D-356A 文本，只取 327 / 317 焊盘记录。

    - 327：带网络的焊盘记录（含 SMD 焊盘、部分通孔焊盘）。
    - 317：无网络测试点记录（样本里是通孔焊盘与过孔）。
    - C / P 开头的注释行跳过；378 / 389 记录（导体路径、板框）跳过并写 warning。
    - 网络名原样保留（`$1N1168`、`N/C` 都不改写）。
    - 过孔记录位号写成 VIA1、VIA2……（原始文件里都是 VIA、引脚为空），
      保证 Pad 的（位号，引脚）键不冲突；同一批 Pad 也会挂到
      ``table.vias`` 上，方便只统计过孔。这些过孔不参与位号-引脚比对。
    - 面字段（末列 S0/S1/S2/S3）按 IPC-D-356A 规范解析，但嘉立创导出的该字段
      在真实样本里 45 条 SMD 焊盘全是 S2，与 pads.json 的 layer=1（top）矛盾，
      因此额外写一条「面标记可疑」告警，板面最终以 pads.json 的 layer 为准
      （reconcile 由 package.py 负责）。
    """
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8-sig", errors="replace")
    text = text.lstrip("\ufeff")

    table = PadTable(source=source or "ipc356a")
    warnings = table.warnings
    if not text or not text.strip():
        warnings.append("IPC-356A 文本为空")
        return table

    path_records = 0
    edge_records = 0
    via_pads: list[Pad] = []
    via_index = 0
    smd_sides: set[str] = set()
    unknown_records: dict[str, int] = {}
    units_checked = False

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped:
            continue
        head = stripped[:1]
        # 文件头：C 注释、P 参数行（用 strip 后的首字符判断，避免行首空格影响）
        if not head.isdigit():
            if head.upper() in {"C", "P"}:
                if not units_checked:
                    m = _UNITS_RE.match(line)
                    if m:
                        units_checked = True
                        mode = (m.group("mode") or "").upper()
                        value = (m.group("value") or "").strip()
                        if mode == "CUST" and value not in {"0", ""}:
                            warnings.append(
                                f"文件头 P UNITS {mode} {value} 不是 0（0.0001 inch），坐标按 0.0001 inch 解析可能有偏差"
                            )
            continue

        rtype = line[:3]
        if rtype == "999":
            break
        if rtype in CONTINUATION_TYPES:
            # 续行已在 378 / 389 记录里整体跳过，这里只计数，不单独记一条
            continue
        if rtype in PATH_RECORD_TYPES:
            path_records += 1
            continue
        if rtype in EDGE_RECORD_TYPES:
            edge_records += 1
            continue
        if rtype not in PAD_RECORD_TYPES:
            # 列位漂移时行首可能多出空格，类型字段读不出来；先试正则兜底
            flex = _flex_fields(line)
            if flex is not None and _fixed_valid(flex):
                warnings.append(f"第 {line_no} 行列位校验失败，已用正则兜底解析")
                fields = flex
            else:
                unknown_records[rtype] = unknown_records.get(rtype, 0) + 1
                continue
        else:
            fields = _fixed_fields(line)
            if not _fixed_valid(fields):
                flex = _flex_fields(line)
                if flex is None or not _fixed_valid(flex):
                    warnings.append(f"第 {line_no} 行无法按 IPC-356A 列位解析，已跳过")
                    continue
                warnings.append(f"第 {line_no} 行列位校验失败，已用正则兜底解析")
                fields = flex

        pad = _make_pad(fields, table.source, line_no, warnings)
        if pad is None:
            continue
        if pad.refdes.upper() == "VIA":
            # 过孔原始记录位号都是 VIA、引脚为空，改成 VIA1/ VIA2... 保证键唯一
            via_index += 1
            pad = replace(pad, refdes=f"VIA{via_index}")
            via_pads.append(pad)
        elif fields["rtype"] == "327":
            smd_sides.add((fields["side"] or "").strip())
        table.pads.append(pad)

    # vias 是 PadTable 上的扩展字段（models.py 由 lead 补；未补时 setattr 也能挂住）
    table.vias = via_pads

    if path_records:
        warnings.append(f"跳过 {path_records} 条 378 导体路径记录（非焊盘）")
    if edge_records:
        warnings.append(f"跳过 {edge_records} 条 389 板框记录（非焊盘）")
    if via_pads:
        warnings.append(
            f"共 {len(via_pads)} 条 317 过孔记录（原件位号 VIA、无引脚号，已改名为 VIA1..VIA{len(via_pads)}），"
            "只参与网络统计，不参与位号-引脚比对"
        )
    # 面标记可信度检查：真实样本 45 条 327 记录全是 S2，与 pads.json 的 layer=1(top) 冲突
    if len(smd_sides) == 1:
        marker = next(iter(smd_sides))
        warnings.append(
            f"327 焊盘记录的面标记全部为 S{marker}，该字段不可作为板面依据"
            "（真实样本与 pads.json 的 layer=1/top 矛盾），板面请以 pads.json 的 layer 为准"
        )
    elif len(smd_sides) > 1:
        warnings.append(f"327 焊盘记录面标记不一致（S{', S'.join(sorted(smd_sides))}），面信息请以焊盘层数据为准")
    for rtype, count in sorted(unknown_records.items()):
        warnings.append(f"跳过 {count} 条未知记录类型 {rtype}")
    if not table.pads:
        warnings.append("未解析出任何 327 / 317 焊盘记录")
    return table


def detect_units(table: PadTable, reference: PadTable) -> float | None:
    """用参考焊盘（pads.json，单位一定是毫米）的坐标范围反推 IPC 文件的坐标单位。

    嘉立创EDA 专业版的 IPC-356 导出单位随设置变化：CH224K 样本是 0.0001 inch，
    而智能家居 / MP4573 两块真实板上导出的是 0.001 mm —— 不修正的话整板焊盘会错位
    一个固定比例，所有坐标核对与 artwork 采样都会假报。
    """
    # 只拿"与 pads.json 同 (位号, 引脚) 的焊盘"比跨度：过孔/测试点没有参考焊盘，
    # 把它们算进来会把跨度放大，单位就被反推成更小的值（RGY 灯板 2.54 倍错位即此原因）。
    ref_by_key = {(pad.refdes, pad.pin): pad for pad in reference.pads if pad.pin}
    matched = [
        (pad, ref_by_key[pad.key])
        for pad in table.pads
        if pad.pin and pad.key in ref_by_key
    ]
    if len(matched) < 2:
        return None
    wants: list[float] = []
    for axis in ("x", "y"):
        ipc_vals = [getattr(pad, axis) for pad, _ in matched]
        ref_vals = [getattr(ref, axis) for _, ref in matched]
        span_ipc = max(ipc_vals) - min(ipc_vals)
        span_ref = max(ref_vals) - min(ref_vals)
        if span_ipc <= 0 or span_ref <= 0:
            continue
        # 当前坐标是按 DEFAULT_MM_PER_UNIT 算出来的，先还原成原始单位值
        raw_span = span_ipc / DEFAULT_MM_PER_UNIT
        wants.append(span_ref / raw_span)  # 期望的 mm/原始单位
    if not wants:
        return None
    want = sum(wants) / len(wants)
    best = min(UNIT_CANDIDATES, key=lambda c: abs(math.log(c / want)))
    if abs(math.log(best / want)) < math.log(1.5):
        return best
    return None


def rescale_table(table: PadTable, factor: float) -> PadTable:
    """把按默认单位解析出来的坐标整体缩放到真实单位（factor = 目标/当前）。"""
    if abs(factor - 1.0) < 1e-12:
        return table
    scaled = [
        replace(pad, x=pad.x * factor, y=pad.y * factor, w=pad.w * factor, h=pad.h * factor)
        for pad in table.pads
    ]
    vias = [
        replace(pad, x=pad.x * factor, y=pad.y * factor, w=pad.w * factor, h=pad.h * factor)
        for pad in (getattr(table, "vias", []) or [])
    ]
    return PadTable(pads=scaled, source=table.source, warnings=list(table.warnings), vias=vias)


def canonicalize_pins(
    table: PadTable, reference: PadTable, tol: float = 0.02
) -> tuple[PadTable, dict[str, str]]:
    """把 IPC 的引脚名对齐到参考焊盘表（pads.json）的命名。

    不同导出器对同一物理焊盘可能给出不同引脚名：真实样本里 IPC 的 U3.T1 / U3.T2
    与 pads.json 的 U3.B1A12 / U3.A1B12 坐标完全相同，属于「同一焊盘的导出别名」。
    这里按同 refdes、坐标差 < ``tol``（毫米）匹配，把 IPC 的引脚名换成参考表的引脚名，
    返回（对齐后的新 PadTable，别名映射）。

    别名映射的键和值都是完整引脚标识，例如 ``{"U3.T1": "U3.B1A12"}``，
    方便直接写进报告证据；同一个目标引脚只允许被别名一次，出现歧义时保留原样并写告警。

    过孔（VIA*）只在 IPC 里出现、没有原理图对应引脚，直接放进图里会被误报成
    「多脚」，所以对齐后的表不包含过孔（仍可通过 ``table.vias`` / ``alias_table.vias`` 取）。

    面信息也在这里落地 lead 的口径：IPC 的面字段不可信，对齐成功时 side 直接取
    参考表（pads.json layer 派生）的值，使对齐后的 IPC 表与 pads.json 面一致。
    """
    out = PadTable(source=table.source, warnings=list(table.warnings))
    reference_by_key = reference.by_pin()
    reference_by_refdes: dict[str, list[Pad]] = {}
    for pad in reference.pads:
        reference_by_refdes.setdefault(pad.refdes, []).append(pad)

    via_keys = {pad.key for pad in getattr(table, "vias", []) or []}
    # 先占住所有同名引脚，别名只允许落到参考表里「没被同名命中」的引脚上
    used: set[tuple[str, str]] = {
        pad.key for pad in table.pads if pad.key in reference_by_key
    }

    aliases: dict[str, str] = {}
    dropped_vias = 0
    for pad in table.pads:
        if pad.key in via_keys or (not pad.pin and pad.refdes.upper().startswith("VIA")):
            dropped_vias += 1
            continue
        if pad.key in reference_by_key:
            # 面以参考焊盘（pads.json 的 layer）为准
            out.pads.append(replace(pad, side=reference_by_key[pad.key].side))
            continue

        candidates = [
            ref_pad
            for ref_pad in reference_by_refdes.get(pad.refdes, [])
            if math.hypot(ref_pad.x - pad.x, ref_pad.y - pad.y) <= tol
            and ref_pad.key not in used
        ]
        if len(candidates) > 1:
            candidates.sort(
                key=lambda ref_pad: (
                    math.hypot(ref_pad.x - pad.x, ref_pad.y - pad.y),
                    ref_pad.pin,
                )
            )
            first, second = candidates[0], candidates[1]
            if abs(
                math.hypot(first.x - pad.x, first.y - pad.y)
                - math.hypot(second.x - pad.x, second.y - pad.y)
            ) <= 1e-9:
                out.warnings.append(
                    f"{pad.refdes}.{pad.pin} 有多个坐标重合的候选引脚（{first.pin}/{second.pin}），无法确定别名，保留原名"
                )
                candidates = []
            else:
                candidates = [first]

        if len(candidates) == 1:
            target = candidates[0]
            aliases[f"{pad.refdes}.{pad.pin}"] = f"{target.refdes}.{target.pin}"
            out.pads.append(replace(pad, pin=target.pin, side=target.side))
            used.add(target.key)
        else:
            out.pads.append(pad)

    if dropped_vias:
        out.warnings.append(
            f"引脚对齐时排除了 {dropped_vias} 个过孔（无原理图对应引脚），过孔仍保留在 vias 列表"
        )
    out.vias = list(getattr(table, "vias", []) or [])
    return out, aliases