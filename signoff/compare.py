"""按「引脚划分（partition）」比较两个网表图，不依赖网络名。

核心思想：两张图只要把同一组引脚划进同一个网络，就视为等价；网络名不同不算问题。
比较对象是 models.NetGraph（引脚 -> 网络），因此可以把原理图 asc、PCB pads.json、
IPC-356A 等不同来源放在同一把尺子上量。

输出四类可定位的 Finding（code 由报告侧固定统计，label 只影响文案）：

- ``S1_S2_PIN_MISSING``：a 里有、b 里没有的引脚（error）。
- ``S1_S2_PIN_EXTRA``：b 里有、a 里没有的引脚（error）。
- ``S1_S2_NET_SPLIT``：a 的同一网络内有两个引脚在 b 里落到不同网络，静态证据=开路（error）。
- ``S1_S2_NET_MERGE``：b 的同一网络内有两个引脚在 a 里属于不同网络，静态证据=短路（error）。

单引脚网络不参与等价判断（与 models.NetGraph.partition 的口径一致）；未知网络
（空名、N/C、NC 等）视为「没有连接声明」，既不算缺脚也不算多脚。
"""
from __future__ import annotations

from signoff.models import Finding, NetGraph, Pin, _is_unknown_net

CODE_PIN_MISSING = "S1_S2_PIN_MISSING"
CODE_PIN_EXTRA = "S1_S2_PIN_EXTRA"
CODE_NET_SPLIT = "S1_S2_NET_SPLIT"
CODE_NET_MERGE = "S1_S2_NET_MERGE"

SEVERITY = {
    CODE_PIN_MISSING: "error",
    CODE_PIN_EXTRA: "error",
    CODE_NET_SPLIT: "error",
    CODE_NET_MERGE: "error",
}


def _known_pin_map(graph: NetGraph) -> dict[Pin, str]:
    """引脚 -> 已知网络名；未知网络（N/C 等）的引脚直接忽略。"""
    out: dict[Pin, str] = {}
    for name, group in graph.nets.items():
        if _is_unknown_net(name):
            continue
        for pin in group:
            out.setdefault(pin, name)
    return out


def _pin_text(pin: Pin) -> str:
    return f"{pin[0]}.{pin[1]}"


def _group_findings(
    source: NetGraph,
    source_nets: dict[Pin, str],
    other_nets: dict[Pin, str],
    common: set[Pin],
    code: str,
    label_source: str,
    label_other: str,
) -> list[Finding]:
    """找出 source 中被拆散（或与其他网络合并）的网络分组，逐条给可定位证据。

    ``code`` 为 ``S1_S2_NET_SPLIT`` 时，source 是 a（看 a 的网络是否被 b 拆开）；
    为 ``S1_S2_NET_MERGE`` 时，source 是 b（看 b 的网络是否把 a 的多个网络并在一起）。
    """
    findings: list[Finding] = []
    for name in sorted(source.nets):
        if _is_unknown_net(name):
            continue
        group = source.nets[name] & common
        if len(group) < 2:
            # 单个引脚无法判断拆分/合并，缺脚多脚已由 PIN_* 报过
            continue
        parts: dict[str, list[Pin]] = {}
        for pin in group:
            parts.setdefault(other_nets[pin], []).append(pin)
        if len(parts) < 2:
            continue

        # 引脚最多的分片视作「原网络主体」，其余分片逐个报错
        ranked = sorted(parts.items(), key=lambda item: (-len(item[1]), item[0]))
        primary_name, primary_pins = ranked[0]
        for other_name, pins in ranked[1:]:
            representative = sorted(pins)[0]
            if code == CODE_NET_SPLIT:
                message = (
                    f"{label_source} 网络 {name} 的引脚 {_pin_text(representative)}"
                    f" 在 {label_other} 里属于网络 {other_name}，同一网络被拆开（开路静态证据）"
                )
                expected, actual = name, other_name
                evidence = {
                    "net_source": name,
                    "net_other": other_name,
                    "pins_moved": [_pin_text(p) for p in sorted(pins)],
                    "pins_kept": [_pin_text(p) for p in sorted(primary_pins)],
                }
            else:
                message = (
                    f"{label_source} 网络 {name} 把 {label_other} 的多个网络并在一起："
                    f"引脚 {_pin_text(representative)} 在 {label_other} 属于网络 {other_name}，"
                    "不同网络被合并（短路静态证据）"
                )
                expected, actual = other_name, name
                evidence = {
                    "net_source": name,
                    "net_other": other_name,
                    "pins_merged": [_pin_text(p) for p in sorted(pins)],
                    "pins_from_primary": [_pin_text(p) for p in sorted(primary_pins)],
                }
            finding = Finding(
                code=code,
                severity=SEVERITY[code],
                message=message,
                net=name,
                refdes=representative[0],
                pin=representative[1],
                expected=expected,
                actual=actual,
                evidence=evidence,
            )
            findings.append(finding)
    return findings


