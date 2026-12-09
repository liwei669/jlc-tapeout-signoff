"""角色分类、BOM 口径、结构孔跳过、三态结论的单元测试。

这些用例来自真实开源板的误报复盘：
- SF32 核心板 20 条 BOM_COMPONENT_MISSING 全是 addIntoBom=false；
- SF32 LCD 板 18 条 ARTWORK_PAD_* 全落在四角结构孔；
- 68 脚模块无焊盘号，逐焊盘就近匹配刷出 0.1–1.4mm 假偏移；
- 4 层平面层建模失效时不该判 FAIL，而应判"不可判"。
"""
from __future__ import annotations

import unittest
from pathlib import Path

from signoff import roles
from signoff.check import _check_bom_vs_board, _check_flash_positions, _gate_artwork
from signoff.components import BoardComponent, ComponentTable
from signoff.models import (
    BOTTOM,
    TOP,
    BomLine,
    BomTable,
    Finding,
    Flash,
    GerberImage,
    NetGraph,
    Pad,
    PadTable,
    Report,
)


def _pad(refdes, pin, x, y, net="GND", side=TOP, w=1.0, h=1.0, plated=True):
    return Pad(net=net, refdes=refdes, pin=pin, x=x, y=y, w=w, h=h, rotation=0.0, side=side, plated=plated)


class RoleClassificationTest(unittest.TestCase):
    def test_add_into_bom_false_is_dnp(self):
        role = roles.classify_device("C22", "C0603", add_into_bom=False, pads=[("C22", "1"), ("C22", "2")])
        self.assertEqual(role.role, roles.DNP)
        self.assertFalse(role.in_bom)
        # 不贴件仍然有真实焊盘，铜还是要检查
        self.assertTrue(role.checks_pad_completeness)

    def test_structural_footprint_by_name(self):
        role = roles.classify_device("M1", "SMD_BD4.4-L4.4-D2.8", pads=[("M1", "")] * 4)
        self.assertEqual(role.role, roles.MECHANICAL)
        self.assertFalse(role.in_bom)
        self.assertFalse(role.checks_pad_completeness)

    def test_empty_pad_numbers_are_unknown_not_mechanical(self):
        """"焊盘号全空"只说明身份信息不足，不能据此断定是结构件（模块封装也长这样）。"""
        role = roles.classify_device("MH3", "", pads=[("MH3", ""), ("MH3", ""), ("MH3", "")])
        self.assertEqual(role.role, roles.UNKNOWN_ROLE)
        self.assertFalse(role.in_bom)
        self.assertFalse(role.checks_pad_completeness)

    def test_normal_part_is_electrical(self):
        role = roles.classify_device("R57", "R0402", pads=[("R57", "1"), ("R57", "2")])
        self.assertEqual(role.role, roles.ELECTRICAL)
        self.assertTrue(role.in_bom)

    def test_module_without_pad_numbers_is_unknown(self):
        """68 脚模块焊盘全无编号：无法逐焊盘核对身份 -> UNKNOWN（只记录、不判缺陷）。

        它仍然会被 footprint 级整体匹配检查（ARTWORK_FOOTPRINT_POSITION）。
        """
        role = roles.classify_device("U1", "SF32LB52", pads=[("U1", "")] * 68)
        self.assertEqual(role.role, roles.UNKNOWN_ROLE)
        self.assertFalse(role.checks_pad_completeness)

    def test_testpoint_refdes(self):
        role = roles.classify_device("TP3", "TestPoint", pads=[("TP3", "")])
        self.assertEqual(role.role, roles.TESTPOINT)
        self.assertFalse(role.in_bom)


