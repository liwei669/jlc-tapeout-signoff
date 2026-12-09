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
    # 焊盘自带孔径（mm）：pads.json 的 hole 字段。钻孔档位里可能没有这个直径
    # （实测 RA6E2 的 1.14mm 孔就不在 Excellon 档位里），采样与区域绘制判据要用它兜底。
    hole_diameter: float = 0.0
    # 多边形焊盘的外形点列（mm）：POLYGON 焊盘的 w/h 由外接框给出，
    # 但逐像素覆盖率需要点列才能排除外接框里的空白角。
    polygon: tuple[tuple[float, float], ...] = ()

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
    # 孔的层跨度：None=通孔（按定义连通全部铜层），(a,b)=盲埋孔连 a..b 层，
    # "unknown"=文件名既不是通孔也没有层对，跨度无法证明（登记不可判，不猜）。
    span: tuple[int, int] | None = None
    span_known: bool = True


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

    def release_checklist(self) -> list[dict]:
        """把"放行清单"算成结构化状态，回答"这包文件能不能投"。

        每一步只有四种状态：通过 / 需人工确认 / 未执行 / 不通过。
        """
        counts = self.counts()
        stats = self.stats or {}
        codes = [f.code for f in self.findings]
        warns = [f for f in self.findings if f.severity == "warn"]
        items: list[dict] = []

        # 1) 结论
        blocking = counts.get("blocker", 0) + counts.get("error", 0)
        items.append(
            {
                "item": "没有已证实的缺陷",
                "status": "不通过" if blocking else "通过",
                "detail": f"blocker={counts.get('blocker', 0)} error={counts.get('error', 0)}",
            }
        )

        # 2) 不可判项
        unjudged_codes = [item.get("code", "") for item in self.unjudged]
        items.append(
            {
                "item": "没有判不了的检查项",
                "status": "通过" if not unjudged_codes else "需人工确认",
                "detail": "、".join(unjudged_codes) if unjudged_codes else "无",
            }
        )

        # 3) 源侧对账
        subset = stats.get("s1_board_subset") or {}
        if subset.get("nets_in_board"):
            source_status = "通过"
            source_detail = (
                f"多 Board 工程按板裁剪：本板 {subset.get('nets_in_board')} 个网络已对账"
                + (f"，{subset.get('cross_board_nets')} 个跨板网络不判" if subset.get("cross_board_nets") else "")
            )
        elif subset.get("board_refs") == 0:
            source_status, source_detail = "不适用", "本 PCB 没有带位号的焊盘（机械板/结构板），S1↔S2 不适用"
        elif subset:
            source_status = "不适用"
            source_detail = (
                f"按板裁剪后本板 0 个网络（{subset.get('cross_board_nets', 0)} 个网络跨板），S1↔S2 不适用"
            )
        elif stats.get("multi_board"):
            source_status, source_detail = "未执行", "多 Board 工程只含一个 PCB，S1↔S2 按范围跳过"
        elif stats.get("s1_nets") and stats.get("pcb_pads"):
            source_status, source_detail = "通过", f"S1 {stats.get('s1_nets')} 网络 / S2 {stats.get('pcb_pads')} 焊盘"
        else:
            source_status, source_detail = "未执行", "缺少网表或焊盘证据"
        items.append({"item": "源侧对账已执行", "status": source_status, "detail": source_detail})

        # 4) 物理连通性
        if "ARTWORK_CHECK_SKIPPED" in unjudged_codes:
            art_status, art_detail = "未执行", "本次跳过物理连通性检查"
        elif stats.get("artwork_gated"):
            art_status = "需人工确认"
            art_detail = f"建模门控：{stats.get('artwork_gate_reason')}"
        elif "HOLE_SPAN_UNKNOWN" in unjudged_codes:
            art_status, art_detail = "需人工确认", "多层板盲埋孔未建模，跨层为全通孔假设"
        elif stats.get("artwork"):
            art_status, art_detail = "通过", f"分辨率 {stats.get('artwork', {}).get('resolution_mm')}mm"
        else:
            art_status, art_detail = "未执行", "没有 artwork 结果"
        items.append({"item": "物理连通性有结论", "status": art_status, "detail": art_detail})

        # 5) 证据范围
        gaps = stats.get("evidence_gaps") or []
        items.append(
            {
                "item": "证据范围完整",
                "status": "通过" if not gaps else "未执行",
                "detail": "、".join(gaps) if gaps else "四源齐全",
            }
        )

        # 6) warn 已分类
        top = {}
        for finding in warns:
            top[finding.code] = top.get(finding.code, 0) + 1
        shown = "、".join(f"{code}×{count}" for code, count in list(top.items())[:4]) if top else "无"
        items.append(
            {
                "item": "warn 已分类确认",
                "status": "通过" if not warns else "需人工确认",
                "detail": shown,
            }
        )

        verdict = self.verdict
        items.append(
            {
                "item": "综合结论",
                "status": "通过" if verdict in ("PASS", "PASS_WITH_WARNINGS") else ("不通过" if verdict == "FAIL" else "需人工确认"),
                "detail": verdict,
            }
        )
        return items

    def mark_unjudged(self, code: str, scope: str, reason: str, evidence: dict | None = None) -> None:
        """登记一个"这次判不了"的检查项；去重按 (code, scope)。"""
        key = (code, scope)
        for item in self.unjudged:
            if (item.get("code"), item.get("scope")) == key:
                return
        self.unjudged.append(
            {"code": code, "scope": scope, "reason": reason, "evidence": evidence or {}}
        )


def merge_case_variant_nets(graph: "NetGraph | None") -> "NetGraph | None":
    """把只差大小写的网络并成一个（原理图与 PCB 常用不同大小写表示同一网络）。

    只做显示名归一，不改变连接关系；先出现的大小写作为显示名。
    """
    if graph is None:
        return None
    canonical: dict[str, str] = {}
    merged: dict[str, set] = {}
    for name, pins in graph.nets.items():
        key = name.casefold()
        display = canonical.setdefault(key, name)
        merged.setdefault(display, set()).update(pins)
    return NetGraph(
        nets={name: frozenset(pins) for name, pins in merged.items()},
        source=getattr(graph, "source", ""),
    )


def replace_image_features(image, convert) -> None:
    """逐个转换 image 的 flashes/draws/regions，并同步维护 sequence 的绘制顺序。

    Gerber 里 LPD（实心）与 LPC（挖空）按文件顺序生效：先铺铜后挖空才是隔离带，
    反过来会把隔离带填实。replace() 创建新对象后，sequence 里存的还是旧对象，
    栅格化的"按对象身份对齐"逻辑会把新对象当成新增补到末尾 → 顺序丢失。
    任何重写图元的路径（平移、变异）都必须走这里。
    """
    mapping: dict[int, object] = {}
    for name in ("flashes", "draws", "regions"):
        items = list(getattr(image, name) or ())
        replaced = []
        for item in items:
            converted = convert(item)
            mapping[id(item)] = converted
            replaced.append(converted)
        setattr(image, name, replaced)
    sequence = list(getattr(image, "sequence", ()) or ())
    if sequence:
        image.sequence = [mapping.get(id(feature), feature) for feature in sequence]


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