def compare_graphs(a: NetGraph, b: NetGraph, label_a: str = "S1", label_b: str = "S2") -> list[Finding]:
    """比较两个网表图，返回可定位的差异 Finding 列表（顺序确定）。"""
    findings: list[Finding] = []
    net_a = _known_pin_map(a)
    net_b = _known_pin_map(b)
    pins_a = set(net_a)
    pins_b = set(net_b)

    for pin in sorted(pins_a - pins_b):
        findings.append(
            Finding(
                code=CODE_PIN_MISSING,
                severity=SEVERITY[CODE_PIN_MISSING],
                message=(
                    f"{label_a} 有引脚 {_pin_text(pin)}（网络 {net_a[pin]}），"
                    f"{label_b} 中找不到该引脚"
                ),
                net=net_a[pin],
                refdes=pin[0],
                pin=pin[1],
                expected=net_a[pin],
                actual="",
                evidence={"label_a": label_a, "label_b": label_b},
            )
        )
    for pin in sorted(pins_b - pins_a):
        findings.append(
            Finding(
                code=CODE_PIN_EXTRA,
                severity=SEVERITY[CODE_PIN_EXTRA],
                message=(
                    f"{label_b} 有引脚 {_pin_text(pin)}（网络 {net_b[pin]}），"
                    f"{label_a} 中没有该引脚"
                ),
                net=net_b[pin],
                refdes=pin[0],
                pin=pin[1],
                expected="",
                actual=net_b[pin],
                evidence={"label_a": label_a, "label_b": label_b},
            )
        )

    common = pins_a & pins_b
    findings.extend(
        _group_findings(a, net_a, net_b, common, CODE_NET_SPLIT, label_a, label_b)
    )
    findings.extend(
        _group_findings(b, net_b, net_a, common, CODE_NET_MERGE, label_b, label_a)
    )
    return findings


def net_name_mapping(a: NetGraph, b: NetGraph) -> dict[str, str]:
    """按引脚重叠度给出 a -> b 的网络名对照，供报告展示命名差异。

    只使用已知网络；best = 重叠引脚数最多，其次同名优先，最后按名字排序，保证确定性。
    完全无重叠的网络不会出现在结果里。
    """
    mapping: dict[str, str] = {}
    for name_a in sorted(a.nets):
        group_a = a.nets[name_a]
        if _is_unknown_net(name_a) or not group_a:
            continue
        best_name: str | None = None
        best_key: tuple[int, int, str] | None = None
        for name_b in sorted(b.nets):
            group_b = b.nets[name_b]
            if _is_unknown_net(name_b) or not group_b:
                continue
            overlap = len(group_a & group_b)
            if overlap <= 0:
                continue
            key = (overlap, 1 if name_a == name_b else 0, name_b)
            if best_key is None or key > best_key:
                best_key = key
                best_name = name_b
        if best_name is not None:
            mapping[name_a] = best_name
    return mapping