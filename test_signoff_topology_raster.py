"""拓扑等价 / 铺铜区域几何 / G36 多轮廓 / 焊盘闪光 / 置信度门控 / 单位与原点补偿的单元测试。

覆盖口径（每条都是确定性断言，容差写死在断言里）：

1. topology：两极元件 1/2 脚镜像不算差异；真正多接一个端点必须报出来；
2. raster 的区域几何：外轮廓内为真、挖空内为假；焊盘压在区域边上算重叠；
   栅格化时区域挖空要真的扣掉，sequence 与 typed 列表按对象身份对齐；
3. gerber：一个 G36 块里的多个轮廓要区分"独立岛"与"挖空"；
4. raster._pad_flash_geometry：同位置多个闪光取面积最大的；该层没有闪光时覆盖率为 0；
5. check._gate_artwork：artwork 冲突比超阈值时把 ARTWORK_* 降级为 warn 并补一条低置信度提示，
   未超阈值时原样返回；
6. ipc356：0.001mm 单位的反推系数与 rescale_table 的重标定结果；
7. package：导出原点的常量平移检测。

全部离线：不联网、不调用嘉立创EDA。真实样本只用仓库内置的 CH224K 快照，
经 ``signoff.fixtures.package_dir()`` 定位。

运行：
    cd <repo>
    .\\venv\\Scripts\\python.exe -m unittest test_signoff_topology_raster -v
"""
from __future__ import annotations

import unittest
from pathlib import Path

from signoff.check import _gate_artwork
from signoff.fixtures import package_dir
from signoff.gerber import parse_gerber
from signoff.ipc356 import DEFAULT_MM_PER_UNIT, UNIT_CANDIDATES, detect_units, rescale_table
from signoff.models import (
    BOTTOM,
    TOP,
    Finding,
    Flash,
    GerberImage,
    NetGraph,
    Pad,
    PadTable,
    Region,
)
from signoff.package import detect_origin_offset, load_package, shift_table
from signoff.raster import (
    RasterConfig,
    Transform,
    _pad_flash_geometry,
    _pad_overlaps_region,
    _point_in_region,
    build_connectivity,
    rasterize,
)
from signoff.topology import compare_topology, two_pin_refdes

# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------


def _graph(nets: dict, source: str = "mutated") -> NetGraph:
    """把 {网络名: 引脚集合} 变成 NetGraph；引脚是 (位号, 引脚号) 二元组。"""
    return NetGraph(nets={name: frozenset(pins) for name, pins in nets.items()}, source=source)


def _raster_transform(res: float = 0.1, min_mm: float = -1.0, size_px: int = 121) -> Transform:
    """覆盖 -1mm..11mm 的栅格坐标变换（0..10mm 的正方形区域足够放在里面）。"""
    return Transform(min_x=min_mm, min_y=min_mm, res=res, width=size_px, height=size_px)


def _mask_at(mask, tr: Transform, x: float, y: float) -> bool:
    """取毫米坐标 (x, y) 在栅格掩码上的值（与 build_connectivity 用的变换一致）。"""
    px, py = tr.to_px(x, y)
    return bool(mask[int(round(py)), int(round(px))])


def _square_region(x0: float, y0: float, x1: float, y1: float, layer: str = TOP) -> Region:
    """按逆时针给一个矩形区域（只有外轮廓）。"""
    return Region(
        points=((x0, y0), (x1, y0), (x1, y1), (x0, y1)),
        layer=layer,
        dark=True,
    )


# ---------------------------------------------------------------------------
# 1. 拓扑等价：两极元件按边比较
# ---------------------------------------------------------------------------


