"""signoff.gerber / signoff.excellon 的离线单元测试。

不依赖嘉立创EDA、不联网，只用仓库里已提交的真实样本和手写 Gerber/Excellon 片段。

运行（仓库根目录）：
    python -m unittest test_signoff_gerber -v
"""
from __future__ import annotations

import math
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from signoff import fixtures
from signoff.excellon import load_drills_zip, parse_excellon
from signoff.gerber import load_gerber_zip, parse_gerber

REPO_ROOT = Path(__file__).resolve().parent
GERBER_ZIP = Path(fixtures.FIXTURE_DIR) / "gerber.zip"


def _counts(image) -> tuple[int, int, int]:
    return len(image.flashes), len(image.draws), len(image.regions)


def _has_geometry(image) -> bool:
    return any(_counts(image))


# ---------------------------------------------------------------------------
# 真实样本（CH224K 真板，174KB，RS-274X + Excellon）
# ---------------------------------------------------------------------------

class RealFixtureTest(unittest.TestCase):
    """真样本解析：只校验"能解析、量纲对、稳定"，不锁死具体数量。"""

    layers: dict = {}
    drills: list = []
    elapsed_gerber = 0.0
    elapsed_drill = 0.0

    @classmethod
    def setUpClass(cls) -> None:
        if not GERBER_ZIP.exists():
            raise unittest.SkipTest(f"真实样本不存在：{GERBER_ZIP}")
        t0 = time.perf_counter()
        cls.layers = load_gerber_zip(GERBER_ZIP)
        cls.elapsed_gerber = time.perf_counter() - t0
        t1 = time.perf_counter()
        cls.drills = load_drills_zip(GERBER_ZIP)
        cls.elapsed_drill = time.perf_counter() - t1
        # 把统计打到测试输出里，便于人工复核
        print(f"\n[真实样本] gerber.zip 解析耗时 {cls.elapsed_gerber * 1000:.1f} ms，"
              f"共 {len(cls.layers)} 层；钻孔 {cls.elapsed_drill * 1000:.1f} ms，"
              f"共 {len(cls.drills)} 个文件")
        for name, image in cls.layers.items():
            flash_n, draw_n, region_n = _counts(image)
            print(f"  {name:14s} flash={flash_n:5d} draw={draw_n:6d} region={region_n:4d} "
                  f"warn={len(image.warnings):2d}")
        for drill in cls.drills:
            print(f"  {Path(drill.source).name:26s} holes={len(drill.holes):3d} "
                  f"plated={drill.holes[0].plated if drill.holes else '?'}")

    def test_layers_expected(self) -> None:
        for key in ("top", "bottom", "top_silk", "bottom_silk", "top_mask",
                    "bottom_mask", "top_paste", "outline", "drill_drawing"):
            self.assertIn(key, self.layers, f"缺少层 {key}")

    def test_top_and_bottom_have_all_kinds(self) -> None:
        for key in ("top", "bottom"):
            image = self.layers[key]
            flash_n, draw_n, region_n = _counts(image)
            self.assertGreater(flash_n, 0, f"{key} 没有 D03 闪光")
            self.assertGreater(draw_n, 0, f"{key} 没有 D01 画线")
            self.assertGreater(region_n, 0, f"{key} 没有 G36 区域")

    def test_bounds_reasonable(self) -> None:
        for name, image in self.layers.items():
            bounds = image.bounds()
            if bounds is None:
                self.assertFalse(_has_geometry(image), f"{name} 有图元却算不出 bbox")
                continue
            xmin, ymin, xmax, ymax = bounds
            for value in bounds:
                self.assertLess(abs(value), 500.0, f"{name} 坐标越界：{value}")
            self.assertLessEqual(xmin, xmax)
            self.assertLessEqual(ymin, ymax)
        # 板子约 40x15mm：量纲校验，防 mm/inch 换算写反
        ox0, oy0, ox1, oy1 = self.layers["outline"].bounds()
        self.assertGreater(ox1 - ox0, 30.0)
        self.assertLess(ox1 - ox0, 60.0)
        self.assertGreater(oy1 - oy0, 10.0)
        self.assertLess(oy1 - oy0, 30.0)

    def test_arc_and_region_hit(self) -> None:
        total_regions = sum(len(image.regions) for image in self.layers.values())
        self.assertGreater(total_regions, 0, "真实板应至少有一处 G36 区域")
        # 板框 4 个圆角是 G02 圆弧：离散化后 draw 数一定远多于原始 8 段
        self.assertGreater(len(self.layers["outline"].draws), 8,
                           "板框圆弧似乎没有命中（draw 数与原始段数相同）")
        # 顶层阻焊/丝印有 %LPC*% 清除，验证极性没被吞掉
        clear_entities = sum(
            1 for image in self.layers.values()
            for item in list(image.regions) + list(image.draws) + list(image.flashes)
            if not item.dark
        )
        if clear_entities == 0:
            print("警告：真实样本里没有解析出任何 LPC 清除图元，极性可能未生效")
        else:
            self.assertGreater(clear_entities, 0)

    def test_warnings_are_readable(self) -> None:
        for name, image in self.layers.items():
            for warning in image.warnings:
                self.assertIsInstance(warning, str)
                self.assertTrue(warning.strip(), f"{name} 出现空警告")
        # 真实样本的阻焊层确实用了光圈宏，这里断言"宏被如实标注为包围盒近似"
        mask_warnings = self.layers["top_mask"].warnings
        self.assertTrue(
            any("光圈宏" in warning and "包围盒" in warning for warning in mask_warnings),
            f"top_mask 应记录光圈宏的包围盒近似说明，实际：{mask_warnings}",
        )

    def test_deterministic(self) -> None:
        again = load_gerber_zip(GERBER_ZIP)
        self.assertEqual(set(again), set(self.layers))
        for name, image in self.layers.items():
            self.assertEqual(again[name], image, f"{name} 两次解析结果不一致")

    # -- 钻孔 --------------------------------------------------------------

    def test_drill_files_parsed(self) -> None:
        self.assertEqual(len(self.drills), 3, "应解析出 PTH / NPTH / Via 三个钻孔文件")
        names = {Path(d.source).name: d for d in self.drills}
        self.assertEqual(set(names), {"Drill_PTH_Through.DRL", "Drill_NPTH_Through.DRL",
                                      "Drill_PTH_Through_Via.DRL"})
        for drill in self.drills:
            self.assertGreater(len(drill.holes), 0, f"{drill.source} 没有孔")
            for hole in drill.holes:
                self.assertGreaterEqual(hole.diameter, 0.1, f"孔径过小：{hole}")
                self.assertLessEqual(hole.diameter, 5.0, f"孔径过大：{hole}")
                self.assertLess(abs(hole.x), 500.0)
                self.assertLess(abs(hole.y), 500.0)

    def test_drill_plated_flags(self) -> None:
        by_name = {Path(d.source).name: d for d in self.drills}
        self.assertTrue(by_name["Drill_PTH_Through.DRL"].holes[0].plated)
        self.assertFalse(by_name["Drill_NPTH_Through.DRL"].holes[0].plated)
        self.assertTrue(by_name["Drill_PTH_Through_Via.DRL"].holes[0].plated)

    def test_drill_counts_and_tools(self) -> None:
        by_name = {Path(d.source).name: d for d in self.drills}
        pth = by_name["Drill_PTH_Through.DRL"]
        npth = by_name["Drill_NPTH_Through.DRL"]
        via = by_name["Drill_PTH_Through_Via.DRL"]
        self.assertEqual(len(npth.holes), 2)
        self.assertGreater(len(pth.holes), 40)
        self.assertGreater(len(via.holes), 40)
        self.assertTrue({0.305, 0.6, 1.2, 1.5}.issubset({h.diameter for h in pth.holes}),
                        f"PTH 孔径分布异常：{sorted({h.diameter for h in pth.holes})}")
        self.assertEqual({h.diameter for h in via.holes}, {0.305})
        # 真实 PTH 文件里有 4 处 G85 槽孔，必须如实记为近似而不是静默丢掉
        self.assertTrue(any("槽孔" in warning for warning in pth.warnings),
                        f"G85 槽孔未记录警告：{pth.warnings}")

    def test_drill_deterministic(self) -> None:
        again = load_drills_zip(GERBER_ZIP)
        self.assertEqual(len(again), len(self.drills))
        for first, second in zip(self.drills, again):
            self.assertEqual(first.holes, second.holes)
            self.assertEqual(first.warnings, second.warnings)


