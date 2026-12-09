"""拓扑等价：按器件端点判网表是否一致，而不是按引脚编号。

为什么需要这一层：真实板上同一块 PCB，原理图网表与 PCB 焊盘对两极元件（电阻、
电容）的引脚编号经常是反的（符号脚号 1/2 与封装焊盘 1/2 镜像），例如
CH224K 之外的另一块真实板上，GND 网络在原理图里是 C13.2，在 PCB 上是 C13.1。
这不是错误，是"同一根导线两端"的编号约定差异；如果按引脚号硬比，会得到
几十条假的合并/分裂。

因此：两极元件当成一条边（端点记作 ``(位号, "*")``），多脚器件仍按引脚号比。
这样判的是"谁跟谁连在一起"这一层物理事实，与导出器的编号习惯无关。
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import NetGraph, _is_unknown_net


@dataclass(frozen=True)
class Endpoint:
    """网表里的一个器件端点。两极元件不区分引脚号。"""

    refdes: str
    pin: str

    def __str__(self) -> str:
        return f"{self.refdes}.*" if self.pin == "*" else f"{self.refdes}.{self.pin}"


def pins_per_refdes(graph: NetGraph) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for refdes, pin in graph.pins():
        out.setdefault(refdes, set()).add(pin)
    return out


def two_pin_refdes(*graphs: NetGraph) -> set[str]:
    """在所有来源里都恰好只有两个引脚的位号：这类元件按边处理。"""
    if not graphs:
        return set()
    counts = [pins_per_refdes(g) for g in graphs]
    common = set(counts[0])
    for c in counts[1:]:
        common &= set(c)
    return {r for r in common if all(len(c[r]) == 2 for c in counts)}


def endpoint_nets(graph: NetGraph, two_pin: set[str] | None = None) -> dict[str, frozenset[Endpoint]]:
    """网络名 -> 端点集合；未知网络（N/C 等）不参与。"""
    if two_pin is None:
        two_pin = two_pin_refdes(graph)
    out: dict[str, frozenset[Endpoint]] = {}
    for net, group in graph.nets.items():
        if _is_unknown_net(net):
            continue
        ends = {Endpoint(r, "*" if r in two_pin else p) for r, p in group}
        if len(ends) >= 2:
            out[net] = frozenset(ends)
    return out


@dataclass
class TopologyDiff:
    """一条拓扑差异：一侧的网络在另一侧找不到同样的端点集合。"""

    side: str  # "S1" 或 "S2"：缺少对端的那一侧
    net: str
    endpoints: frozenset[Endpoint]
    unmapped_refdes: tuple[str, ...] = ()


def compare_topology(
    left: NetGraph,
    right: NetGraph,
    left_name: str = "S1",
    right_name: str = "S2",
) -> list[TopologyDiff]:
    """比较两个来源的端点拓扑，返回无法匹配的网络。"""
    two = two_pin_refdes(left, right)
    lnets = endpoint_nets(left, two)
    rnets = endpoint_nets(right, two)
    matched_right: set[str] = set()
    diffs: list[TopologyDiff] = []

    # 先按端点集合精确匹配
    for lnet, lends in lnets.items():
        hit = None
        for rnet, rends in rnets.items():
            if rnet in matched_right:
                continue
            if rends == lends:
                hit = rnet
                break
        if hit is None:
            continue
        matched_right.add(hit)

    for lnet, lends in lnets.items():
        if any(rnets[r] == lends for r in matched_right):
            continue
        # 找"最像"的对端，给出可读的差异
        best_net, best_overlap = "", 0
        for rnet, rends in rnets.items():
            if rnet in matched_right:
                continue
            overlap = len(rends & lends)
            if overlap > best_overlap:
                best_net, best_overlap = rnet, overlap
        unmatched = tuple(sorted({e.refdes for e in lends} - {e.refdes for e in rnets.get(best_net, frozenset())}))
        diffs.append(TopologyDiff(side=left_name, net=lnet, endpoints=lends, unmapped_refdes=unmatched))

    for rnet, rends in rnets.items():
        if rnet in matched_right:
            continue
        best_net, best_overlap = "", 0
        for lnet, lends in lnets.items():
            overlap = len(rends & lends)
            if overlap > best_overlap:
                best_net, best_overlap = lnet, overlap
        unmatched = tuple(sorted({e.refdes for e in rends} - {e.refdes for e in lnets.get(best_net, frozenset())}))
        diffs.append(TopologyDiff(side=right_name, net=rnet, endpoints=rends, unmapped_refdes=unmatched))
    return diffs