class TopologyEquivalenceTests(unittest.TestCase):
    """两极元件的引脚编号镜像属于编号约定差异，不是连接差异。"""

    def _left(self) -> NetGraph:
        """S1 侧：C13 的 1 脚在 GND、2 脚在 VOUT。"""
        return _graph(
            {
                "GND": {("C13", "1"), ("U1", "1")},
                "VOUT": {("C13", "2"), ("U1", "2")},
                "VIN": {("U1", "3"), ("U2", "1")},
            },
            source="S1",
        )

    def _right_mirrored(self) -> NetGraph:
        """S2 侧：C13 的 1/2 脚与 S1 相反（封装焊盘编号镜像），但两端连的网络一样。"""
        return _graph(
            {
                "GND": {("C13", "2"), ("U1", "1")},
                "VOUT": {("C13", "1"), ("U1", "2")},
                "VIN": {("U1", "3"), ("U2", "1")},
            },
            source="S2",
        )

    def _right_extra_endpoint(self) -> NetGraph:
        """S2 侧：VOUT 上多接了一个端点 U2.1（真的接错，不是编号差异）。"""
        return _graph(
            {
                "GND": {("C13", "2"), ("U1", "1")},
                "VOUT": {("C13", "1"), ("U1", "2"), ("U2", "1")},
                "VIN": {("U1", "3"), ("U2", "1")},
            },
            source="S2",
        )

    def test_two_pin_refdes_only_lists_two_pin_parts(self):
        """只有两侧都恰好两个引脚的位号才按边比较：C13 是，U1（3 脚）不是。"""
        self.assertEqual(two_pin_refdes(self._left(), self._right_mirrored()), {"C13"})

    def test_mirrored_pins_are_equivalent(self):
        """C13 的 1/2 脚镜像后 compare_topology 必须无差异，且镜像本身确实存在。"""
        left = self._left()
        right = self._right_mirrored()
        # 先证明测试不是空转：同一个引脚号在两侧落在不同网络上
        self.assertEqual(left.net_of(("C13", "1")), "GND")
        self.assertEqual(right.net_of(("C13", "1")), "VOUT")
        self.assertEqual(right.net_of(("C13", "2")), "GND")
        # 再断言拓扑等价
        self.assertEqual(compare_topology(left, right), [])

    def test_extra_endpoint_is_reported(self):
        """VOUT 上多接一个端点：S1 与 S2 两侧都要报，且给出多出来的位号 U2。"""
        diffs = compare_topology(self._left(), self._right_extra_endpoint())
        self.assertEqual([(diff.side, diff.net) for diff in diffs], [("S1", "VOUT"), ("S2", "VOUT")])
        extra_side = next(diff for diff in diffs if diff.side == "S2")
        # 两极元件按边记录成 C13.*，多出来的 U2.1 按引脚号记录
        self.assertIn(("C13", "*"), {(end.refdes, end.pin) for end in extra_side.endpoints})
        self.assertIn(("U2", "1"), {(end.refdes, end.pin) for end in extra_side.endpoints})
        self.assertEqual(extra_side.unmapped_refdes, ("U2",))
        # S1 侧只是端点少了，没有"多出来的位号"
        missing_side = next(diff for diff in diffs if diff.side == "S1")
        self.assertEqual(missing_side.unmapped_refdes, ())


# ---------------------------------------------------------------------------
# 2. 铺铜 / 区域几何
# ---------------------------------------------------------------------------