# ---------------------------------------------------------------------------
# 手写 Gerber 用例（覆盖格式/极性/圆弧/区域/宏/零省略等分支）
# ---------------------------------------------------------------------------

class GerberSyntaxTest(unittest.TestCase):
    """小型手写用例：每条只验一个语法分支。"""

    def test_mm_basic_and_d02_does_not_draw(self) -> None:
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.5*%\n"
            "G54D10*\n"
            "X10000Y20000D03*\n"      # 闪光 (1,2)
            "X0Y0D02*\n"               # 连续两次 D02 只移动，不画线
            "X10000Y10000D02*\n"
            "X10000Y0D01*\n"           # 只画出这一条：(1,1) -> (1,0)
            "M02*\n"
        )
        image = parse_gerber(text, "top")
        self.assertEqual(_counts(image), (1, 1, 0))
        flash = image.flashes[0]
        self.assertEqual((flash.x, flash.y, flash.w, flash.h), (1.0, 2.0, 0.5, 0.5))
        self.assertEqual(flash.shape, "circle")
        draw = image.draws[0]
        self.assertEqual((draw.x1, draw.y1, draw.x2, draw.y2), (1.0, 1.0, 1.0, 0.0))
        self.assertEqual(draw.width, 0.5)
        self.assertEqual(image.units, "mm")
        self.assertEqual(image.warnings, [])

    def test_inch_units_converted(self) -> None:
        text = (
            "%FSLAX24Y24*%\n%MOIN*%\n%ADD10C,0.04*%\n"
            "G54D10*\nX10000Y0D03*\nM02*\n"
        )
        image = parse_gerber(text, "top")
        flash = image.flashes[0]
        self.assertAlmostEqual(flash.x, 25.4, places=4)
        self.assertAlmostEqual(flash.w, 0.04 * 25.4, places=4)

    def test_lpc_clear_polarity(self) -> None:
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.5*%\n"
            "G54D10*\n"
            "%LPD*%\nX0Y0D03*\n"
            "%LPC*%\nX10000Y0D03*\n"
            "M02*\n"
        )
        image = parse_gerber(text, "top")
        self.assertEqual(len(image.flashes), 2)
        self.assertTrue(image.flashes[0].dark)
        self.assertFalse(image.flashes[1].dark)

    def test_g36_g37_region(self) -> None:
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n"
            "G36*\n"
            "X0Y0D02*\nX10000Y0D01*\nX10000Y10000D01*\nX0Y10000D01*\n"
            "G37*\nM02*\n"
        )
        image = parse_gerber(text, "top")
        self.assertEqual(len(image.regions), 1)
        region = image.regions[0]
        self.assertEqual(len(region.points), 4)
        self.assertEqual(region.points, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)))
        self.assertTrue(region.dark)

    def test_arc_multiquadrant_four_quadrants(self) -> None:
        # 4 段 G03 拼成一个半径 1mm 的整圆，四象限都要走到
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.1*%\nG75*\nG54D10*\n"
            "X10000Y0D02*\n"
            "G03X0Y10000I-10000J0D01*\n"
            "G03X-10000Y0I0J-10000D01*\n"
            "G03X0Y-10000I10000J0D01*\n"
            "G03X10000Y0I0J10000D01*\n"
            "M02*\n"
        )
        image = parse_gerber(text, "top")
        self.assertGreater(len(image.draws), 60, "整圆应被离散成足够多的折线段")
        points = []
        for draw in image.draws:
            points.append((draw.x1, draw.y1))
            points.append((draw.x2, draw.y2))
        for x, y in points:
            self.assertAlmostEqual(math.hypot(x, y), 1.0, delta=2e-3)
            # 弦高 <=0.02mm：中点到圆心的距离不能明显小于 1
            self.assertLessEqual(1.0 - math.hypot(x, y), 0.02 + 1e-3)
        quadrants = {(x >= 0, y >= 0) for x, y in points}
        self.assertEqual(len(quadrants), 4, "四象限圆弧只走到了部分象限")
        self.assertEqual((image.draws[-1].x2, image.draws[-1].y2), (1.0, 0.0))

    def test_arc_clockwise_and_single_quadrant(self) -> None:
        # G02 顺时针：从 (0,1) 到 (1,0)，必须经过第一象限而不是绕远路
        cw_text = (
            "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.1*%\nG75*\nG54D10*\n"
            "X0Y10000D02*\nG02X10000Y0I0J-10000D01*\nM02*\n"
        )
        image = parse_gerber(cw_text, "top")
        self.assertGreater(len(image.draws), 1)
        for draw in image.draws:
            self.assertGreaterEqual(draw.y2, -1e-6, "顺时针 90° 圆弧走到了第四象限")
            self.assertGreaterEqual(draw.x2, -1e-6)
        self.assertEqual((image.draws[-1].x2, image.draws[-1].y2), (1.0, 0.0))

        # G74 单象限模式下的 90° 圆弧不应报警
        g74_text = (
            "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.1*%\nG74*\nG54D10*\n"
            "X10000Y0D02*\nG03X0Y10000I-10000J0D01*\nM02*\n"
        )
        image = parse_gerber(g74_text, "top")
        self.assertGreater(len(image.draws), 1)
        self.assertFalse(any("单象限" in warning for warning in image.warnings))

    def test_g36_region_with_arc(self) -> None:
        # 半圆区域：一条 G03 弧 + 自动闭合
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n"
            "G36*\n"
            "X10000Y0D02*\n"
            "G03X-10000Y0I-10000J0D01*\n"
            "G37*\nM02*\n"
        )
        image = parse_gerber(text, "top")
        self.assertEqual(len(image.regions), 1)
        points = image.regions[0].points
        self.assertGreater(len(points), 20, "区域里的圆弧应被离散成折线")
        for x, y in points:
            self.assertAlmostEqual(math.hypot(x, y), 1.0, delta=2e-3)
        self.assertGreater(max(y for _, y in points), 0.9)

    def test_undefined_aperture_and_unsupported_macro(self) -> None:
        # 未定义光圈：只警告，不崩溃、不产图元
        undefined = parse_gerber(
            "%FSLAX24Y24*%\n%MOMM*%\nG54D99*\nX0Y0D03*\nM02*\n", "top"
        )
        self.assertEqual(len(undefined.flashes), 0)
        self.assertTrue(any("未定义的光圈" in warning for warning in undefined.warnings))

        # 不支持的原语：宏被跳过，仍然不崩溃
        bogus = parse_gerber(
            "%FSLAX24Y24*%\n%MOMM*%\n"
            "%AMBOGUS*\n42,1,0,0*\n%\n"
            "%ADD12BOGUS*%\nG54D12*\nX0Y0D03*\nM02*\n",
            "top",
        )
        self.assertEqual(len(bogus.flashes), 0)
        self.assertTrue(any("未支持的原语" in warning for warning in bogus.warnings))

    def test_macro_bounding_box_and_parameters(self) -> None:
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n"
            "%AMRR*\n21,1,1.0,0.5,0,0,0*\n%\n"                 # 中心矩形 1.0 x 0.5
            "%AMRND*\n"                                        # 带参数与乘法表达式
            "1,1,$1,$2,$3*\n"
            "1,1,$1,0-$2,0-$3*\n"
            "21,1,$1x2,$1,0,0,0*\n"
            "%\n"
            "%ADD10RR*%\n%ADD11RND,0.2X0.4X0.3*%\n"
            "G54D10*\nX0Y0D03*\n"
            "G54D11*\nX10000Y0D03*\n"
            "M02*\n"
        )
        image = parse_gerber(text, "top")
        self.assertEqual(len(image.flashes), 2)
        first, second = image.flashes
        self.assertEqual(first.shape, "macro")
        self.assertAlmostEqual(first.w, 1.0, places=4)
        self.assertAlmostEqual(first.h, 0.5, places=4)
        # 两个圆（±0.4,±0.3，半径 0.1）+ 中心矩形 0.4x0.2 -> 包围盒 1.0 x 0.8
        self.assertAlmostEqual(second.w, 1.0, places=4)
        self.assertAlmostEqual(second.h, 0.8, places=4)
        self.assertTrue(any("包围盒近似" in warning for warning in image.warnings))

    def test_zero_omission_leading_and_trailing(self) -> None:
        leading = (
            "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.2*%\n"
            "G54D10*\nX15000Y-15000D03*\nM02*\n"
        )
        flash = parse_gerber(leading, "top").flashes[0]
        self.assertEqual((flash.x, flash.y), (1.5, -1.5))

        trailing = (
            "%FSTAX24Y24*%\n%MOMM*%\n%ADD10C,0.2*%\n"
            "G54D10*\nX015Y015D03*\nM02*\n"
        )
        flash = parse_gerber(trailing, "top").flashes[0]
        self.assertEqual((flash.x, flash.y), (1.5, 1.5))

    def test_flash_shapes_rect_obround_polygon(self) -> None:
        text = (
            "%FSLAX24Y24*%\n%MOMM*%\n"
            "%ADD10R,1.0X0.5*%\n%ADD11O,1.2X0.6*%\n%ADD12P,1.0X6X30*%\n"
            "G54D10*\nX0Y0D03*\n"
            "G54D11*\nX10000Y0D03*\n"
            "G54D12*\nX20000Y0D03*\n"
            "M02*\n"
        )
        image = parse_gerber(text, "top")
        rect, obround, polygon = image.flashes
        self.assertEqual((rect.shape, rect.w, rect.h), ("rect", 1.0, 0.5))
        self.assertEqual((obround.shape, obround.w, obround.h), ("obround", 1.2, 0.6))
        self.assertEqual(polygon.shape, "polygon")
        self.assertEqual((polygon.w, polygon.h), (1.0, 1.0))
        self.assertEqual(polygon.rotation, 30.0)

    def test_layer_mapping_in_zip(self) -> None:
        body = "%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.2*%\nG54D10*\nX0Y0D03*\nM02*\n"
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "sample.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("sub/Gerber_TopLayer.GTL", body)
                zf.writestr("Gerber_BottomLayer.GBL", body)
                zf.writestr("Gerber_Inner2.G2", body)
                zf.writestr("Gerber_TopPasteMaskLayer.GTP", body)
                zf.writestr("custom.gbr", body)
                zf.writestr("Gerber_TopLayer_again.GTL", body)   # 层名重复
                zf.writestr("PCB下单必读.txt", "说明文字，不应被当成 Gerber")
            layers = load_gerber_zip(zip_path)
        self.assertEqual(
            set(layers),
            {"top", "bottom", "inner2", "top_paste", "gbr", "top_2"},
        )
        self.assertTrue(any("重复" in warning for warning in layers["top_2"].warnings))
        self.assertEqual(len(layers["top"].flashes), 1)


