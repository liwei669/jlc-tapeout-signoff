"""signoff/ipc356.py 的离线单元测试。

样本：signoff/fixtures/ch224k/ipc356a.txt（真实导出，UTF-8）。
关于「148 条记录」的口径：文件共 149 行，去掉终止行 `999` 后是 148 行内容行；
其中真正的焊盘记录是 102 条（327=45、317=57，317 里 49 条是过孔），
另有 378 导体路径 18 条、389 板框 1 条。测试把这三个数并列断言，不把
「148 内容行」误当成焊盘数量。
"""
import json
import unittest

from signoff.fixtures import FIXTURE_DIR
from signoff.ipc356 import canonicalize_pins, parse_ipc356
from signoff.models import BOTTOM, THROUGH, TOP, UNKNOWN
from signoff.netlist import parse_pads_json

IPC_TEXT = (FIXTURE_DIR / "ipc356a.txt").read_text(encoding="utf-8")
PADS_JSON = json.loads((FIXTURE_DIR / "pads.json").read_text(encoding="utf-8"))


class Ipc356CountTests(unittest.TestCase):
    """记录计数与网络数（真实样本真值）。"""

    @classmethod
    def setUpClass(cls):
        cls.table = parse_ipc356(IPC_TEXT, source="ipc356a.txt")

    def test_file_lines_and_pad_records(self):
        lines = IPC_TEXT.splitlines()
        content_lines = [line for line in lines if not line.startswith("999")]
        self.assertEqual(len(lines), 149)
        self.assertEqual(len(content_lines), 148)  # 任务描述的「148 条记录」= 内容行
        self.assertEqual(sum(1 for line in content_lines if line.startswith("327")), 45)
        self.assertEqual(sum(1 for line in content_lines if line.startswith("317")), 57)
        self.assertEqual(sum(1 for line in content_lines if line.startswith("378")), 18)
        self.assertEqual(sum(1 for line in content_lines if line.startswith("389")), 1)
        # 真正的焊盘记录 = 327 + 317
        self.assertEqual(len(self.table.pads), 102)

    def test_vias_are_split_out_with_unique_keys(self):
        vias = getattr(self.table, "vias", [])
        self.assertEqual(len(vias), 49)
        self.assertEqual(len({pad.key for pad in vias}), 49)
        self.assertTrue(all(pad.refdes.startswith("VIA") for pad in vias))
        self.assertTrue(all(pad.pin == "" for pad in vias))
        self.assertTrue(all(pad.side == THROUGH for pad in vias))
        # 过孔仍在 pads 里（保留全部记录），但不与元件焊盘抢键
        self.assertEqual(len({pad.key for pad in self.table.pads}), 102)

    def test_net_names(self):
        by_net = self.table.by_net()
        self.assertEqual(len(by_net), 14)  # 含 N/C
        known = {name for name in by_net if name != "N/C"}
        self.assertEqual(len(known), 13)
        self.assertIn("$1N1168", known)  # 自动命名网络原样保留
        self.assertIn("$1N1164", known)
        self.assertIn("$1N478", known)

    def test_skipped_records_are_reported(self):
        joined = " ".join(self.table.warnings)
        self.assertIn("378", joined)
        self.assertIn("389", joined)
        self.assertIn("过孔", joined)

    def test_side_marks_are_flagged_as_suspicious(self):
        # 样本里 45 条 327 记录全是 S2；解析仍按规范给 bottom，但要写告警
        joined = " ".join(self.table.warnings)
        self.assertIn("面标记", joined)
        self.assertIn("S2", joined)


class Ipc356FieldTests(unittest.TestCase):
    """列位/单位/面/旋转的字段抽查。"""

    @classmethod
    def setUpClass(cls):
        cls.table = parse_ipc356(IPC_TEXT, source="ipc356a.txt")
        cls.by_pin = cls.table.by_pin()

    def test_smd_pad_327(self):
        pad = self.by_pin[("C1", "2")]
        self.assertEqual(pad.net, "VDD")
        # 原始值 X003287 / Y001881，单位 0.0001 inch
        self.assertAlmostEqual(pad.x, 3287 * 0.0001 * 25.4, places=6)
        self.assertAlmostEqual(pad.x, 8.34898, places=5)
        self.assertAlmostEqual(pad.y, 4.77774, places=5)
        self.assertAlmostEqual(pad.w, 315 * 0.00254, places=6)
        self.assertAlmostEqual(pad.h, 354 * 0.00254, places=6)
        self.assertEqual(pad.rotation, 180.0)
        self.assertEqual(pad.side, BOTTOM)  # S2 按 IPC 规范=facing bottom
        self.assertTrue(pad.plated)
        self.assertEqual(pad.pin, "2")  # 记录里的 "-2" 已去掉前导 '-'

    def test_through_hole_pad_317(self):
        pad = self.by_pin[("U3", "1")]
        self.assertEqual(pad.net, "GND")
        self.assertAlmostEqual(pad.x, 701 * 0.00254, places=6)
        self.assertAlmostEqual(pad.y, 1701 * 0.00254, places=6)
        self.assertEqual(pad.rotation, 270.0)
        self.assertEqual(pad.side, UNKNOWN)  # S0 = 未标注
        self.assertTrue(pad.plated)

    def test_pin_names_with_letters(self):
        # U3 的复合引脚名不能被截断
        self.assertEqual(self.by_pin[("U3", "B4A9")].net, "VBUS")
        self.assertEqual(self.by_pin[("U3", "A4B9")].net, "VBUS")
        self.assertEqual(self.by_pin[("U3", "A8")].net, "N/C")
        self.assertEqual(self.by_pin[("U3", "T1")].net, "GND")

    def test_regex_fallback_on_one_column_shift(self):
        original = next(
            line for line in IPC_TEXT.splitlines() if line.startswith("327VDD") and " C1 " in line
        )
        shifted = " " + original  # 整体右移一列，列位解析必然失败，只能走正则兜底
        table = parse_ipc356("C  测试\n" + shifted + "\n999\n", source="shifted")
        self.assertEqual(len(table.pads), 1)
        pad = table.pads[0]
        self.assertEqual(pad.key, ("C1", "2"))
        self.assertEqual(pad.net, "VDD")
        self.assertAlmostEqual(pad.x, 8.34898, places=5)
        self.assertAlmostEqual(pad.y, 4.77774, places=5)
        self.assertEqual(pad.rotation, 180.0)
        self.assertTrue(any("正则兜底" in warning for warning in table.warnings))

    def test_empty_text(self):
        table = parse_ipc356("")
        self.assertEqual(table.pads, [])
        self.assertTrue(table.warnings)


