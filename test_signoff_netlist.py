"""signoff/netlist.py 的离线单元测试。

样本：signoff/fixtures/ch224k/sch_netlist.asc（PADS ASCII，13 个 *SIGNAL*）、
pads.json（53 个焊盘）、sch_netlist.json（外层包 steps/text，内层是网表 JSON）。
"""
import json
import unittest

from signoff.fixtures import FIXTURE_DIR
from signoff.ipc356 import parse_ipc356
from signoff.models import BOTTOM, THROUGH, TOP
from signoff.netlist import (
    parse_pads_json,
    parse_pads_netlist,
    parse_sch_netlist_json,
)

ASC_TEXT = (FIXTURE_DIR / "sch_netlist.asc").read_text(encoding="utf-8")
PADS_JSON = json.loads((FIXTURE_DIR / "pads.json").read_text(encoding="utf-8"))
SCH_JSON = json.loads((FIXTURE_DIR / "sch_netlist.json").read_text(encoding="utf-8"))
IPC_TEXT = (FIXTURE_DIR / "ipc356a.txt").read_text(encoding="utf-8")


class PadsNetlistTests(unittest.TestCase):
    """PADS ASCII 网表解析。"""

    @classmethod
    def setUpClass(cls):
        cls.graph = parse_pads_netlist(ASC_TEXT, source="asc")

    def test_net_count_and_pin_count(self):
        self.assertEqual(len(self.graph.nets), 13)
        self.assertEqual(len(self.graph.pins()), 51)
        self.assertEqual(len(self.graph.nets["GND"]), 13)
        self.assertEqual(len(self.graph.nets["VDD"]), 7)

    def test_composite_pin_names_not_truncated(self):
        # U3.A1B12 不能被拆成 ("U3", "A1") 或 ("U3", "B12")
        self.assertIn(("U3", "A1B12"), self.graph.nets["GND"])
        self.assertIn(("U3", "B1A12"), self.graph.nets["GND"])
        self.assertIn(("U3", "B4A9"), self.graph.nets["VBUS"])
        self.assertNotIn(("U3", "A1"), self.graph.pins())
        self.assertNotIn(("U3", "B12"), self.graph.pins())

    def test_pin_net_lookup(self):
        self.assertEqual(self.graph.net_of(("U2", "1")), "VDD")
        self.assertEqual(self.graph.net_of(("U2", "10")), "$1N1168")
        self.assertEqual(self.graph.net_of(("C1", "1")), "GND")
        self.assertEqual(self.graph.net_of(("C1", "2")), "VDD")
        self.assertEqual(self.graph.net_of(("U3", "B6")), "DP")
        self.assertEqual(self.graph.net_of(("U3", "B4A9")), "VBUS")
        self.assertIsNone(self.graph.net_of(("U9", "1")))

    def test_empty_and_malformed_tokens(self):
        graph = parse_pads_netlist("*SIGNAL* A\nR1.1\nBADTOKEN\n*END*\n")
        self.assertEqual(graph.nets["A"], frozenset({("R1", "1")}))
        self.assertTrue(getattr(graph, "warnings", []))


class PadsJsonTests(unittest.TestCase):
    """pads.json 焊盘解析。"""

    @classmethod
    def setUpClass(cls):
        cls.table = parse_pads_json(PADS_JSON, source="pads.json")
        cls.by_pin = cls.table.by_pin()
        cls.ipc = parse_ipc356(IPC_TEXT, source="ipc356a.txt")

    def test_pad_count_and_sides(self):
        self.assertEqual(len(self.table.pads), 53)
        sides = [pad.side for pad in self.table.pads]
        self.assertEqual(sides.count(TOP), 45)
        self.assertEqual(sides.count(THROUGH), 8)
        self.assertEqual(sides.count(BOTTOM), 0)

    def test_coordinates_in_mm(self):
        pad = self.by_pin[("C1", "2")]
        self.assertEqual(pad.net, "VDD")
        # pads.json 原始值 328.7 mil / 188.1 mil
        self.assertAlmostEqual(pad.x, 328.7 * 0.0254, places=6)
        self.assertAlmostEqual(pad.x, 8.34898, places=5)
        self.assertAlmostEqual(pad.y, 188.1 * 0.0254, places=6)
        self.assertEqual(pad.rotation, 180.0)

    def test_matches_ipc_coordinates(self):
        ipc_by_pin = self.ipc.by_pin()
        matched = 0
        for key, pad in ipc_by_pin.items():
            if key[0].startswith("VIA"):
                continue
            reference = self.by_pin.get(key)
            if reference is None:
                continue
            matched += 1
            self.assertLess(abs(pad.x - reference.x), 0.01, f"{key} X 不一致")
            self.assertLess(abs(pad.y - reference.y), 0.01, f"{key} Y 不一致")
        self.assertEqual(matched, 51)

    def test_empty_net_warning(self):
        joined = " ".join(self.table.warnings)
        self.assertIn("U3.A8", joined)
        self.assertIn("U3.B8", joined)


class SchNetlistJsonTests(unittest.TestCase):
    """EDA 网表 JSON 解析（外层包装 + components 回退）。"""

    @classmethod
    def setUpClass(cls):
        cls.asc = parse_pads_netlist(ASC_TEXT, source="asc")
        cls.graph = parse_sch_netlist_json(SCH_JSON, source="sch_netlist.json")

    def test_wrapper_is_unwrapped_and_matches_asc(self):
        self.assertEqual(len(self.graph.nets), 13)
        self.assertEqual(len(self.graph.pins()), 51)
        self.assertEqual(self.graph.partition(), self.asc.partition())
        self.assertEqual(self.graph.nets["VDD"], self.asc.nets["VDD"])

    def test_fallback_warning_is_attached(self):
        messages = getattr(self.graph, "warnings", [])
        self.assertTrue(any("components" in message for message in messages))

    def test_empty_nets_returns_empty_graph_with_warning(self):
        graph = parse_sch_netlist_json({"nets": {}}, source="empty.json")
        self.assertEqual(graph.nets, {})
        self.assertTrue(any("nets" in message for message in getattr(graph, "warnings", [])))

    def test_plain_nets_payload(self):
        graph = parse_sch_netlist_json(
            {"nets": {"N1": ["R1.1", "R2.1"], "N2": [{"refdes": "R3", "pin": "2"}]}},
            source="plain.json",
        )
        self.assertEqual(graph.nets["N1"], frozenset({("R1", "1"), ("R2", "1")}))
        self.assertEqual(graph.nets["N2"], frozenset({("R3", "2")}))


if __name__ == "__main__":
    unittest.main()