class BomScopeTest(unittest.TestCase):
    def _board(self, comps):
        table = ComponentTable()
        for ref, fp, add in comps:
            table.components.append(
                BoardComponent(refdes=ref, x=0.0, y=0.0, rotation=0.0, footprint=fp, add_into_bom=add)
            )
        return table

    def _bom(self, refs):
        table = BomTable()
        for ref in refs:
            table.lines.append(BomLine(refdes=(ref,), value="", package=""))
        return table

    def test_dnp_and_mechanical_excluded_from_bom_check(self):
        board = self._board(
            [
                ("R1", "R0603", True),
                ("M1", "MountingHole", True),
                ("C22", "C0603", False),
            ]
        )
        roles_map = roles.classify_table(board)
        findings = _check_bom_vs_board(self._bom(["R1"]), board, roles_map)
        codes = [f.code for f in findings]
        self.assertNotIn("BOM_COMPONENT_MISSING", codes)  # M1/C22 不该算缺料
        self.assertIn("BOM_SCOPE_EXCLUDED", codes)
        excluded = next(f for f in findings if f.code == "BOM_SCOPE_EXCLUDED")
        self.assertEqual(excluded.severity, "info")
        self.assertIn("M1", excluded.message)
        self.assertIn("C22", excluded.message)

    def test_real_missing_still_reported(self):
        board = self._board([("R1", "R0603", True), ("U9", "QFN32", True)])
        roles_map = roles.classify_table(board)
        findings = _check_bom_vs_board(self._bom(["R1"]), board, roles_map)
        missing = [f for f in findings if f.code == "BOM_COMPONENT_MISSING"]
        self.assertEqual([f.refdes for f in missing], ["U9"])


class FlashPositionTest(unittest.TestCase):
    def _images(self, flashes):
        image = GerberImage(layer=TOP)
        image.flashes = [
            Flash(x=x, y=y, w=1.0, h=1.0, shape="R") for x, y in flashes
        ]
        return {TOP: image, BOTTOM: GerberImage(layer=BOTTOM)}

    def test_structural_footprint_is_skipped(self):
        """四角结构孔：孔环不是焊盘，不该报焊盘缺失/位置偏差。"""
        ipc = PadTable()
        for index in range(12):
            ipc.pads.append(_pad("M1", "", 100.0 + index * 0.5, 50.0))
        findings = _check_flash_positions(self._images([(10.0, 10.0)]), ipc, {"M1"})
        self.assertEqual(findings, [])

    def test_colocated_pads_are_deduped(self):
        """同坐标多个空号焊盘只算一次，避免同一个闪光被重复匹配。"""
        ipc = PadTable()
        for _ in range(4):
            ipc.pads.append(_pad("X9", "", 20.0, 20.0, side=BOTTOM))
        findings = _check_flash_positions(self._images([(21.5, 20.0)]), ipc, set())
        self.assertEqual(len(findings), 1)

    def test_module_footprint_reports_once(self):
        """无焊盘号的模块只报一条封装级结论，不刷 N 条逐焊盘偏差。"""
        ipc = PadTable()
        for index in range(8):
            ipc.pads.append(_pad("U1", "", 30.0 + index * 1.0, 30.0))
        # 只有两个焊盘附近有闪光，其余都没有
        findings = _check_flash_positions(self._images([(30.0, 30.0), (31.0, 30.0)]), ipc, set())
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "ARTWORK_FOOTPRINT_POSITION")
        self.assertEqual(findings[0].severity, "warn")

    def test_module_footprint_ok_is_silent(self):
        ipc = PadTable()
        for index in range(8):
            ipc.pads.append(_pad("U1", "", 30.0 + index * 1.0, 30.0))
        flashes = [(30.0 + index * 1.0, 30.0) for index in range(8)]
        findings = _check_flash_positions(self._images(flashes), ipc, set())
        self.assertEqual(findings, [])


class VerdictTest(unittest.TestCase):
    def test_unjudged_makes_indeterminate(self):
        report = Report(project="x")
        report.mark_unjudged("ARTWORK_MODEL_LOW_CONFIDENCE", "artwork", "平面层建模失效")
        report.findings.append(Finding(code="CPL_POSITION_MISMATCH", severity="warn", message="w"))
        report.finalize()
        self.assertEqual(report.verdict, "INDETERMINATE")

    def test_real_error_beats_unjudged(self):
        report = Report(project="x")
        report.mark_unjudged("ARTWORK_MODEL_LOW_CONFIDENCE", "artwork", "模型失效")
        report.findings.append(Finding(code="S1_S2_TOPOLOGY_MISMATCH", severity="error", message="e"))
        report.finalize()
        self.assertEqual(report.verdict, "FAIL")

    def test_gated_artwork_becomes_info_and_records_unjudged(self):
        graph = NetGraph({f"N{i}": frozenset({("U1", str(i))}) for i in range(12)})
        huge = Finding(
            code="ARTWORK_SHORT",
            severity="blocker",
            message="短路",
            net=" + ".join(f"N{i}" for i in range(10)),
        )
        stats: dict = {}
        gated = _gate_artwork([huge], graph, stats)
        self.assertTrue(stats.get("artwork_gated"))
        artwork = [f for f in gated if f.code == "ARTWORK_SHORT"]
        self.assertEqual([f.severity for f in artwork], ["info"])
        self.assertTrue(any(f.code == "ARTWORK_MODEL_LOW_CONFIDENCE" for f in gated))


