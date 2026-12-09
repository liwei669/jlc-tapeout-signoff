"""生产文件解析：贴片坐标（CPL）与 BOM。

两个入口都是纯函数，只吃已经解码好的 ``str``（真实样本 cpl.csv / bom.csv 是
UTF-16LE 带 BOM，编码识别与解码由调用方 package.py 统一负责，这里不做文件 IO）。

- ``parse_cpl_csv``：读 Designator / Footprint / Mid X / Mid Y / Rotation / Layer 等列，
  坐标去掉 ``mm`` 后缀转 float（单位毫米，与 models.Placement 的约定一致），
  Layer 的 T -> top、B -> bottom。
- ``parse_bom_csv``：Designator 字段可能是逗号合并的多个位号（如 ``R2,R3,R4,R5,R6``），
  拆成 tuple；Quantity / Comment / Footprint / Supplier Part 分别落到
  quantity / value / package / lcsc。

分隔符同时支持制表符、逗号和分号（真实样本是制表符分隔），按表头自动识别。
"""
from __future__ import annotations

import csv
import io
import re

from signoff.models import BOTTOM, TOP, UNKNOWN, BomLine, BomTable, Placement, PlacementTable

_MIL_TO_MM = 0.0254

# 表头归一化：去空白、去引号、转小写，多个空格压成一个
_HEADER_CLEAN_RE = re.compile(r"\s+")


def _ensure_str(text, func_name: str) -> str:
    if isinstance(text, (bytes, bytearray)):
        raise TypeError(
            f"{func_name} 只接受已解码的 str；样本文件是 UTF-16LE（带 BOM），"
            "请调用方先按 BOM 识别编码解码"
        )
    return str(text).lstrip("\ufeff")


def _norm_header(name: str) -> str:
    cleaned = _HEADER_CLEAN_RE.sub(" ", str(name or "").strip().strip('"').strip())
    return cleaned.lower()


def _count_outside_quotes(line: str, delimiter: str) -> int:
    count = 0
    in_quotes = False
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        elif char == delimiter and not in_quotes:
            count += 1
    return count


def _detect_delimiter(header: str) -> str:
    """按表头中「引号外」出现次数挑分隔符。"""
    counts = {delimiter: _count_outside_quotes(header, delimiter) for delimiter in ("\t", ",", ";")}
    best = max(counts, key=lambda delimiter: counts[delimiter])
    return best if counts[best] > 0 else ","


def _read_rows(text: str) -> tuple[list[str], list[list[str]], list[str], str]:
    """返回（归一化表头，数据行，告警，分隔符）。"""
    warnings: list[str] = []
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return [], [], ["文件内容为空"], ","
    delimiter = _detect_delimiter(lines[0])
    reader = csv.reader(
        io.StringIO("\n".join(lines)),
        delimiter=delimiter,
        quotechar='"',
        skipinitialspace=True,
    )
    rows = [row for row in reader]
    if not rows:
        return [], [], ["文件内容为空"], delimiter
    header = [_norm_header(cell) for cell in rows[0]]
    duplicates = {name for name in header if header.count(name) > 1}
    for name in sorted(duplicates):
        warnings.append(f"表头列名重复：{name}")
    return header, rows[1:], warnings, delimiter


def _column_index(header: list[str], *candidates: str) -> int | None:
    for candidate in candidates:
        normalized = _norm_header(candidate)
        if normalized in header:
            return header.index(normalized)
    return None


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return str(row[index]).strip()


def _parse_length(value: str, field: str, refdes: str, warnings: list[str]) -> float | None:
    """解析带 mm 后缀的长度（毫米）；mil/inch 也顺手认，其它非法值写告警。"""
    text = (value or "").strip().strip('"').strip()
    if not text:
        return None
    lowered = text.lower()
    scale = 1.0
    if lowered.endswith("mm"):
        text = text[:-2]
    elif lowered.endswith("mil"):
        text = text[:-3]
        scale = _MIL_TO_MM
    elif lowered.endswith("in"):
        text = text[:-2]
        scale = 25.4
    text = text.strip()
    try:
        return float(text) * scale
    except ValueError:
        warnings.append(f"{refdes} 的 {field} 数值无法解析：{value!r}")
        return None


def _parse_rotation(value: str, refdes: str, warnings: list[str]) -> float:
    text = (value or "").strip().strip('"').strip()
    if not text:
        warnings.append(f"{refdes} 缺少 Rotation，按 0 处理")
        return 0.0
    text = re.sub(r"(deg|°)$", "", text, flags=re.IGNORECASE).strip()
    try:
        return float(text)
    except ValueError:
        warnings.append(f"{refdes} 的 Rotation 无法解析：{value!r}，按 0 处理")
        return 0.0


def _parse_side(value: str, refdes: str, warnings: list[str]) -> str:
    text = (value or "").strip().strip('"').strip().upper()
    if text in {"T", "TOP", "1"}:
        return TOP
    if text in {"B", "BOTTOM", "2"}:
        return BOTTOM
    if text:
        warnings.append(f"{refdes} 的 Layer 字段无法识别：{value!r}，按 unknown 处理")
    else:
        warnings.append(f"{refdes} 缺少 Layer 字段，按 unknown 处理")
    return UNKNOWN


