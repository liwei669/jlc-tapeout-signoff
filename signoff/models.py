"""投板签核（Tapeout Sign-off）核心数据模型。

设计原则：
- 所有坐标统一为毫米（mm）；角度为度（deg）。
- 解析层只产出"事实"，不做判断；判断在 compare / raster。
- 网络等价按"引脚划分（pin partition）"比较，不依赖网络名：
  两个来源只要把同一组引脚划进同一个网络，就视为等价，自动命名差异不算问题。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

# 引脚标识：(位号, 引脚号)，例如 ("U1", "3")
Pin = tuple[str, str]

TOP = "top"
BOTTOM = "bottom"
THROUGH = "through"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Pad:
    """一个焊盘（或测试点）的物理事实。"""

    net: str
    refdes: str
    pin: str
    x: float
    y: float
    w: float = 0.0
    h: float = 0.0
    rotation: float = 0.0
    side: str = UNKNOWN
    plated: bool = True
    source: str = UNKNOWN

    @property
    def key(self) -> Pin:
        return (self.refdes, self.pin)


@dataclass
class PadTable:
    pads: list[Pad] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source: str = UNKNOWN
    # IPC-356 里的过孔测试点：只用于 artwork 采样，不参与网络比对
    vias: list[Pad] = field(default_factory=list)

    def by_net(self) -> dict[str, list[Pad]]:
        out: dict[str, list[Pad]] = {}
        for p in self.pads:
            out.setdefault(p.net, []).append(p)
        return out

    def by_pin(self) -> dict[Pin, Pad]:
        return {p.key: p for p in self.pads}


@dataclass(frozen=True)
class NetGraph:
    """一个来源给出的"引脚 -> 网络"划分。"""

    nets: dict[str, frozenset[Pin]]
    source: str = UNKNOWN

    def pins(self) -> frozenset[Pin]:
        out: set[Pin] = set()
        for group in self.nets.values():
            out.update(group)
        return frozenset(out)

    def partition(self, ignore_unknown: bool = True) -> frozenset[frozenset[Pin]]:
        """返回与网络名无关的划分签名；单引脚网络不参与等价判断。"""
        groups = []
        for name, group in self.nets.items():
            if ignore_unknown and _is_unknown_net(name):
                continue
            if len(group) >= 2:
                groups.append(frozenset(group))
        return frozenset(groups)

    def net_of(self, pin: Pin) -> str | None:
        for name, group in self.nets.items():
            if pin in group:
                return name
        return None


def _is_unknown_net(name: str) -> bool:
    n = (name or "").strip().lower()
    return n in {"", "nc", "n/c", "no_connect", "no-connect", "unnamed", "unknown"}


# ---------------------------------------------------------------------------
# Gerber / Excellon（几何事实）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Flash:
    """D03 闪光：一个焊盘/过孔环。"""

    x: float
    y: float
    shape: str  # circle | rect | obround | polygon
    w: float
    h: float
    rotation: float = 0.0
    layer: str = UNKNOWN
    dark: bool = True


@dataclass(frozen=True)
class Draw:
    """D01 线性绘制（含已离散化的圆弧段）。"""

    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    layer: str = UNKNOWN
    dark: bool = True


@dataclass(frozen=True)
class Region:
    """G36/G37 多边形填充。

    ``points`` 是外轮廓；``holes`` 是同一区域块里的挖空轮廓（奇偶填充）。
    嘉立创导出的大面积铺铜常用"外轮廓 + 若干挖空"表示焊盘隔离，挖空如果被
    当成实心画上去，会把本来隔离的网络连起来，假报短路。
    """

    points: tuple[tuple[float, float], ...]
    layer: str = UNKNOWN
    dark: bool = True
    holes: tuple[tuple[tuple[float, float], ...], ...] = ()


@dataclass
class GerberImage:
    layer: str
    source: str = ""
    flashes: list[Flash] = field(default_factory=list)
    draws: list[Draw] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    # 图元在文件里的真实顺序：LPC 挖空与 LPD 铺铜靠顺序生效，顺序丢了会把隔离带填实
    sequence: list = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    units: str = "mm"

    def bounds(self) -> tuple[float, float, float, float] | None:
        xs: list[float] = []
        ys: list[float] = []
        for f in self.flashes:
            r = max(f.w, f.h) / 2.0
            xs.extend((f.x - r, f.x + r))
            ys.extend((f.y - r, f.y + r))
        for d in self.draws:
            r = d.width / 2.0
            xs.extend((min(d.x1, d.x2) - r, max(d.x1, d.x2) + r))
            ys.extend((min(d.y1, d.y2) - r, max(d.y1, d.y2) + r))
        for g in self.regions:
            xs.extend(p[0] for p in g.points)
            ys.extend(p[1] for p in g.points)
        if not xs or not ys:
            return None
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class Hole:
    """钻孔（Plated / Non-plated）。"""

    x: float
    y: float
    diameter: float
    plated: bool = True
    tool: str = ""


@dataclass
class DrillFile:
    holes: list[Hole] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source: str = ""


# ---------------------------------------------------------------------------
# 生产文件（贴片 / BOM）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Placement:
    """贴片坐标文件的一行。"""

    refdes: str
    x: float
    y: float
    rotation: float
    side: str = UNKNOWN
    package: str = ""
    raw: str = ""


@dataclass
class PlacementTable:
    placements: list[Placement] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source: str = ""

    def by_refdes(self) -> dict[str, Placement]:
        return {p.refdes: p for p in self.placements}


@dataclass(frozen=True)
class BomLine:
    refdes: tuple[str, ...]
    value: str = ""
    package: str = ""
    lcsc: str = ""
    quantity: int = 0


@dataclass
class BomTable:
    lines: list[BomLine] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source: str = ""

    def refdes_set(self) -> set[str]:
        out: set[str] = set()
        for line in self.lines:
            out.update(line.refdes)
        return out


# ---------------------------------------------------------------------------
# 判定结果
# ---------------------------------------------------------------------------

SEVERITY_ORDER = {"info": 0, "warn": 1, "error": 2, "blocker": 3}


@dataclass
class Finding:
    """一条可复核的判定。坐标/位号/网络是证据，不允许只写结论。"""

    code: str
    severity: str  # info | warn | error | blocker
    message: str
    net: str = ""
    refdes: str = ""
    pin: str = ""
    x: float | None = None
    y: float | None = None
    layer: str = ""
    expected: str = ""
    actual: str = ""
    evidence: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "net": self.net,
            "refdes": self.refdes,
            "pin": self.pin,
            "x_mm": self.x,
            "y_mm": self.y,
            "layer": self.layer,
            "expected": self.expected,
            "actual": self.actual,
            "evidence": self.evidence,
        }


@dataclass
class Report:
    project: str
    # PASS | PASS_WITH_WARNINGS | INDETERMINATE | FAIL | UNKNOWN
    # INDETERMINATE = 没有已证实的缺陷，但有检查项这次判不了（例如平面层建模失效），
    # 必须人工确认后才能投板；它不等于 PASS，也不等于 FAIL。
    verdict: str = "UNKNOWN"
    findings: list[Finding] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    generated_at: str = ""
    # 本次判不了的检查项：[{"code": 原因码, "scope": 范围, "reason": 说明, "evidence": {...}}]
    unjudged: list[dict] = field(default_factory=list)

    def add(self, finding: Finding) -> None:
        self.findings.append(finding)

    def worst(self) -> str:
        if not self.findings:
            return "info"
        return max(self.findings, key=lambda f: SEVERITY_ORDER.get(f.severity, 0)).severity

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for f in self.findings:
            out[f.severity] = out.get(f.severity, 0) + 1
        return out

    def finalize(self) -> "Report":
        # 签核流程自身异常时，结论必须是 UNKNOWN（结果不可用），
        # 不能因为带着 blocker 级别就被读成"板子有问题"。
        if any(f.code == "SIGNOFF_CRASH" for f in self.findings):
            self.verdict = "UNKNOWN"
            return self
        counts = self.counts()
        if counts.get("blocker") or counts.get("error"):
            # 已证实的缺陷优先：即使有判不了的项，结论也是 FAIL
            self.verdict = "FAIL"
        elif self.unjudged:
            # 没有已证实缺陷，但有检查项这次判不了 → 不可判，不是通过
            self.verdict = "INDETERMINATE"
        elif counts.get("warn"):
            self.verdict = "PASS_WITH_WARNINGS"
        else:
            self.verdict = "PASS"
        return self

    def mark_unjudged(self, code: str, scope: str, reason: str, evidence: dict | None = None) -> None:
        """登记一个"这次判不了"的检查项；去重按 (code, scope)。"""
        key = (code, scope)
        for item in self.unjudged:
            if (item.get("code"), item.get("scope")) == key:
                return
        self.unjudged.append(
            {"code": code, "scope": scope, "reason": reason, "evidence": evidence or {}}
        )


def merge_pads(*tables: PadTable) -> PadTable:
    out = PadTable(source="merged")
    for table in tables:
        out.pads.extend(table.pads)
        out.warnings.extend(table.warnings)
    return out


def graph_from_pads(pads: Iterable[Pad], source: str = UNKNOWN) -> NetGraph:
    groups: dict[str, set[Pin]] = {}
    for pad in pads:
        if _is_unknown_net(pad.net):
            continue
        groups.setdefault(pad.net, set()).add(pad.key)
    return NetGraph(nets={k: frozenset(v) for k, v in groups.items()}, source=source)