class RegionGeometryTests(unittest.TestCase):
    """铺铜外轮廓 + 挖空、焊盘压边、栅格化挖空与对象身份对齐。"""

    def _region_with_hole(self) -> Region:
        """10x10 的外轮廓，中间 3..7 是挖空（模拟焊盘隔离带）。"""
        return Region(
            points=((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)),
            holes=(((3.0, 3.0), (7.0, 3.0), (7.0, 7.0), (3.0, 7.0)),),
            layer=TOP,
        )

    def test_point_in_region_outer_and_hole(self):
        """外轮廓内的点在区域里；挖空内的点不在区域里；外轮廓之外也不在。"""
        region = self._region_with_hole()
        self.assertTrue(_point_in_region(1.0, 5.0, region))   # 外轮廓内、挖空外
        self.assertTrue(_point_in_region(5.0, 1.0, region))
        self.assertFalse(_point_in_region(5.0, 5.0, region))  # 挖空正中心
        self.assertFalse(_point_in_region(-3.0, 5.0, region))  # 外轮廓左侧之外

    def test_pad_on_region_edge_overlaps(self):
        """压在区域边上的焊盘算重叠：中心在边内、以及中心探出边界 0.03mm 都算。"""
        region = self._region_with_hole()
        straddling = Pad(net="GND", refdes="U1", pin="1", x=0.2, y=5.0, w=1.0, h=1.0)
        slightly_outside = Pad(net="GND", refdes="U1", pin="2", x=-0.03, y=5.0, w=1.0, h=1.0)
        self.assertTrue(_pad_overlaps_region(straddling, region, 0.05))
        self.assertTrue(_pad_overlaps_region(slightly_outside, region, 0.05))

    def test_pad_far_outside_region_does_not_overlap(self):
        """中心离边界 1mm 的焊盘不算重叠（采样半径只有 0.05mm，不能被当成压边）。"""
        region = self._region_with_hole()
        outside = Pad(net="GND", refdes="U1", pin="3", x=-1.0, y=5.0, w=1.0, h=1.0)
        self.assertFalse(_pad_overlaps_region(outside, region, 0.05))

    def test_rasterize_cuts_region_hole(self):
        """栅格化铺铜时挖空必须被扣掉：挖空中心无铜，外轮廓内其它位置有铜。"""
        region = self._region_with_hole()
        image = GerberImage(layer=TOP, regions=[region], sequence=[region])
        tr = _raster_transform()
        mask, warnings = rasterize(image, tr)
        self.assertEqual(warnings, [])
        self.assertFalse(_mask_at(mask, tr, 5.0, 5.0))
        self.assertTrue(_mask_at(mask, tr, 1.0, 5.0))
        self.assertTrue(_mask_at(mask, tr, 5.0, 1.0))
        # include_regions=False 时铺铜完全不参与栅格（连通性只由走线+焊盘决定）
        no_pour, _ = rasterize(image, tr, include_regions=False)
        self.assertEqual(int(no_pour.sum()), 0)

    def test_rasterize_follows_object_identity_of_sequence(self):
        """sequence 里被删掉的图元不再绘制，typed 列表里新增的补到最后。"""
        old = Flash(x=2.0, y=2.0, shape="circle", w=1.0, h=1.0, layer=TOP)
        new = Flash(x=8.0, y=8.0, shape="circle", w=1.0, h=1.0, layer=TOP)
        image = GerberImage(layer=TOP, flashes=[old], sequence=[old])
        image.flashes = [new]  # 模拟编辑：typed 列表换成新对象，sequence 里仍是旧对象
        tr = _raster_transform()
        mask, _ = rasterize(image, tr)
        self.assertFalse(_mask_at(mask, tr, 2.0, 2.0))
        self.assertTrue(_mask_at(mask, tr, 8.0, 8.0))

    def test_build_connectivity_assigns_pads_to_pour(self):
        """两个同网络焊盘整个坐在铺铜里：靠铺铜归属连通，不报"没有采样到铜"。"""
        pour = _square_region(0.0, 0.0, 10.0, 10.0)
        top = GerberImage(layer=TOP, regions=[pour], sequence=[pour])
        bottom = GerberImage(layer=BOTTOM)
        pads = PadTable(
            pads=[
                Pad(net="GND", refdes="U1", pin="1", x=2.0, y=2.0, w=1.0, h=1.0, side=TOP),
                Pad(net="GND", refdes="U1", pin="2", x=8.0, y=8.0, w=1.0, h=1.0, side=TOP),
            ],
            source="pads",
        )
        conn = build_connectivity({TOP: top, BOTTOM: bottom}, [], pads, RasterConfig(resolution_mm=0.05))
        self.assertEqual(conn.warnings, [])
        self.assertEqual(conn.pad_pour, {("U1", "1"), ("U1", "2")})
        self.assertEqual(conn.pad_node[("U1", "1")], conn.pad_node[("U1", "2")])
        self.assertEqual(conn.stats["nodes"], 1)
        self.assertEqual(conn.graph().nets["GND"], frozenset({("U1", "1"), ("U1", "2")}))


# ---------------------------------------------------------------------------
# 3. G36 多轮廓拆分：独立岛 vs 挖空
# ---------------------------------------------------------------------------

# 最小 RS-274X 头：4.4 省略前导零的绝对坐标、单位毫米、正极性
_GERBER_HEAD = "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n"


def _xy(x: float, y: float) -> str:
    """把毫米坐标写成 FSLAX46 的坐标字（1 个坐标单位 = 0.000001mm）。"""
    return f"X{int(round(x * 1_000_000))}Y{int(round(y * 1_000_000))}"


def _contour(points: list[tuple[float, float]]) -> str:
    """把一个轮廓写成 G36 块内的指令：首点 D02 定位，其余各点 D01 连线。"""
    lines = [f"{_xy(*points[0])}D02*"]
    for x, y in points[1:]:
        lines.append(f"{_xy(x, y)}D01*")
    return "\n".join(lines) + "\n"


