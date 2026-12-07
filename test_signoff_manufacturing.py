"""signoff/manufacturing.py 的离线单元测试。

真实样本 cpl.csv / bom.csv 是 UTF-16LE（带 BOM），解析函数只吃 str，
所以测试里按 UTF-16 解码后传入，编码识别由 package.py 统一负责。
"""
import unittest

from signoff.fixtures import FIXTURE_DIR
from signoff.manufacturing import parse_bom_csv, parse_cpl_csv
from signoff.models import BOTTOM, TOP


def _read_utf16(name: str) -> str:
    return (FIXTURE_DIR / name).read_bytes().decode("utf-16")


class CplTests(unittest.TestCase):
    """贴片坐标文件（CPL）。"""

    @classmethod
    def setUpClass(cls):
        cls.table = parse_cpl_csv(_read_utf16("cpl.csv"), source="cpl.csv")
        cls.by_refdes = cls.table.by_refdes()

    def test_rows(self):
        self.assertEqual(len(self.table.placements), 14)
        self.assertEqual(len(self.by_refdes), 14)
        for refdes in ("C1", "LED1", "SW1", "U1", "U2", "U3", "U4", "H1", "R1", "R6"):
            self.assertIn(refdes, self.by_refdes)

    def test_c1_fields(self):
        placement = self.by_refdes["C1"]
        self.assertAlmostEqual(placement.x, 9.05, places=6)
        self.assertAlmostEqual(placement.y, 4.778, places=6)
        self.assertEqual(placement.rotation, 180.0)
        self.assertEqual(placement.side, TOP)
        self.assertEqual(placement.package, "C0603")

    def test_led1_rotation_and_all_top(self):
        self.assertEqual(self.by_refdes["LED1"].rotation, 90.0)
        self.assertAlmostEqual(self.by_refdes["LED1"].x, 10.168, places=6)
        self.assertAlmostEqual(self.by_refdes["LED1"].y, -2.2, places=6)
        self.assertTrue(all(placement.side == TOP for placement in self.table.placements))

    def test_no_warnings_on_real_file(self):
        self.assertEqual(self.table.warnings, [])

    def test_comma_delimited_with_bottom_side(self):
        text = (
            "Designator,Footprint,Mid X,Mid Y,Layer,Rotation\n"
            "R9,0603,1.5mm,-2mm,B,270\n"
        )
        table = parse_cpl_csv(text, source="synthetic.csv")
        self.assertEqual(len(table.placements), 1)
        placement = table.placements[0]
        self.assertAlmostEqual(placement.x, 1.5, places=6)
        self.assertAlmostEqual(placement.y, -2.0, places=6)
        self.assertEqual(placement.side, BOTTOM)
        self.assertEqual(placement.rotation, 270.0)

    def test_bytes_input_is_rejected_with_hint(self):
        with self.assertRaises(TypeError) as ctx:
            parse_cpl_csv(b"designator\tx\ty\n")
        self.assertIn("UTF-16", str(ctx.exception))


class BomTests(unittest.TestCase):
    """BOM 解析。"""

    @classmethod
    def setUpClass(cls):
        cls.table = parse_bom_csv(_read_utf16("bom.csv"), source="bom.csv")

    def test_rows_and_refdes(self):
        self.assertEqual(len(self.table.lines), 10)
        self.assertEqual(self.table.refdes_set(), {
            "C1", "LED1", "R1", "R2", "R3", "R4", "R5", "R6",
            "SW1", "U1", "U2", "U3", "U4", "H1",
        })

    def test_merged_designator_row(self):
        row = next(line for line in self.table.lines if "R2" in line.refdes)
        self.assertEqual(row.refdes, ("R2", "R3", "R4", "R5", "R6"))
        self.assertEqual(row.quantity, 5)
        self.assertEqual(row.value, "10K")
        self.assertEqual(row.package, "R0603")

    def test_supplier_part_maps_to_lcsc(self):
        u2 = next(line for line in self.table.lines if line.refdes == ("U2",))
        self.assertEqual(u2.value, "CH224K")
        self.assertEqual(u2.lcsc, "C970725")
        h1 = next(line for line in self.table.lines if line.refdes == ("H1",))
        self.assertEqual(h1.lcsc, "C492401")

    def test_quantity_fallback_and_comma_delimiter(self):
        text = (
            "Designator,Comment,Footprint,Quantity\n"
            '"R1,R2",1K,R0603,\n'
        )
        table = parse_bom_csv(text, source="synthetic.csv")
        self.assertEqual(len(table.lines), 1)
        line = table.lines[0]
        self.assertEqual(line.refdes, ("R1", "R2"))
        self.assertEqual(line.quantity, 2)
        self.assertEqual(line.package, "R0603")
        self.assertTrue(any("Quantity" in warning for warning in table.warnings))

    def test_bytes_input_is_rejected_with_hint(self):
        with self.assertRaises(TypeError) as ctx:
            parse_bom_csv(b"designator\n")
        self.assertIn("UTF-16", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()