def _parse_int(value: str) -> int | None:
    text = (value or "").strip().strip('"')
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def parse_cpl_csv(text: str, source: str = "") -> PlacementTable:
    """解析贴片坐标文件（CPL），返回毫米单位的 PlacementTable。"""
    text = _ensure_str(text, "parse_cpl_csv")
    table = PlacementTable(source=source or "cpl.csv")
    header, rows, warnings, delimiter = _read_rows(text)
    table.warnings.extend(warnings)
    if not header:
        return table

    designator_idx = _column_index(header, "designator", "refdes", "reference designator", "reference")
    mid_x_idx = _column_index(header, "mid x", "midx", "center x", "centre x")
    mid_y_idx = _column_index(header, "mid y", "midy", "center y", "centre y")
    ref_x_idx = _column_index(header, "ref x", "refx")
    ref_y_idx = _column_index(header, "ref y", "refy")
    rotation_idx = _column_index(header, "rotation", "rot", "angle")
    layer_idx = _column_index(header, "layer", "side", "tb")
    footprint_idx = _column_index(header, "footprint", "package", "pattern")

    if designator_idx is None:
        table.warnings.append("CPL 表头缺少 Designator 列")
        return table
    if mid_x_idx is None and ref_x_idx is None:
        table.warnings.append("CPL 表头缺少 Mid X / Ref X 列")
        return table
    if mid_y_idx is None and ref_y_idx is None:
        table.warnings.append("CPL 表头缺少 Mid Y / Ref Y 列")
        return table

    fallback_rows = 0
    for row_number, row in enumerate(rows, start=2):
        if not any(str(cell).strip() for cell in row):
            continue
        refdes = _cell(row, designator_idx)
        if not refdes:
            table.warnings.append(f"CPL 第 {row_number} 行缺少 Designator，已跳过")
            continue

        x = _parse_length(_cell(row, mid_x_idx), "Mid X", refdes, table.warnings)
        y = _parse_length(_cell(row, mid_y_idx), "Mid Y", refdes, table.warnings)
        if x is None and ref_x_idx is not None:
            x = _parse_length(_cell(row, ref_x_idx), "Ref X", refdes, table.warnings)
            fallback_rows += 1
        if y is None and ref_y_idx is not None:
            y = _parse_length(_cell(row, ref_y_idx), "Ref Y", refdes, table.warnings)
        if x is None or y is None:
            table.warnings.append(f"CPL 第 {row_number} 行（{refdes}）坐标缺失，已跳过")
            continue

        rotation = _parse_rotation(_cell(row, rotation_idx), refdes, table.warnings)
        side = _parse_side(_cell(row, layer_idx), refdes, table.warnings)
        package = _cell(row, footprint_idx)

        table.placements.append(
            Placement(
                refdes=refdes,
                x=x,
                y=y,
                rotation=rotation,
                side=side,
                package=package,
                raw=delimiter.join(row),
            )
        )

    if fallback_rows:
        table.warnings.append(f"{fallback_rows} 行缺少 Mid X/Y，已改用 Ref X/Y")
    if not table.placements:
        table.warnings.append("CPL 未解析出任何贴片行")
    return table


_DESIGNATOR_SPLIT_RE = re.compile(r"[,;]")


def parse_bom_csv(text: str, source: str = "") -> BomTable:
    """解析 BOM，Designator 合并单元格按逗号拆成多个位号。"""
    text = _ensure_str(text, "parse_bom_csv")
    table = BomTable(source=source or "bom.csv")
    header, rows, warnings, _delimiter = _read_rows(text)
    table.warnings.extend(warnings)
    if not header:
        return table

    designator_idx = _column_index(header, "designator", "refdes", "reference designator", "reference")
    quantity_idx = _column_index(header, "quantity", "qty")
    comment_idx = _column_index(header, "comment", "description")
    value_idx = _column_index(header, "value")
    footprint_idx = _column_index(header, "footprint", "package", "pattern")
    supplier_part_idx = _column_index(header, "supplier part", "lcsc", "lcsc part", "supplier part number")

    if designator_idx is None:
        table.warnings.append("BOM 表头缺少 Designator 列")
        return table

    for row_number, row in enumerate(rows, start=2):
        if not any(str(cell).strip() for cell in row):
            continue
        raw_designators = _cell(row, designator_idx)
        if not raw_designators:
            table.warnings.append(f"BOM 第 {row_number} 行缺少 Designator，已跳过")
            continue
        refdes = tuple(
            part.strip().strip('"')
            for part in _DESIGNATOR_SPLIT_RE.split(raw_designators)
            if part.strip().strip('"')
        )
        if not refdes:
            table.warnings.append(f"BOM 第 {row_number} 行 Designator 为空，已跳过")
            continue

        comment = _cell(row, comment_idx)
        value = comment or _cell(row, value_idx)
        quantity = _parse_int(_cell(row, quantity_idx))
        if quantity is None:
            quantity = len(refdes)
            table.warnings.append(f"BOM 第 {row_number} 行缺少 Quantity，按位号数量 {quantity} 处理")
        elif quantity != len(refdes):
            table.warnings.append(
                f"BOM 第 {row_number} 行 Quantity={quantity} 与位号数量 {len(refdes)} 不一致"
            )

        table.lines.append(
            BomLine(
                refdes=refdes,
                value=value,
                package=_cell(row, footprint_idx),
                lcsc=_cell(row, supplier_part_idx),
                quantity=quantity,
            )
        )

    if not table.lines:
        table.warnings.append("BOM 未解析出任何行")
    return table