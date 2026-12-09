"""器件与焊盘的“角色”分类：先判断它是什么，再决定要不要检查。

为什么需要这一层：真实开源板上大量误报不是阈值问题，而是“用同一套规则检查了不同性质的对象”。
安装孔/结构孔本来就没有可焊接焊盘，选贴件（addIntoBom=false）本来就不该进 BOM，
测试点不是电气引脚。把它们按同一套规则检查，必然刷出成片假 error。

分类只做保守判断：拿不准时归到 UNKNOWN，按“不检查、只记录”处理，不硬判缺陷。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 封装名里出现这些片段 → 机械/结构件（安装孔、定位孔、基准点、屏蔽罩框）
MECHANICAL_FOOTPRINT_PATTERNS = (
    r"mount",          # MountingHole
    r"npth",           # 非金属化孔
    r"hole",           # *Hole*
    r"^mh",            # MH1 …
    r"^bd\d",          # 立创封装 SMD_BD4.4-L4.4-D2.8（结构孔）
    r"smd_bd",
    r"struct",         # 结构件
    r"fiducial",       # 光学基准点
    r"^fid",
)
_MECHANICAL_RE = re.compile("|".join(MECHANICAL_FOOTPRINT_PATTERNS), re.I)

# 测试点/测量点的位号习惯
_TESTPOINT_REFDES = re.compile(r"^(tp|mt|test)\d{0,3}$", re.I)
# 安装孔位号习惯（M1、MH1、H1、FH1）
_MOUNT_REFDES = re.compile(r"^(m|mh|fh|h)\d{1,3}$", re.I)

ELECTRICAL = "electrical"      # 需要装配的电气件：全套检查
DNP = "dnp"                    # addIntoBom=false：选贴/不贴；不查 BOM，焊盘仍查（铜是真实存在的）
TESTPOINT = "testpoint"        # 测试点：不查 BOM
MECHANICAL = "mechanical"      # 安装孔/结构孔/基准点：不查 BOM、不查焊盘完整性
UNKNOWN_ROLE = "unknown"       # 拿不准：只记录，不判缺陷

ROLE_LABELS = {
    ELECTRICAL: "电气件",
    DNP: "不贴/选贴件",
    TESTPOINT: "测试点",
    MECHANICAL: "结构件/安装孔",
    UNKNOWN_ROLE: "未分类",
}


@dataclass(frozen=True)
class DeviceRole:
    refdes: str
    role: str
    footprint: str = ""
    add_into_bom: bool = True
    reason: str = ""

    @property
    def in_bom(self) -> bool:
        """是否应该出现在 BOM 里。"""
        if not self.add_into_bom:
            return False
        # UNKNOWN = 身份信息不足：只记录，不参与 BOM 判定
        return self.role not in (MECHANICAL, TESTPOINT, UNKNOWN_ROLE)

    @property
    def checks_pad_completeness(self) -> bool:
        """是否应该检查“焊盘有没有对应的 Gerber 闪光”。

        结构孔的铜环不是可焊焊盘，逐焊盘找闪光必然误报。
        """
        # 结构孔与身份不足（UNKNOWN）都不逐焊盘判缺陷
        return self.role not in (MECHANICAL, UNKNOWN_ROLE)

    def as_dict(self) -> dict:
        return {
            "refdes": self.refdes,
            "role": self.role,
            "role_label": ROLE_LABELS.get(self.role, self.role),
            "footprint": self.footprint,
            "add_into_bom": self.add_into_bom,
            "reason": self.reason,
        }


def _pad_numbers(pads) -> list[str]:
    """取出焊盘号列表。兼容三种形态：Pad 对象、{padNumber} 字典、(refdes, pin) 元组。"""
    out = []
    for pad in pads or ():
        if isinstance(pad, dict):
            pin = pad.get("padNumber")
        elif isinstance(pad, (tuple, list)):
            pin = pad[1] if len(pad) >= 2 else None
        else:
            pin = getattr(pad, "pin", None)
        out.append(str(pin or "").strip())
    return out


def classify_device(
    refdes: str,
    footprint: str = "",
    add_into_bom: bool = True,
    pads=(),
) -> DeviceRole:
    """判定一个器件的角色。判定顺序：不贴件 → 结构件 → 测试点 → 电气件。"""
    refdes = (refdes or "").strip()
    footprint = (footprint or "").strip()
    numbers = [n for n in _pad_numbers(pads)]
    has_numbers = any(numbers)
    empty_count = sum(1 for n in numbers if not n)

    if not add_into_bom:
        return DeviceRole(refdes, DNP, footprint, False, "addIntoBom=false（选贴/不贴）")

    if footprint and _MECHANICAL_RE.search(footprint):
        return DeviceRole(refdes, MECHANICAL, footprint, add_into_bom, f"封装名像结构件：{footprint}")

    # 测试点优先：TP/MT 位号即使有多个焊盘也不是结构件
    if _TESTPOINT_REFDES.match(refdes) and not has_numbers:
        return DeviceRole(refdes, TESTPOINT, footprint, add_into_bom, "位号像测试点且无焊盘号")

    # 多个焊盘但全部没有焊盘号：可能是结构孔，也可能是模块封装（如 68 脚植球模块）。
    # 只有封装名给出机构证据时才判 MECHANICAL，否则按"身份信息不足"处理：
    # 不逐焊盘判缺陷，也不当成结构件放过。
    if len(numbers) >= 2 and not has_numbers:
        return DeviceRole(
            refdes,
            UNKNOWN_ROLE,
            footprint,
            add_into_bom,
            f"{len(numbers)} 个焊盘都没有焊盘号（身份信息不足，无法逐脚核对）",
        )

    if empty_count and not has_numbers and len(numbers) == 1:
        # 单焊盘且无焊盘号：可能是测试焊盘，也可能导出缺字段；不判缺陷，只记录
        return DeviceRole(refdes, UNKNOWN_ROLE, footprint, add_into_bom, "单焊盘且焊盘号为空")

    if _MOUNT_REFDES.match(refdes) and not has_numbers:
        return DeviceRole(refdes, MECHANICAL, footprint, add_into_bom, "位号像安装孔且无焊盘号")

    return DeviceRole(refdes, ELECTRICAL, footprint, add_into_bom)


def classify_table(board) -> dict[str, DeviceRole]:
    """把 ComponentTable 转成 位号 → 角色。"""
    out: dict[str, DeviceRole] = {}
    if board is None:
        return out
    for comp in getattr(board, "components", ()) or ():
        if not comp.refdes:
            continue
        out[comp.refdes] = classify_device(
            comp.refdes,
            getattr(comp, "footprint", ""),
            getattr(comp, "add_into_bom", True),
            getattr(comp, "pads", ()) or (),
        )
    return out


def classify_pads(pads, roles: dict[str, DeviceRole] | None = None) -> dict[str, DeviceRole]:
    """没有器件位姿数据时（只给了制造包），按焊盘自身特征兜底分类。"""
    roles = dict(roles or {})
    groups: dict[str, list] = {}
    for pad in getattr(pads, "pads", ()) or ():
        if pad.refdes:
            groups.setdefault(pad.refdes, []).append(pad)
    for refdes, items in groups.items():
        existing = roles.get(refdes)
        if existing is not None and existing.role in (MECHANICAL, DNP, ELECTRICAL):
            continue
        numbers = [str(getattr(p, "pin", "") or "").strip() for p in items]
        if len(items) >= 2 and not any(numbers):
            roles[refdes] = DeviceRole(refdes, UNKNOWN_ROLE, "", True, f"{len(items)} 个焊盘都无焊盘号（身份不足）")
        elif not any(numbers) and _TESTPOINT_REFDES.match(refdes):
            roles[refdes] = DeviceRole(refdes, TESTPOINT, "", True, "位号像测试点")
        elif not any(numbers) and _MOUNT_REFDES.match(refdes):
            roles[refdes] = DeviceRole(refdes, MECHANICAL, "", True, "位号像安装孔")
        elif existing is None:
            roles[refdes] = DeviceRole(refdes, ELECTRICAL, "", True)
    return roles