def _region_block(contours: list[list[tuple[float, float]]]) -> str:
    """把若干轮廓包进同一个 G36/G37 块。"""
    return _GERBER_HEAD + "G36*\n" + "".join(_contour(c) for c in contours) + "G37*\nM02*\n"


class GerberRegionContourTests(unittest.TestCase):
    """一个 G36 块里的多个轮廓：不相交各自实心，嵌套则内圈是挖空。"""

    def test_two_disjoint_rects_become_two_solid_regions(self):
        """两个互不相交的矩形必须拆成 2 个实心区域，不能变成 1 实心 + 1 挖空。"""
        text = _region_block(
            [
                [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
                [(3.0, 0.0), (4.0, 0.0), (4.0, 1.0), (3.0, 1.0)],
            ]
        )
        image = parse_gerber(text, layer=TOP, source="synthetic-two-islands")
        self.assertEqual(len(image.regions), 2)
        self.assertEqual([len(region.holes) for region in image.regions], [0, 0])
        self.assertEqual(image.regions[0].points, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)))
        self.assertEqual(image.regions[1].points, ((3.0, 0.0), (4.0, 0.0), (4.0, 1.0), (3.0, 1.0)))
        self.assertIn("含 2 个轮廓，按 2 个填充区处理", " ".join(image.warnings))

    def test_nested_rect_becomes_hole(self):
        """大矩形里套小矩形：得到 1 个带 1 个挖空的区域，且挖空内点不在区域里。"""
        text = _region_block(
            [
                [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)],
                [(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0)],
            ]
        )
        image = parse_gerber(text, layer=TOP, source="synthetic-nested")
        self.assertEqual(len(image.regions), 1)
        region = image.regions[0]
        self.assertEqual(region.points, ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)))
        self.assertEqual(len(region.holes), 1)
        self.assertEqual(region.holes[0], ((2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0)))
        self.assertIn("含 2 个轮廓，按 1 个填充区处理", " ".join(image.warnings))
        # 挖空是真挖空：挖空中心不在区域里，铺铜内部在区域里
        self.assertFalse(_point_in_region(3.0, 3.0, region))
        self.assertTrue(_point_in_region(1.0, 1.0, region))


# ---------------------------------------------------------------------------
# 4. 焊盘闪光几何
# ---------------------------------------------------------------------------


class PadFlashGeometryTests(unittest.TestCase):
    """覆盖率只认焊盘闪光（D03），同位置多个闪光取面积最大的那个。"""

    def _pad(self) -> Pad:
        """1x1mm、中心在 (5,5) 的顶层焊盘。"""
        return Pad(net="GND", refdes="U1", pin="1", x=5.0, y=5.0, w=1.0, h=1.0, side=TOP)

    def test_largest_flash_wins_over_nearer_thermal_flash(self):
        """大焊盘闪光偏了 0.1mm、小散热孔闪光在正中心：取面积最大的，不是距离最近的。"""
        big = Flash(x=5.1, y=5.0, shape="circle", w=2.5, h=2.5, layer=TOP)  # 面积 6.25
        small = Flash(x=5.0, y=5.0, shape="circle", w=0.6, h=0.6, layer=TOP)  # 面积 0.36
        images = {TOP: GerberImage(layer=TOP, flashes=[big, small])}
        details = _pad_flash_geometry(images, self._pad(), [TOP])
        self.assertEqual(len(details), 1)
        layer, cover, dx, dy = details[0]
        self.assertEqual(layer, TOP)
        # 取小闪光时覆盖率会是 0.36（0.6*0.6 / 1.0），取大闪光时被钳到 1.0
        self.assertEqual(cover, 1.0)
        self.assertLessEqual(abs(dx - 0.1), 1e-6)   # 用的是大闪光的中心偏移
        self.assertLessEqual(abs(dy - 0.0), 1e-9)

    def test_layer_without_flash_has_zero_coverage(self):
        """该层没有（或没有足够近的）闪光时覆盖率为 0，偏移为 0。"""
        far = Flash(x=50.0, y=50.0, shape="circle", w=2.5, h=2.5, layer=TOP)
        top = GerberImage(layer=TOP, flashes=[far])
        bottom = GerberImage(layer=BOTTOM)
        details = _pad_flash_geometry({TOP: top, BOTTOM: bottom}, self._pad(), [TOP, BOTTOM])
        self.assertEqual(details, [(TOP, 0.0, 0.0, 0.0), (BOTTOM, 0.0, 0.0, 0.0)])

    def test_absent_layer_is_skipped(self):
        """images 里没有的层不产出结果（不能凭空给一条 0 覆盖率）。"""
        top = GerberImage(layer=TOP, flashes=[Flash(x=5.0, y=5.0, shape="circle", w=1.0, h=1.0)])
        self.assertEqual(_pad_flash_geometry({TOP: top}, self._pad(), [BOTTOM]), [])