class Ipc356CrossCheckTests(unittest.TestCase):
    """与 pads.json 的坐标/引脚交叉核对。"""

    @classmethod
    def setUpClass(cls):
        cls.ipc = parse_ipc356(IPC_TEXT, source="ipc356a.txt")
        cls.pads = parse_pads_json(PADS_JSON, source="pads.json")
        cls.pads_by_pin = cls.pads.by_pin()

    def test_component_pad_count_matches_pads_json(self):
        component = [pad for pad in self.ipc.pads if not pad.refdes.upper().startswith("VIA")]
        self.assertEqual(len(component), 53)
        self.assertEqual(len(self.pads.pads), 53)

    def test_coordinates_match_within_0_01mm(self):
        matched = 0
        worst = 0.0
        for pad in self.ipc.pads:
            if pad.refdes.upper().startswith("VIA"):
                continue
            reference = self.pads_by_pin.get(pad.key)
            if reference is None:
                continue
            matched += 1
            worst = max(worst, abs(pad.x - reference.x), abs(pad.y - reference.y))
        self.assertEqual(matched, 51)  # 另 2 个是命名别名，见下一条测试
        self.assertLess(worst, 0.01)

    def test_rotation_is_equivalent(self):
        # 贴片焊盘（327）旋转角与 pads.json 完全一致；
        # 插件焊盘（317）在 pads.json 里给的是封装朝向，可能相差 90 度的整数倍，
        # 对这类圆/方对称焊盘没有实际影响，只要求是 90 度整数倍即可。
        smd = 0
        through = 0
        for pad in self.ipc.pads:
            reference = self.pads_by_pin.get(pad.key)
            if reference is None:
                continue
            difference = (pad.rotation - reference.rotation) % 360
            if reference.side == THROUGH:
                self.assertEqual(difference % 90, 0.0)
                through += 1
            else:
                self.assertEqual(difference, 0.0)
                smd += 1
        # 51 个同名引脚 = 43 个贴片（45 减去 T1/T2 两个别名）+ 8 个插件
        self.assertEqual(smd, 43)
        self.assertEqual(through, 8)
        self.assertEqual(smd + through, 51)

    def test_naming_aliases_are_canonicalized(self):
        canonical, aliases = canonicalize_pins(self.ipc, self.pads)
        self.assertEqual(aliases, {"U3.T1": "U3.B1A12", "U3.T2": "U3.A1B12"})
        self.assertEqual(len(canonical.pads), 53)
        # 对齐后引脚集合与 pads.json 完全一致
        self.assertEqual(set(canonical.by_pin()), set(self.pads_by_pin))
        canonical_by_pin = canonical.by_pin()
        for key, reference in self.pads_by_pin.items():
            got = canonical_by_pin[key]
            self.assertLess(abs(got.x - reference.x), 0.01, f"{key} X 不一致")
            self.assertLess(abs(got.y - reference.y), 0.01, f"{key} Y 不一致")
        # 过孔被排除出比对表，但仍可从 vias 取到
        self.assertTrue(all(not pad.refdes.upper().startswith("VIA") for pad in canonical.pads))
        self.assertEqual(len(getattr(canonical, "vias", [])), 49)
        # 面信息按 lead 口径采用 pads.json 的 layer 派生值（不用 IPC 的不可信面标记）
        self.assertTrue(all(pad.side != BOTTOM for pad in canonical.pads))
        self.assertEqual(
            {pad.key: pad.side for pad in canonical.pads},
            {pad.key: pad.side for pad in self.pads.pads},
        )


if __name__ == "__main__":
    unittest.main()