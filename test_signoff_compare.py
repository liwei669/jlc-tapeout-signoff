"""signoff/compare.py 的离线单元测试。

真实三方：S1 = sch_netlist.asc（原理图），S2 = pads.json（PCB 焊盘），
S3 = ipc356a.txt（生产网表，需先 canonicalize_pins 对齐引脚别名）。
真实 S1 vs S2 必须是 0 条 error；三个人造变异分别验证缺脚、多脚、并网。
"""
import json
import unittest

from signoff.compare import (
    CODE_NET_MERGE,
    CODE_NET_SPLIT,
    CODE_PIN_EXTRA,
    CODE_PIN_MISSING,
    compare_graphs,
    net_name_mapping,
)
from signoff.fixtures import FIXTURE_DIR
from signoff.ipc356 import canonicalize_pins, parse_ipc356
from signoff.models import NetGraph, graph_from_pads
from signoff.netlist import parse_pads_json, parse_pads_netlist

ASC_TEXT = (FIXTURE_DIR / "sch_netlist.asc").read_text(encoding="utf-8")
PADS_JSON = json.loads((FIXTURE_DIR / "pads.json").read_text(encoding="utf-8"))
IPC_TEXT = (FIXTURE_DIR / "ipc356a.txt").read_text(encoding="utf-8")


def _graph(nets) -> NetGraph:
    return NetGraph(nets={name: frozenset(pins) for name, pins in nets.items()}, source="mutated")


def _copy(graph: NetGraph) -> dict[str, set]:
    return {name: set(pins) for name, pins in graph.nets.items()}


class RealCompareTests(unittest.TestCase):
    """真实 S1 / S2 / S3 的等价性。"""

    @classmethod
    def setUpClass(cls):
        cls.asc = parse_pads_netlist(ASC_TEXT, source="asc")
        cls.pads_table = parse_pads_json(PADS_JSON, source="pads.json")
        cls.pads_graph = graph_from_pads(cls.pads_table.pads, source="pads.json")
        cls.ipc_table = parse_ipc356(IPC_TEXT, source="ipc356a.txt")
        cls.canonical_ipc, cls.aliases = canonicalize_pins(cls.ipc_table, cls.pads_table)
        cls.ipc_graph = graph_from_pads(cls.canonical_ipc.pads, source="ipc356a.txt")

    def test_asc_vs_pads_graphs_are_equal(self):
        self.assertEqual(self.asc.partition(), self.pads_graph.partition())
        self.assertEqual(compare_graphs(self.asc, self.pads_graph), [])

    def test_ascii_pin_counts(self):
        self.assertEqual(len(self.asc.pins()), 51)
        self.assertEqual(len(self.pads_graph.pins()), 51)
        self.assertEqual(len(self.asc.nets), 13)
        self.assertEqual(len(self.pads_graph.nets), 13)

    def test_ipc_after_alias_is_equal_to_asc(self):
        self.assertEqual(self.aliases, {"U3.T1": "U3.B1A12", "U3.T2": "U3.A1B12"})
        self.assertEqual(self.asc.partition(), self.ipc_graph.partition())
        self.assertEqual(compare_graphs(self.asc, self.ipc_graph), [])

    def test_net_name_mapping(self):
        mapping = net_name_mapping(self.asc, self.pads_graph)
        self.assertEqual(len(mapping), 13)
        for name in ("VDD", "GND", "DP", "DM", "VBUS", "CC1", "CC2", "CFG1", "CFG2", "CFG3"):
            self.assertEqual(mapping[name], name)
        self.assertEqual(mapping["$1N1168"], "$1N1168")


class MutationTests(unittest.TestCase):
    """人造变异：必须报出对应 code，且 Finding 可定位。"""

    @classmethod
    def setUpClass(cls):
        cls.asc = parse_pads_netlist(ASC_TEXT, source="asc")

    def _assert_single(self, findings, code, refdes, pin, net):
        self.assertEqual([finding.code for finding in findings], [code])
        finding = findings[0]
        self.assertEqual(finding.severity, "error")
        self.assertEqual(finding.refdes, refdes)
        self.assertEqual(finding.pin, pin)
        self.assertEqual(finding.net, net)
        self.assertTrue(finding.message)

    def test_missing_pin(self):
        nets = _copy(self.asc)
        nets["VDD"].discard(("C1", "2"))
        findings = compare_graphs(self.asc, _graph(nets))
        self._assert_single(findings, CODE_PIN_MISSING, "C1", "2", "VDD")

    def test_extra_pin(self):
        nets = _copy(self.asc)
        nets["GND"].add(("U9", "1"))
        findings = compare_graphs(self.asc, _graph(nets))
        self._assert_single(findings, CODE_PIN_EXTRA, "U9", "1", "GND")

    def test_two_nets_merged_is_short_evidence(self):
        nets = _copy(self.asc)
        cfgs = set(nets.pop("CFG1"))
        nets["VDD"] |= cfgs
        findings = compare_graphs(self.asc, _graph(nets))
        self.assertEqual([finding.code for finding in findings], [CODE_NET_MERGE])
        finding = findings[0]
        self.assertEqual(finding.severity, "error")
        self.assertEqual(finding.net, "VDD")
        self.assertEqual(finding.expected, "CFG1")
        self.assertIn(finding.pin, {pin for _, pin in cfgs})

    def test_net_split_is_open_evidence(self):
        nets = _copy(self.asc)
        moved = set(sorted(self.asc.nets["GND"])[:2])
        nets["GND"] -= moved
        nets["GND2"] = set(moved)
        findings = compare_graphs(self.asc, _graph(nets))
        self.assertEqual([finding.code for finding in findings], [CODE_NET_SPLIT])
        finding = findings[0]
        self.assertEqual(finding.severity, "error")
        self.assertEqual(finding.net, "GND")
        self.assertIn((finding.refdes, finding.pin), moved)

    def test_single_pin_nets_are_ignored(self):
        a = _graph({"SPARE": {("TP1", "1")}, "N1": {("R1", "1"), ("R2", "1")}})
        b = _graph({"SPARE_RENAMED": {("TP1", "1")}, "N1": {("R1", "1"), ("R2", "1")}})
        self.assertEqual(compare_graphs(a, b), [])

    def test_unknown_net_is_not_a_connection_claim(self):
        a = _graph({"N/C": {("U3", "A8"), ("U3", "B8")}})
        self.assertEqual(compare_graphs(a, _graph({})), [])
        self.assertEqual(compare_graphs(_graph({}), a), [])

    def test_label_only_changes_message(self):
        nets = _copy(self.asc)
        nets["VDD"].discard(("C1", "2"))
        findings = compare_graphs(self.asc, _graph(nets), label_a="原理图", label_b="PCB")
        self.assertEqual(findings[0].code, CODE_PIN_MISSING)
        self.assertIn("原理图", findings[0].message)
        self.assertIn("PCB", findings[0].message)


if __name__ == "__main__":
    unittest.main()