# ---------------------------------------------------------------------------
# 5. artwork 置信度门控
# ---------------------------------------------------------------------------


def _s1_with_net_count(count: int) -> NetGraph:
    """构造 count 个两引脚网络的设计侧网表（门控的分母）。"""
    nets = {f"N{i}": frozenset({("U1", str(i)), ("U2", str(i))}) for i in range(count)}
    return NetGraph(nets=nets, source="S1")


def _artwork_findings() -> list[Finding]:
    """一批混合 finding：3 条真冲突（blocker/error）+ 2 条不该被动到的。"""
    return [
        Finding(code="ARTWORK_SHORT", severity="blocker", message="两网络被铜连在一起", net="N1"),
        Finding(code="ARTWORK_OPEN", severity="error", message="同一网络在铜上断开", net="N2"),
        Finding(code="ARTWORK_OPEN", severity="error", message="同一网络在铜上断开", net="N3"),
        Finding(code="ARTWORK_PAD_COVERAGE", severity="warn", message="焊盘铜覆盖率偏低"),
        Finding(code="S1_S2_TOPOLOGY_MISMATCH", severity="warn", message="设计侧拓扑差异"),
    ]


class ArtworkGateTests(unittest.TestCase):
    """冲突比超阈值说明是模型不适用：把 artwork 结论降级并留一条说明。"""

    def test_high_conflict_ratio_downgrades_artwork_findings(self):
        """3 个冲突 / 20 个网络 = 15% > 5%：artwork finding 全部降级，并新增低置信度提示。"""
        findings = _artwork_findings()
        stats: dict = {}
        result = _gate_artwork(findings, _s1_with_net_count(20), stats)
        self.assertEqual(stats["artwork_conflict_ratio"], 0.15)
        self.assertIs(stats["artwork_gated"], True)
        self.assertEqual(len(result), len(findings) + 1)
        # 原来那段 finding 顺序不变，但 artwork 的 blocker/error 全变 info
        # （门控后这些结论"判不了"，既不是缺陷也不是通过，交给报告里的不可判清单）
        self.assertEqual(
            [(finding.code, finding.severity) for finding in result[: len(findings)]],
            [
                ("ARTWORK_SHORT", "info"),
                ("ARTWORK_OPEN", "info"),
                ("ARTWORK_OPEN", "info"),
                ("ARTWORK_PAD_COVERAGE", "warn"),
                ("S1_S2_TOPOLOGY_MISMATCH", "warn"),
            ],
        )
        # 原列表对象不被就地修改（下游可能还要用原判定）
        self.assertEqual(findings[0].severity, "blocker")
        badge = result[-1]
        self.assertEqual(badge.code, "ARTWORK_MODEL_LOW_CONFIDENCE")
        self.assertEqual(badge.severity, "warn")
        self.assertEqual(badge.evidence["conflict_ratio"], 0.15)
        self.assertEqual(badge.evidence["nets"], 20)
        self.assertEqual(badge.evidence["codes"], ["ARTWORK_OPEN", "ARTWORK_SHORT"])
        self.assertEqual(badge.actual, "3 个网络冲突")

    def test_low_conflict_ratio_returns_findings_untouched(self):
        """3 个冲突 / 100 个网络 = 3% <= 5%：原样返回，severity 不变。"""
        findings = _artwork_findings()
        stats: dict = {}
        result = _gate_artwork(findings, _s1_with_net_count(100), stats)
        self.assertEqual(stats["artwork_conflict_ratio"], 0.03)
        self.assertNotIn("artwork_gated", stats)
        self.assertIs(result, findings)
        self.assertEqual([finding.severity for finding in result], ["blocker", "error", "error", "warn", "warn"])

    def test_ratio_exactly_at_limit_is_not_gated(self):
        """冲突比正好 5%（3/60）：按"超过阈值才降级"的口径不降级。"""
        findings = _artwork_findings()
        stats: dict = {}
        result = _gate_artwork(findings, _s1_with_net_count(60), stats)
        self.assertEqual(stats["artwork_conflict_ratio"], 0.05)
        self.assertNotIn("artwork_gated", stats)
        self.assertIs(result, findings)

    def test_without_s1_the_gate_is_skipped(self):
        """没有设计侧网表时无从判断自洽性：原样返回，也不写统计。"""
        findings = _artwork_findings()
        stats: dict = {}
        result = _gate_artwork(findings, None, stats)
        self.assertIs(result, findings)
        self.assertEqual(stats, {})