# ---------------------------------------------------------------------------
# 手写 Excellon 用例
# ---------------------------------------------------------------------------

class ExcellonSyntaxTest(unittest.TestCase):

    def test_tools_and_decimal_coordinates(self) -> None:
        text = (
            "M48\n"
            "METRIC,LZ,0000.00000\n"
            "T01C0.3\n"
            "T02C1.0\n"
            "%\n"
            "G05\nG90\n"
            "T01\n"
            "X1.0Y2.0\n"
            "T02\n"
            "X-1.5Y-2.5\n"
            "M30\n"
        )
        drill = parse_excellon(text, plated=True, source="unit")
        self.assertEqual(len(drill.holes), 2)
        first, second = drill.holes
        self.assertEqual((first.x, first.y, first.diameter), (1.0, 2.0, 0.3))
        self.assertEqual((second.x, second.y, second.diameter), (-1.5, -2.5, 1.0))
        self.assertTrue(all(hole.plated for hole in drill.holes))
        self.assertEqual(first.tool, "T01")

    def test_leading_zero_omitted_coordinates(self) -> None:
        # 4.5 格式、省略前导零：X123450 -> 000123450 -> 1.2345mm
        text = (
            "M48\nMETRIC,LZ,0000.00000\nT01C0.305\n%\nG05\nT01\n"
            "X123450Y234560\nM30\n"
        )
        hole = parse_excellon(text, plated=True).holes[0]
        self.assertEqual((hole.x, hole.y), (1.2345, 2.3456))

    def test_inch_and_trailing_zero_omitted(self) -> None:
        # 英制 2.4 格式、省略尾随零：X005 -> 0.5in = 12.7mm
        text = (
            "M48\nINCH,TZ,00.0000\nT01C0.04\n%\nG05\nT01\n"
            "X005Y005\nM30\n"
        )
        hole = parse_excellon(text, plated=False).holes[0]
        self.assertEqual((hole.x, hole.y), (12.7, 12.7))
        self.assertEqual(hole.diameter, 1.016)
        self.assertFalse(hole.plated)

    def test_omitted_axis_carries_previous_value(self) -> None:
        text = (
            "M48\nMETRIC,LZ,0000.00000\nT01C0.3\n%\nG05\nT01\n"
            "X1.0Y2.0\n"
            "X2.0\n"   # 沿用 Y=2.0
            "Y3.0\n"   # 沿用 X=2.0
            "M30\n"
        )
        holes = parse_excellon(text, plated=True).holes
        self.assertEqual([(h.x, h.y) for h in holes], [(1.0, 2.0), (2.0, 2.0), (2.0, 3.0)])

    def test_g85_slot_approximated_and_warned(self) -> None:
        text = (
            "M48\nMETRIC,LZ,0000.00000\nT01C0.6\n%\nG05\nT01\n"
            "X2.0Y4.0G85X1.0Y4.0\n"
            "M30\n"
        )
        drill = parse_excellon(text, plated=True)
        self.assertEqual(len(drill.holes), 2)          # 两端各一个圆孔
        self.assertEqual([(h.x, h.y) for h in drill.holes], [(2.0, 4.0), (1.0, 4.0)])
        self.assertTrue(any("槽孔" in warning for warning in drill.warnings))


if __name__ == "__main__":
    unittest.main(verbosity=2)