class FixtureScopeTest(unittest.TestCase):
    """内置样本必须是电气件全保留、BOM 不排除任何东西。"""

    def test_fixture_roles_are_electrical(self):
        from signoff.package import load_package

        package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"
        data = load_package(package)
        roles_map = roles.classify_pads(data.pads, roles.classify_table(data.components))
        self.assertTrue(roles_map)
        mechanical = [ref for ref, role in roles_map.items() if role.role == roles.MECHANICAL]
        self.assertEqual(mechanical, [])


if __name__ == "__main__":
    unittest.main()

class SymmetricRotationTest(unittest.TestCase):
    """两脚对称件旋转 180° 电气等价：只能提示，不能判"会贴错方向"。"""

    def _board(self, ref, footprint, pad_count):
        from signoff.components import BoardComponent

        table = ComponentTable()
        table.components.append(
            BoardComponent(
                refdes=ref,
                x=0.0,
                y=0.0,
                rotation=0.0,
                footprint=footprint,
                pads=tuple((ref, str(i + 1)) for i in range(pad_count)),
            )
        )
        return table

    def _placements(self, ref, rotation, side=TOP):
        from signoff.models import Placement, PlacementTable

        table = PlacementTable()
        table.placements.append(
            Placement(refdes=ref, x=0.0, y=0.0, rotation=rotation, side=side)
        )
        return table

    def _run(self, ref, footprint, pad_count, place_rotation):
        from signoff.check import _check_cpl_vs_board

        return _check_cpl_vs_board(
            self._placements(ref, place_rotation),
            self._board(ref, footprint, pad_count),
            None,
        )

    def test_resistor_180_is_info(self):
        findings = self._run("R1", "R0603", 2, 180.0)
        codes = {f.code for f in findings}
        self.assertIn("CPL_ROTATION_SYMMETRIC", codes)
        self.assertNotIn("CPL_ROTATION_MISMATCH", codes)

    def test_capacitor_180_is_info(self):
        findings = self._run("C12", "C0402", 2, 180.0)
        self.assertIn("CPL_ROTATION_SYMMETRIC", {f.code for f in findings})

    def test_ic_180_is_error(self):
        findings = self._run("U1", "QFN32", 16, 180.0)
        codes = {f.code for f in findings}
        self.assertIn("CPL_ROTATION_MISMATCH", codes)
        self.assertNotIn("CPL_ROTATION_SYMMETRIC", codes)

    def test_led_180_is_error(self):
        findings = self._run("LED2", "LED_0603", 2, 180.0)
        self.assertIn("CPL_ROTATION_MISMATCH", {f.code for f in findings})

    def test_resistor_90_is_error(self):
        """90° 连两脚件也是错的（焊盘对不上）。"""
        findings = self._run("R1", "R0603", 2, 90.0)
        self.assertIn("CPL_ROTATION_MISMATCH", {f.code for f in findings})


class MultiBoardScopeTest(unittest.TestCase):
    """多 Board 工程的范围说明是 info，不该把结论拉成"有条件通过"。"""

    def test_multi_board_partial_is_info(self):
        from signoff.check import _multi_board_scope

        class FakeData:
            pcb_info = {
                "boards": [{"name": "A"}, {"name": "B"}],
                "pcbs": [{"name": "A_PCB"}, {"name": "B_PCB"}],
                "current": {"name": "B_PCB", "board": "B"},
            }

        scope = _multi_board_scope(FakeData())
        self.assertIsNotNone(scope)
        self.assertEqual(scope["boards"], 2)

    def test_scope_finding_severity(self):
        import inspect

        from signoff import check

        source = inspect.getsource(check.run_check_data)
        index = source.index("MULTI_BOARD_PARTIAL")
        # 说明文字可能较长（含跨板网络统计），这里放宽窗口但只用于确认级别
        assert 'severity="info"' in source[index : index + 800]