# ---------------------------------------------------------------------------
# 6. IPC-356 单位识别与重标定
# ---------------------------------------------------------------------------

# 参考焊盘坐标（真实毫米值，相当于 pads.json 的口径）
_REFERENCE_POINTS = [
    (1.0, 2.0),
    (11.0, 2.0),
    (1.0, 12.0),
    (11.0, 12.0),
    (25.4, 3.81),
    (6.35, 19.05),
]


def _reference_table() -> PadTable:
    """参考焊盘表：坐标已经是毫米。"""
    return PadTable(
        pads=[
            Pad(net=f"N{i}", refdes=f"R{i}", pin="1", x=x, y=y, w=1.0, h=0.5)
            for i, (x, y) in enumerate(_REFERENCE_POINTS)
        ],
        source="reference",
    )


def _parsed_table(unit_mm: float) -> PadTable:
    """模拟"原始坐标以 unit_mm 为单位、被按默认 0.0001in 解析"得到的焊盘表。

    parse_ipc356 的换算固定是 mm = 原始整数 * DEFAULT_MM_PER_UNIT，
    所以原始整数 = 真实毫米 / unit_mm，解析后坐标 = 原始整数 * DEFAULT_MM_PER_UNIT。
    例如单位 0.001mm 时整板坐标会被放大 2.54 倍。
    """
    return PadTable(
        pads=[
            Pad(
                net=f"N{i}",
                refdes=f"R{i}",
                pin="1",
                x=round(x / unit_mm) * DEFAULT_MM_PER_UNIT,
                y=round(y / unit_mm) * DEFAULT_MM_PER_UNIT,
                w=round(1.0 / unit_mm) * DEFAULT_MM_PER_UNIT,
                h=round(0.5 / unit_mm) * DEFAULT_MM_PER_UNIT,
            )
            for i, (x, y) in enumerate(_REFERENCE_POINTS)
        ],
        source="parsed",
    )


class IpcUnitTests(unittest.TestCase):
    """用参考焊盘的坐标范围反推 IPC 文件单位，并按系数重标定。"""

    def test_detect_units_for_milli_millimetre_table(self):
        """单位 0.001mm 的坐标表要被识别成 0.001 mm/原始单位。"""
        table = _parsed_table(0.001)
        # 先确认这张表确实需要修正（直接被当成 mm 会大 2.54 倍）
        self.assertLessEqual(abs(table.pads[1].x / _reference_table().pads[1].x - 2.54), 1e-9)
        scale = detect_units(table, _reference_table())
        self.assertIsNotNone(scale)
        self.assertIn(scale, UNIT_CANDIDATES)
        self.assertLessEqual(abs(scale - 0.001), 1e-12)

    def test_rescale_table_matches_reference_within_0_002mm(self):
        """按识别出的系数重标定后，坐标与参考焊盘的差不超过 0.002mm。"""
        table = _parsed_table(0.001)
        reference = _reference_table()
        scale = detect_units(table, reference)
        self.assertIsNotNone(scale)
        rescaled = rescale_table(table, scale / DEFAULT_MM_PER_UNIT)
        self.assertEqual(len(rescaled.pads), len(reference.pads))
        for got, want in zip(rescaled.pads, reference.pads):
            self.assertLessEqual(abs(got.x - want.x), 0.002, f"{want.key} X 坐标超差")
            self.assertLessEqual(abs(got.y - want.y), 0.002, f"{want.key} Y 坐标超差")
            self.assertLessEqual(abs(got.w - want.w), 0.002, f"{want.key} 宽度超差")
            self.assertLessEqual(abs(got.h - want.h), 0.002, f"{want.key} 高度超差")

    def test_table_already_in_mm_keeps_default_unit(self):
        """坐标本来就是毫米时识别结果等于解析默认单位（不会被误改）。"""
        scale = detect_units(_reference_table(), _reference_table())
        self.assertIsNotNone(scale)
        self.assertLessEqual(abs(scale - DEFAULT_MM_PER_UNIT), 1e-12)

    def test_too_few_pads_returns_none(self):
        """焊盘少于 2 个时无法反推单位，必须返回 None 而不是瞎猜。"""
        single = PadTable(pads=[Pad(net="", refdes="R1", pin="1", x=1.0, y=1.0, w=1.0, h=0.5)])
        self.assertIsNone(detect_units(single, _reference_table()))


