"""重复位号（物理对象身份不唯一）的用例。

真实开源板上确实存在：一块板里 12 个 C1、5 个 C2。此时 `(位号, 引脚号)` 不是唯一身份，
按位号做的集合运算会把不同器件压成一个——既会误报"网络合并/分裂"，也会漏掉
重复位号中前面那些实例的贴片错误。这组用例锁住这两条。
"""
from __future__ import annotations

import unittest

from signoff.check import (
    _check_cpl_vs_board,
    _duplicate_refdes,
    _split_ambiguous,
    _touches_refdes,
)
from signoff.components import BoardComponent, ComponentTable
from signoff.models import BOTTOM, TOP, Finding, Placement, PlacementTable


class FakeData:
    def __init__(self, components=None, cpl=None):
        self.components = components
        self.cpl = cpl
        self.pads = None


def _components(rows):
    """rows: [(refdes, x, y, rotation, side), ...]"""
    table = ComponentTable()
    for ref, x, y, rotation, side in rows:
        table.components.append(
            BoardComponent(
                refdes=ref,
                x=x,
                y=y,
                rotation=rotation,
                side=side,
                footprint="C0603",
                pads=((ref, "1"), (ref, "2")),
            )
        )
    return table


def _placements(rows):
    table = PlacementTable()
    for ref, x, y, rotation, side in rows:
        table.placements.append(Placement(refdes=ref, x=x, y=y, rotation=rotation, side=side))
    return table


class DuplicateDetectionTest(unittest.TestCase):
    def test_duplicate_refdes_detected(self):
        components = _components(
            [
                ("C1", 0.0, 0.0, 0.0, TOP),
                ("C1", 5.0, 0.0, 0.0, TOP),
                ("C2", 1.0, 0.0, 0.0, TOP),
            ]
        )
        cpl = _placements([("C1", 0.0, 0.0, 0.0, TOP), ("C1", 5.0, 0.0, 0.0, TOP), ("C2", 1.0, 0.0, 0.0, TOP)])
        counts = _duplicate_refdes(FakeData(components, cpl))
        self.assertEqual(counts, {"C1": 2})

    def test_unique_refdes_are_silent(self):
        components = _components([("C1", 0.0, 0.0, 0.0, TOP), ("C2", 1.0, 0.0, 0.0, TOP)])
        cpl = _placements([("C1", 0.0, 0.0, 0.0, TOP), ("C2", 1.0, 0.0, 0.0, TOP)])
        self.assertEqual(_duplicate_refdes(FakeData(components, cpl)), {})


class CplInstanceTest(unittest.TestCase):
    """重复位号必须按物理实例（坐标配对）逐个检查，不能只取最后一个。"""

    def _board(self, rotations):
        return _components([("C1", 0.0, 0.0, rotations[0], TOP), ("C1", 5.0, 0.0, rotations[1], TOP)])

    def test_each_instance_is_checked(self):
        board = self._board([0.0, 180.0])
        # 第一行转错 90°，第二行正常
        cpl = _placements([("C1", 0.0, 0.0, 90.0, TOP), ("C1", 5.0, 0.0, 180.0, TOP)])
        findings = _check_cpl_vs_board(cpl, board, None, {"C1": 2})
        rotations = [f for f in findings if f.code == "CPL_ROTATION_MISMATCH"]
        self.assertEqual(len(rotations), 1)
        self.assertIn("#", rotations[0].refdes)

    def test_second_instance_error_is_not_masked(self):
        board = self._board([0.0, 0.0])
        cpl = _placements([("C1", 0.0, 0.0, 0.0, TOP), ("C1", 5.0, 0.0, 90.0, TOP)])
        findings = _check_cpl_vs_board(cpl, board, None, {"C1": 2})
        self.assertTrue(any(f.code == "CPL_ROTATION_MISMATCH" for f in findings))

    def test_side_mismatch_per_instance(self):
        board = _components([("C1", 0.0, 0.0, 0.0, TOP), ("C1", 5.0, 0.0, 0.0, TOP)])
        cpl = _placements([("C1", 0.0, 0.0, 0.0, TOP), ("C1", 5.0, 0.0, 0.0, BOTTOM)])
        findings = _check_cpl_vs_board(cpl, board, None, {"C1": 2})
        self.assertTrue(any(f.code == "CPL_SIDE_MISMATCH" for f in findings))

    def test_instance_count_mismatch(self):
        board = self._board([0.0, 0.0])
        cpl = _placements([("C1", 0.0, 0.0, 0.0, TOP)])  # 只有 1 行
        findings = _check_cpl_vs_board(cpl, board, None, {"C1": 2})
        codes = {f.code for f in findings}
        self.assertIn("CPL_INSTANCE_COUNT_MISMATCH", codes)

    def test_unique_refdes_path_unchanged(self):
        board = _components([("R1", 0.0, 0.0, 0.0, TOP)])
        cpl = _placements([("R1", 0.0, 0.0, 90.0, TOP)])
        findings = _check_cpl_vs_board(cpl, board, None, {})
        self.assertTrue(any(f.code == "CPL_ROTATION_MISMATCH" for f in findings))


class AmbiguousFindingFilterTest(unittest.TestCase):
    """涉及重复位号的网表结论不再输出，只统计跳过数量。"""

    def _finding(self, ref):
        return Finding(code="S1_S2_NET_MERGE", severity="error", message="合并", refdes=ref)

    def test_touch_detection(self):
        finding = Finding(
            code="S1_S2_NET_MERGE",
            severity="error",
            message="合并",
            refdes="C1",
            evidence={"pins_merged": ["C1.2", "U1.5"]},
        )
        self.assertTrue(_touches_refdes(finding, {"C1"}))
        self.assertFalse(_touches_refdes(finding, {"U9"}))

    def test_split_ambiguous_reports_count(self):
        findings = [self._finding("C1"), self._finding("U3")]
        stats: dict = {}
        kept = _split_ambiguous(findings, {"C1"}, stats, "s1_s2")
        self.assertEqual([f.refdes for f in kept], ["U3"])
        self.assertEqual(stats["s1_s2_skipped_duplicate_identity"], 1)

    def test_no_duplicates_keeps_everything(self):
        findings = [self._finding("C1")]
        stats: dict = {}
        kept = _split_ambiguous(findings, set(), stats, "s1_s2")
        self.assertEqual(len(kept), 1)
        self.assertNotIn("s1_s2_skipped_duplicate_identity", stats)


if __name__ == "__main__":
    unittest.main()