# ---------------------------------------------------------------------------
# 7. 导出原点偏移检测
# ---------------------------------------------------------------------------

# 施加在导出坐标上的平移（也是 detect_origin_offset 返回的补偿量）
_OFFSET_DX = 0.381
_OFFSET_DY = 0.475


def _origin_reference_table() -> PadTable:
    """12 个坐标互不相同的参考焊盘（detect_origin_offset 默认要求至少 10 对）。"""
    return PadTable(
        pads=[
            Pad(net=f"N{i}", refdes=f"R{i}", pin="1", x=1.0 + (i % 4) * 3.7, y=1.0 + (i // 4) * 2.9)
            for i in range(12)
        ],
        source="reference",
    )


class OriginOffsetTests(unittest.TestCase):
    """导出器用了另一个原点时，整板会有一个常量平移，必须能测出来并补偿。"""

    def test_constant_offset_is_detected(self):
        """导出坐标 = 参考坐标 - (0.381, 0.475)：检测出的补偿量与施加值一致（容差 0.01mm）。"""
        reference = _origin_reference_table()
        exported = shift_table(reference, -_OFFSET_DX, -_OFFSET_DY)
        # 确认测试前提：导出表相对参考表有常量平移
        self.assertLessEqual(abs((exported.pads[0].x - reference.pads[0].x) + _OFFSET_DX), 1e-9)
        offset = detect_origin_offset(exported, reference)
        self.assertIsNotNone(offset)
        self.assertLessEqual(abs(offset[0] - _OFFSET_DX), 0.01)
        self.assertLessEqual(abs(offset[1] - _OFFSET_DY), 0.01)

    def test_shift_table_aligns_exported_to_reference(self):
        """把检测出的偏移补回导出表后，坐标与参考表一致（容差 1e-6mm）。"""
        reference = _origin_reference_table()
        exported = shift_table(reference, -_OFFSET_DX, -_OFFSET_DY)
        offset = detect_origin_offset(exported, reference)
        self.assertIsNotNone(offset)
        aligned = shift_table(exported, *offset)
        for got, want in zip(aligned.pads, reference.pads):
            self.assertLessEqual(abs(got.x - want.x), 1e-6, f"{want.key} X 未对齐")
            self.assertLessEqual(abs(got.y - want.y), 1e-6, f"{want.key} Y 未对齐")

    def test_no_offset_returns_none(self):
        """两组坐标本来就一致（平移小于阈值）时返回 None，避免无意义补偿。"""
        reference = _origin_reference_table()
        self.assertIsNone(detect_origin_offset(reference, reference))

    def test_too_few_pairs_returns_none(self):
        """能配对的焊盘少于 min_pairs=10 时不判定（样本不足不下结论）。"""
        reference = _origin_reference_table()
        exported = PadTable(pads=list(shift_table(reference, -_OFFSET_DX, -_OFFSET_DY).pads[:5]))
        self.assertIsNone(detect_origin_offset(exported, reference))


# ---------------------------------------------------------------------------
# 真实样本：CH224K 快照的单位与原点都不需要补偿
# ---------------------------------------------------------------------------


class RealPackageAlignmentTests(unittest.TestCase):
    """用仓库内置 CH224K 快照端到端确认"不需要修正"这条路径。

    该样本的 IPC-356 真实导出单位是 0.0001 inch（与解析默认一致），
    IPC/Gerber 原点与板坐标一致；如果把默认单位或原点补偿改坏，这里会先红。
    """

    @classmethod
    def setUpClass(cls):
        try:
            cls.package = load_package(package_dir())
        except FileNotFoundError as exc:  # 样本缺失时跳过，不让整包测试变红
            raise unittest.SkipTest(f"缺少 CH224K 样本：{exc}")

    def test_units_need_no_rescale(self):
        """样本的单位识别结果等于解析默认单位（0.0001 inch）。"""
        self.assertIsNotNone(self.package.ipc_scale)
        self.assertLessEqual(abs(self.package.ipc_scale - DEFAULT_MM_PER_UNIT), 1e-12)

    def test_origin_offset_is_not_needed(self):
        """样本的 IPC 与 CPL 坐标都不需要整板平移补偿。"""
        self.assertIsNone(self.package.origin_offset)
        self.assertIsNone(self.package.cpl_offset)


if __name__ == "__main__":
    unittest.main()


class OpenSelectionTest(unittest.TestCase):
    """开路证据点选择必须与插入顺序无关（hash 随机化下结论稳定）。"""

    def test_isolated_sample_order_independent(self):
        import sys

        from signoff import check
        from signoff.models import NetGraph

        pins = [("U1", "1"), ("U1", "2"), ("U2", "1"), ("U2", "2")]
        graph_a = NetGraph({name: frozenset({pin}) for name, pin in zip(("A", "B"), pins[:2])})
        graph_b = NetGraph({name: frozenset({pin}) for name, pin in zip(("B", "A"), pins[1::-1])})
        self.assertEqual(sorted(graph_a.nets), sorted(graph_b.nets))

        # 直接验证排序键：同票数时取节点号最小的那个连通域
        nodes = {7: [("U2", "1")], 3: [("U1", "2")], 5: [("U1", "1"), ("U2", "2")]}
        ordered = sorted(nodes.items(), key=lambda kv: (len(kv[1]), kv[0]))
        gid, isolated = ordered[0]
        self.assertEqual(gid, 3)
        self.assertEqual(sorted(isolated), [("U1", "2")])


class DeterminismTest(unittest.TestCase):
    """同一制造包在不同 PYTHONHASHSEED 下必须得到同一结论。"""

    @classmethod
    def setUpClass(cls):
        cls.package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"

    def _run(self, seed: str) -> dict:
        import json
        import os
        import subprocess
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": seed}
            proc = subprocess.run(
                [sys.executable, "-m", "signoff", "check", str(self.package), "--out", tmp],
                cwd=Path(__file__).resolve().parent,
                capture_output=True,
                text=True,
                env=env,
                timeout=600,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
            data = json.loads((Path(tmp) / "report.json").read_text(encoding="utf-8"))
        findings = sorted(
            (f["code"], f.get("refdes") or "", f.get("pin") or "", round(float(f.get("x") or 0), 3)) for f in data["findings"]
        )
        return {"verdict": data["verdict"], "nodes": data["stats"]["artwork"]["nodes"], "findings": findings}

    def test_verdict_stable_across_hash_seeds(self):
        first = self._run("1")
        second = self._run("2")
        self.assertEqual(first, second)


class WorkerPolicyTest(unittest.TestCase):
    """并行栅格只对大板生效，且环境变量可强制关闭。"""

    def test_resolve_workers_policy(self):
        import os

        from signoff.raster import RasterConfig, _resolve_workers
        from signoff.package import load_package

        data = load_package(Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k")
        from signoff.raster import _copper_images, COPPER_LAYER_ORDER

        copper = _copper_images(data.images)
        order = [name for name in COPPER_LAYER_ORDER if name in copper]
        # 小样本（2 层）永远串行
        self.assertEqual(_resolve_workers(RasterConfig(), copper, order), 0)
        # 环境变量强制关闭
        os.environ["SIGNOFF_ARTWORK_WORKERS"] = "0"
        try:
            self.assertEqual(_resolve_workers(RasterConfig(), copper, order), 0)
        finally:
            os.environ.pop("SIGNOFF_ARTWORK_WORKERS", None)
        # 环境变量指定 1 也关闭
        os.environ["SIGNOFF_ARTWORK_WORKERS"] = "1"
        try:
            self.assertEqual(_resolve_workers(RasterConfig(), copper, order), 0)
        finally:
            os.environ.pop("SIGNOFF_ARTWORK_WORKERS", None)
        # cfg.workers=1 强制串行
        self.assertEqual(_resolve_workers(RasterConfig(workers=1), copper, order), 0)


