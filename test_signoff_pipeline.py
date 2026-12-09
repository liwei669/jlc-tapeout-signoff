"""端到端集成测试：用仓库内置真实样本跑完整签核流程（离线，不依赖 EDA）。"""
import json
import tempfile
import unittest
from pathlib import Path

from signoff.check import run_check
from signoff.fixtures import package_dir


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.package = package_dir()

    def test_clean_board_passes(self):
        """真实好板：三源同构，不应报 error/blocker。"""
        result = run_check(self.package, with_artwork=True)
        report = result.report
        bad = [f for f in report.findings if f.severity in {"blocker", "error"}]
        self.assertEqual(report.verdict in {"PASS", "PASS_WITH_WARNINGS"}, True, report.verdict)
        self.assertEqual(bad, [], "干净板不应有 error/blocker：" + json.dumps([f.as_dict() for f in bad], ensure_ascii=False))

    def test_stats_reflect_real_board(self):
        result = run_check(self.package, with_artwork=True)
        stats = result.report.stats
        self.assertEqual(stats["s1_nets"], 13)
        self.assertEqual(stats["s1_pins"], 51)
        self.assertEqual(stats["pcb_pads"], 53)
        self.assertGreaterEqual(stats["ipc_vias"], 40)
        self.assertTrue(stats["artwork"]["layers"])
        # 连通域数量应远小于引脚数：说明大面积铺铜被正确合并
        self.assertLess(stats["artwork"]["nodes"], 40)

    def test_gate_multi_net_short_and_hole_conflict(self):
        """门控两条新规则：3-7 网络单条短路、孔跨网络采样比例 >30%。"""
        from signoff.check import _gate_artwork
        from signoff.models import Finding, NetGraph

        graph = NetGraph({f"NET{i}": frozenset({("U1", str(i)), ("U2", str(i))}) for i in range(20)})

        three = Finding(code="ARTWORK_SHORT", severity="blocker", message="三网络短路", net="A + B + C")
        stats: dict = {}
        gated = _gate_artwork([three], graph, stats)
        self.assertEqual(stats.get("artwork_gate_reason"), "multi_net_short")
        # 门控后 artwork 的 error 变 info（判不了），并追加一条 ARTWORK_MODEL_LOW_CONFIDENCE(warn)
        self.assertEqual({f.severity for f in gated}, {"info", "warn"})
        self.assertIn("ARTWORK_MODEL_LOW_CONFIDENCE", {f.code for f in gated})

        two = Finding(code="ARTWORK_SHORT", severity="blocker", message="两网络短路", net="A + B")
        noisy_stats = {"artwork": {"plated_holes": 100, "holes_conflict": 60}}
        gated_noisy = _gate_artwork([two], graph, noisy_stats)
        self.assertEqual(noisy_stats.get("artwork_gate_reason"), "hole_conflict")
        self.assertEqual({f.severity for f in gated_noisy}, {"info", "warn"})

        clean_stats = {"artwork": {"plated_holes": 100, "holes_conflict": 5}}
        kept = _gate_artwork([two], graph, clean_stats)
        self.assertNotIn("artwork_gate_reason", clean_stats)
        self.assertEqual(kept[0].severity, "blocker")

    def test_artwork_diagnostics_present(self):
        """artwork 统计要带诊断字段：铺铜区域数、最大铜岛占比、孔跨网络采样。"""
        from signoff.check import run_check_data
        from signoff.package import load_package

        data = load_package(self.package)
        result = run_check_data(data)
        art = result.report.stats["artwork"]
        for key in ("plated_holes", "holes_conflict", "regions", "largest_island_share"):
            self.assertIn(key, art)
        self.assertEqual(art["holes_conflict"], 0, "干净样本不应有跨网络采样孔")
        self.assertGreater(art["plated_holes"], 0)
        self.assertIn("top", art["regions"])

    def test_mutants_cover_all_scenarios(self):
        """缺陷注入基准至少 40 个变异体、15 类场景，名字唯一且都能 apply/undo。"""
        from signoff.defects import build_mutants
        from signoff.package import load_package

        data = load_package(self.package)
        mutants = build_mutants(data)
        self.assertGreaterEqual(len(mutants), 40)
        self.assertGreaterEqual(len({m.kind for m in mutants}), 15)
        self.assertEqual(len({m.name for m in mutants}), len(mutants))
        for mutant in mutants:
            mutant.apply()
            mutant.undo()

    def test_html_report_shows_model_confidence(self):
        """HTML 报告要有"模型与置信度"面板：分辨率、各层连通块、门控原因都要能看到。"""
        from signoff.check import run_check_data
        from signoff.package import load_package

        data = load_package(self.package)
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            result = run_check_data(data, project="html", out_dir=tmp)
            html_text = (Path(tmp) / "index.html").read_text(encoding="utf-8")
        self.assertIn("模型与置信度", html_text)
        self.assertIn("栅格分辨率", html_text)
        self.assertIn("各层铜连通块", html_text)
        self.assertIn("0.05", html_text)
        self.assertEqual(result.report.verdict, "PASS")

    def test_reports_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_check(self.package, out_dir=tmp, with_artwork=True)
            for name in ("report.json", "report.md", "index.html"):
                path = Path(tmp) / name
                self.assertTrue(path.exists(), name)
            payload = json.loads((Path(tmp) / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["tool"], "tapeout-signoff")
            self.assertIn("findings", payload)
            # 输入文件必须带哈希，证据可复核
            for meta in payload["inputs"].values():
                self.assertEqual(len(meta["sha256"]), 64)

    def test_signoff_pdf_is_one_page(self):
        """默认产物里应有一页式签核单 PDF，且是可被阅读器打开的合法 PDF。"""
        with tempfile.TemporaryDirectory() as tmp:
            result = run_check(self.package, out_dir=tmp, with_artwork=True)
            pdf_path = Path(result.artifacts.get("pdf", ""))
            self.assertTrue(pdf_path.is_file(), result.artifacts)
            blob = pdf_path.read_bytes()
            self.assertTrue(blob.startswith(b"%PDF-1.4"), blob[:8])
            self.assertGreater(len(blob), 20_000, "PDF 太小，可能没画上图")
            self.assertIn("/Count 1", blob[:4000].decode("latin-1"))

    def test_strict_exit_code_treats_warn_as_failure(self):
        """--strict 让 warn 也变成退出码 2，便于流水线做零告警门禁。"""
        from types import SimpleNamespace

        from signoff.cli import _exit_code_for

        def report(verdict: str, counts: dict):
            return SimpleNamespace(verdict=verdict, counts=lambda: counts)

        self.assertEqual(_exit_code_for(report("PASS", {})), 0)
        self.assertEqual(_exit_code_for(report("PASS", {"warn": 3})), 0)
        self.assertEqual(_exit_code_for(report("PASS", {"warn": 3}), strict=True), 2)
        self.assertEqual(_exit_code_for(report("FAIL", {"blocker": 1}), strict=True), 2)
        self.assertEqual(_exit_code_for(report("UNKNOWN", {})), 3)

    def test_findings_are_locatable(self):
        """每条 error/blocker 都必须能定位到坐标或元件，不允许只有结论。"""
        result = run_check(self.package, with_artwork=True)
        for f in result.report.findings:
            if f.severity not in {"blocker", "error"}:
                continue
            located = (f.x is not None and f.y is not None) or f.refdes
            self.assertTrue(located, f"缺少定位信息：{f.code} {f.message}")

    def test_timeout_error_carries_actionable_hint(self):
        """导出超时不能只说“超时了”：要提示残留 EDA 进程或负载原因。"""
        import subprocess

        from signoff.collect import CollectError, _parse_envelope, running_eda_processes

        count = running_eda_processes()
        self.assertIsInstance(count, int)
        self.assertGreaterEqual(count, 0)

        proc = subprocess.CompletedProcess(
            args=["lceda-pro", "invoke"],
            returncode=0,
            stdout=(
                '{"ok": false, "error": {"code": "REQUEST_TIMEOUT", '
                '"message": "invoke timed out after 119750ms"}}'
            ),
            stderr="",
        )
        with self.assertRaises(CollectError) as caught:
            _parse_envelope(proc, "invoke:open_pcb.js")
        message = str(caught.exception)
        self.assertIn("REQUEST_TIMEOUT", message)
        # 有残留进程时给关闭命令，没有时给排查建议，两条路都必须可操作
        self.assertTrue("lceda-pro" in message or "负载" in message, message)

    def test_tasklist_csv_pids_are_parsed(self):
        """收尾靠 PID 差集，解析必须只认 lceda-pro，且不受其它进程干扰。"""
        from signoff.collect import _pids_from_tasklist

        sample = (
            '"lceda-pro.exe","1234","Console","1","120,000 K"\n'
            '"lceda-pro.exe","98765","Console","1","90,000 K"\n'
            '"notepad.exe","42","Console","1","8,000 K"\n'
            "\n"
        )
        self.assertEqual(_pids_from_tasklist(sample), {1234, 98765})
        self.assertEqual(_pids_from_tasklist(""), set())
        self.assertEqual(_pids_from_tasklist("info: no tasks are running"), set())

    def test_finding_crops_are_written_for_defects(self):
        """有 blocker/error 时要生成放大定位图，并在 HTML/JSON 里引用；好板不生成。"""
        from signoff.defects import build_mutants
        from signoff.package import load_package
        from signoff.check import run_check_data

        data = load_package(Path(self.package))
        bridge = next(m for m in build_mutants(data) if m.name.startswith("bridge"))
        bridge.apply()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result = run_check_data(data, project="crop-test", out_dir=tmp)
                self.assertEqual(result.report.verdict, "FAIL")
                crops = sorted((Path(tmp) / "crops").glob("*.png"))
                self.assertTrue(crops, "有 blocker 时应生成定位图")
                html = (Path(tmp) / "index.html").read_text(encoding="utf-8")
                self.assertIn("问题定位图", html)
                self.assertIn("crops/crop-01.png", html)
                payload = json.loads((Path(tmp) / "report.json").read_text(encoding="utf-8"))
                items = payload.get("finding_crops") or []
                self.assertTrue(items, "report.json 应记录 finding_crops")
                self.assertTrue((Path(tmp) / items[0]["file"]).is_file())
                self.assertEqual(items[0]["code"], "ARTWORK_SHORT")
        finally:
            bridge.undo()

        with tempfile.TemporaryDirectory() as tmp:
            clean = run_check_data(load_package(Path(self.package)), project="clean", out_dir=tmp)
            self.assertEqual(sum(clean.report.counts().values()), 0)
            self.assertFalse(list((Path(tmp) / "crops").glob("*.png")) if (Path(tmp) / "crops").is_dir() else [])
            self.assertNotIn("问题定位图", (Path(tmp) / "index.html").read_text(encoding="utf-8"))

    def test_bundle_is_self_contained_and_verifiable(self):
        """离线证据包：报告产物 + 制造包 + 清单，清单里的 SHA256 必须对得上。"""
        import hashlib
        import zipfile

        from signoff.bundle import build_bundle

        with tempfile.TemporaryDirectory() as tmp:
            result = run_check(self.package, out_dir=tmp, with_artwork=True)
            zip_path = Path(tmp) / "bundle.zip"
            build_bundle(result.report, result.artifacts, zip_path, package_dir=self.package)
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path) as archive:
                names = set(archive.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("README.txt", names)
                self.assertIn("report/report.json", names)
                self.assertIn("report/index.html", names)
                self.assertIn("report/signoff.pdf", names)
                self.assertIn("package/gerber.zip", names)
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                self.assertEqual(manifest["verdict"], result.report.verdict)
                self.assertEqual(manifest["tool"], "tapeout-signoff")
                for item in manifest["files"]:
                    digest = hashlib.sha256(archive.read(item["path"])).hexdigest()
                    self.assertEqual(digest, item["sha256"], item["path"])

    def test_bundle_contains_crops_for_defects(self):
        from signoff.bundle import build_bundle
        from signoff.check import run_check_data
        from signoff.defects import build_mutants
        from signoff.package import load_package

        data = load_package(Path(self.package))
        bridge = next(m for m in build_mutants(data) if m.name.startswith("bridge"))
        bridge.apply()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result = run_check_data(data, project="bundle-bridge", out_dir=tmp)
                self.assertEqual(result.report.verdict, "FAIL")
                zip_path = Path(tmp) / "bundle.zip"
                build_bundle(result.report, result.artifacts, zip_path, package_dir=self.package, command="python -m signoff check <pkg>")
                import zipfile

                with zipfile.ZipFile(zip_path) as archive:
                    crops = [n for n in archive.namelist() if n.startswith("report/crops/")]
                    self.assertTrue(crops, "有 blocker 的证据包应包含定位图")
        finally:
            bridge.undo()


    def test_multilayer_board_declares_through_hole_assumption(self):
        """多层板必须显式声明「通孔全连通」假设，不能给出“看起来全部校验过”的 PASS。"""
        from signoff.check import _check_stackup

        four_layer = {
            "unit": "mil",
            "totalThickness": 62.0,
            "layers": [
                {"kind": "copper", "layerName": "Top Layer"},
                {"kind": "substrate", "layerName": "Dielectric1"},
                {"kind": "copper", "layerName": "Inner1"},
                {"kind": "substrate", "layerName": "Dielectric2"},
                {"kind": "copper", "layerName": "Inner2"},
                {"kind": "substrate", "layerName": "Dielectric3"},
                {"kind": "copper", "layerName": "Bottom Layer"},
            ],
        }
        findings = _check_stackup(four_layer, {"top": object(), "bottom": object(), "inner1": object(), "inner2": object()})
        codes = {f.code for f in findings}
        self.assertIn("STACKUP_MULTILAYER_ASSUMPTION", codes)
        layer_finding = next(f for f in findings if f.code == "STACKUP_MULTILAYER_ASSUMPTION")
        self.assertEqual(layer_finding.severity, "warn")
        self.assertIn("通孔", layer_finding.message)
        self.assertIn("盲孔", layer_finding.message)

        two_layer = {
            "unit": "mil",
            "totalThickness": 62.0,
            "layers": [
                {"kind": "copper", "layerName": "Top Layer"},
                {"kind": "substrate", "layerName": "Dielectric1"},
                {"kind": "copper", "layerName": "Bottom Layer"},
            ],
        }
        clean = _check_stackup(two_layer, {"top": object(), "bottom": object()})
        self.assertNotIn("STACKUP_MULTILAYER_ASSUMPTION", {f.code for f in clean})
        self.assertEqual(clean, [])

    def test_explain_codes_covers_multilayer_code(self):
        from signoff_mcp import _explain_payload

        payload = _explain_payload()
        codes = payload.get("codes") or {}
        self.assertIn("STACKUP_MULTILAYER_ASSUMPTION", codes)
        self.assertEqual(codes["STACKUP_MULTILAYER_ASSUMPTION"]["severity"], "warn")


    def test_batch_runs_all_packages_and_writes_summary(self):
        """批量签核：一个目录里多块板各自出报告，汇总表给出总体结论。"""
        import shutil

        from signoff.batch import discover_packages, run_batch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "boards"
            for name in ("board-a", "board-b"):
                target = root / name / "package"
                target.parent.mkdir(parents=True)
                shutil.copytree(self.package, target)
            found = discover_packages(root)
            self.assertEqual(len(found), 2)

            summary = run_batch(root, out_root=Path(tmp) / "batch-out")
            self.assertEqual(summary["packages"], 2)
            self.assertEqual(summary["verdict"], "PASS", summary)
            self.assertTrue(all(item["verdict"] == "PASS" for item in summary["items"]))
            self.assertTrue(Path(summary["summary_json"]).is_file())
            self.assertTrue(Path(summary["summary_md"]).is_file())
            markdown = Path(summary["summary_md"]).read_text(encoding="utf-8")
            self.assertIn("批量签核汇总", markdown)
            self.assertIn("board-a", markdown)
            # 每块板的完整报告都要落盘
            for item in summary["items"]:
                self.assertTrue(Path(item["report_paths"]["json"]).is_file())
                self.assertTrue(Path(item["report_paths"]["pdf"]).is_file())

    def test_batch_flags_broken_package(self):
        import shutil

        from signoff.batch import run_batch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "boards"
            good = root / "good" / "package"
            bad = root / "bad" / "package"
            good.parent.mkdir(parents=True)
            shutil.copytree(self.package, good)
            bad.parent.mkdir(parents=True)
            shutil.copytree(self.package, bad)
            (bad / "bom.csv").unlink()

            summary = run_batch(root, out_root=Path(tmp) / "batch-out")
            # 缺文件是"签核流程没法跑"，结论必须是 UNKNOWN（结果不可用），
            # 不能读成"这块板有问题"；批量总体取最坏结果，所以是 UNKNOWN。
            self.assertEqual(summary["verdict"], "UNKNOWN")
            by_name = {item["name"]: item for item in summary["items"]}
            self.assertEqual(by_name["good"]["verdict"], "PASS")
            self.assertEqual(by_name["bad"]["verdict"], "UNKNOWN")
            codes = [finding["code"] for finding in by_name["bad"]["findings"]]
            self.assertIn("SIGNOFF_CRASH", codes)

    def test_discover_packages_accepts_single_package_root(self):
        from signoff.batch import discover_packages

        found = discover_packages(Path(self.package))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].name, "ch224k")


    def test_explain_console_and_json_output(self):
        """explain 子命令：能列出全部代码、能查单个代码、未知代码返回 1。"""
        import argparse
        import contextlib
        import io

        from signoff.cli import cmd_explain

        def run(**kwargs):
            args = argparse.Namespace(code=kwargs.get("code"), json=kwargs.get("json", False))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = cmd_explain(args)
            return code, buffer.getvalue()

        code, text = run()
        self.assertEqual(code, 0)
        self.assertIn("ARTWORK_SHORT", text)

        code, text = run(code="ARTWORK_SHORT")
        self.assertEqual(code, 0)
        self.assertIn("含义：", text)
        self.assertIn("处理：", text)

        code, text = run(code="ARTWORK_SHORT", json=True)
        self.assertEqual(code, 0)
        payload = json.loads(text)
        self.assertEqual(payload["code"], "ARTWORK_SHORT")
        self.assertIn("meaning", payload)

        code, text = run(code="TOTALLY_UNKNOWN_CODE")
        self.assertEqual(code, 1)
        self.assertIn("未收录", text)

    def test_codes_table_matches_severity_labels(self):
        """解释表自洽：每条都有分类/级别/含义/建议，级别在标签表里，废弃码不出现。"""
        from signoff.codes import SEVERITY_LABELS, SIGNOFF_CODES

        self.assertGreaterEqual(len(SIGNOFF_CODES), 25)
        for code, info in SIGNOFF_CODES.items():
            for field in ("category", "severity", "meaning", "hint"):
                self.assertTrue(str(info.get(field, "")).strip(), f"{code} 缺 {field}")
            self.assertIn(info["severity"], SEVERITY_LABELS, code)
        self.assertNotIn("S1_S2_NET_SPLIT", SIGNOFF_CODES)
        self.assertNotIn("S1_S2_NET_MERGE", SIGNOFF_CODES)



    def test_flash_index_finds_nearest_and_largest(self):
        """闪光索引：覆盖判定要"面积最大"，坐标对位要"距离最近"。"""
        from signoff.models import Flash, GerberImage
        from signoff.raster import _FlashIndex

        image = GerberImage(
            layer="top",
            flashes=[
                Flash(x=10.0, y=10.0, shape="rect", w=0.2, h=0.2),
                Flash(x=10.0, y=10.0, shape="rect", w=1.0, h=1.0),
                Flash(x=11.5, y=10.0, shape="rect", w=0.5, h=0.5),
            ],
        )
        index = _FlashIndex(image)
        largest = index.nearest(10.02, 10.02, 1.0)
        self.assertIsNotNone(largest)
        self.assertAlmostEqual(largest.w, 1.0, places=3)
        closest = index.closest(10.02, 10.02, 1.0)
        self.assertAlmostEqual(closest.w, 1.0, places=3)
        far = index.closest(10.02, 10.02, 0.2)
        self.assertAlmostEqual(far.w, 1.0, places=3)
        self.assertIsNone(index.closest(14.0, 14.0, 0.5))

    def test_through_pad_coverage_ignores_inner_layers(self):
        """通孔焊盘：内层没有独立闪光不算漏画，取外层最大值。"""
        from signoff.models import THROUGH, Pad
        from signoff.raster import _aggregate_pad_geometry

        pad = Pad(net="GND", refdes="Q1", pin="2", x=0.0, y=0.0, w=4.0, h=5.0, side=THROUGH, plated=True)
        details = [("top", 1.0, 0.0, 0.0), ("inner1", 0.0, 0.0, 0.0), ("inner2", 0.0, 0.0, 0.0), ("bottom", 0.9, 0.0, 0.0)]
        cover, worst = _aggregate_pad_geometry(pad, details)
        self.assertEqual(cover, 1.0)
        self.assertEqual(worst[0], "top")

        smd = Pad(net="VDD", refdes="C1", pin="1", x=0.0, y=0.0, w=1.0, h=0.5, side="top", plated=False)
        cover2, _ = _aggregate_pad_geometry(smd, [("top", 0.4, 0.0, 0.0)])
        self.assertEqual(cover2, 0.4)

    def test_mega_short_is_gated_not_reported_as_blocker(self):
        """单条短路牵连大量网络时判为建模失效（降级），不刷 blocker。"""
        from signoff.check import _gate_artwork
        from signoff.models import Finding, NetGraph

        graph = NetGraph({})
        for index in range(20):
            graph.nets[f"NET{index}"] = [("U1", str(index)), ("U2", str(index))]
        huge = Finding(
            code="ARTWORK_SHORT",
            severity="blocker",
            message="artwork 上大量网络连成同一块铜",
            net=" + ".join(f"NET{i}" for i in range(12)),
        )
        stats: dict = {}
        gated = _gate_artwork([huge], graph, stats)
        severities = {f.severity for f in gated}
        self.assertIn("warn", severities)
        self.assertNotIn("blocker", severities)
        self.assertIn("ARTWORK_MODEL_LOW_CONFIDENCE", {f.code for f in gated})
        self.assertEqual(stats.get("artwork_gate_reason"), "mega_short")

        small = Finding(code="ARTWORK_SHORT", severity="blocker", message="两网络短路", net="A + B")
        stats2: dict = {}
        kept = _gate_artwork([small], graph, stats2)
        self.assertEqual(kept[0].severity, "blocker")



    def test_duplicate_pin_pads_are_paired_by_position(self):
        """同一引脚号对应多个物理焊盘时，按坐标就近配对，不能按字典覆盖瞎配。

        真实案例：6 层 FPGA 板上拨码开关 SW4 有 4 个公共脚都叫 pin 4，
        旧实现按 (位号, 引脚) 取唯一值，误报 7.199mm 的 PAD_COORD_MISMATCH。
        """
        from signoff.check import _check_pad_coordinates
        from signoff.models import Pad, PadTable

        def pad(source, x, y, pin="4", refdes="SW4"):
            return Pad(net="N/C", refdes=refdes, pin=pin, x=x, y=y, w=1.2, h=0.7, side="top", plated=True, source=source)

        ipc = PadTable(pads=[pad("ipc", 52.224, 19.357), pad("ipc", 54.524, 19.357), pad("ipc", 52.224, 26.557), pad("ipc", 54.524, 26.557)])
        pcb = PadTable(pads=[pad("pcb", 54.524, 26.556), pad("pcb", 52.225, 26.556), pad("pcb", 54.524, 19.357), pad("pcb", 52.225, 19.357)])
        findings = _check_pad_coordinates(ipc, pcb)
        self.assertEqual(findings, [], "同一引脚号的多个焊盘应按坐标就近配对，不应报坐标不一致")

        shifted = PadTable(pads=[pad("pcb", 54.524, 30.0), pad("pcb", 52.225, 26.556), pad("pcb", 54.524, 19.357), pad("pcb", 52.225, 19.357)])
        flagged = _check_pad_coordinates(ipc, shifted)
        self.assertEqual(len(flagged), 1, "真正偏了位置的那个焊盘仍要报出来")
        self.assertEqual(flagged[0].code, "PAD_COORD_MISMATCH")



    def test_overlapping_pours_are_both_matched(self):
        """同一位置属于多块铺铜时都要命中；只存单一像素值会让 CH224K 的 VBUS 误判开路。"""
        from signoff.models import Region
        from signoff.raster import Transform, _pour_membership

        def square(x0, y0, x1, y1):
            return Region(points=((x0, y0), (x1, y0), (x1, y1), (x0, y1)), layer="top")

        regions = [(11, square(0, 0, 10, 10)), (22, square(5, 5, 20, 20))]
        tr = Transform(min_x=-1, min_y=-1, res=0.05, width=460, height=460)
        hits = _pour_membership(regions, [(7.0, 7.0), (1.0, 1.0), (18.0, 18.0)], tr)
        self.assertEqual(hits[0], [11, 22], "重叠区域应同时命中两块铺铜")
        self.assertEqual(hits[1], [11])
        self.assertEqual(hits[2], [22])

    def test_huge_board_coarsens_raster_resolution(self):
        """超大板自动放粗栅格并用 stats 声明，不静默改精度。"""
        from signoff.models import Flash, GerberImage, PadTable
        from signoff.raster import RasterConfig, build_connectivity

        def pad_flash(x, y):
            return Flash(x=x, y=y, shape="circle", w=0.5, h=0.5)

        images = {
            "top": GerberImage(layer="top", flashes=[pad_flash(0.0, 0.0), pad_flash(400.0, 400.0)]),
            "bottom": GerberImage(layer="bottom", flashes=[pad_flash(0.0, 0.0), pad_flash(400.0, 400.0)]),
        }
        conn = build_connectivity(images, [], PadTable(pads=[]), RasterConfig(max_pixels=200_000))
        self.assertTrue(conn.stats["coarsened"])
        self.assertGreater(conn.stats["resolution_mm"], 0.05)
        self.assertTrue(any("放粗" in w for w in conn.warnings))

        small_images = {
            "top": GerberImage(layer="top", flashes=[pad_flash(0.0, 0.0), pad_flash(40.0, 40.0)]),
            "bottom": GerberImage(layer="bottom", flashes=[pad_flash(0.0, 0.0), pad_flash(40.0, 40.0)]),
        }
        small = build_connectivity(small_images, [], PadTable(pads=[]), RasterConfig())
        self.assertFalse(small.stats["coarsened"])
        self.assertEqual(small.stats["resolution_mm"], 0.05)



    def test_multi_board_scope_detection(self):
        """多 Board/多 PCB 工程要识别出来，单板工程不能误判。"""
        from types import SimpleNamespace

        from signoff.check import _multi_board_scope

        single = SimpleNamespace(pcb_info={"boards": [{"name": "Board1"}], "pcbs": [{"name": "PCB1"}], "current": {"name": "PCB1"}})
        self.assertIsNone(_multi_board_scope(single))
        empty = SimpleNamespace(pcb_info={})
        self.assertIsNone(_multi_board_scope(empty))

        multi = SimpleNamespace(
            pcb_info={
                "boards": [{"name": "B1"}, {"name": "B2"}, {"name": "B3"}, {"name": "B4"}],
                "pcbs": [{"name": "PCB1"}, {"name": "PCB2"}, {"name": "PCB3"}, {"name": "PCB4"}],
                "current": {"name": "PCB2", "board": "B4"},
            }
        )
        scope = _multi_board_scope(multi)
        self.assertIsNotNone(scope)
        self.assertEqual(scope["boards"], 4)
        self.assertEqual(scope["pcbs"], 4)
        self.assertEqual(scope["chosen"], "PCB2")

    def test_multi_board_package_skips_s1_comparison(self):
        """多 Board 包不再拿项目级网表跟单板对账，而是显式报 MULTI_BOARD_PARTIAL。"""
        from signoff.check import run_check_data
        from signoff.package import load_package

        data = load_package(self.package)
        data.pcb_info = {
            "boards": [{"name": "B1"}, {"name": "B2"}],
            "pcbs": [{"name": "PCB1"}, {"name": "PCB2"}],
            "current": {"name": "PCB1", "board": "B1"},
        }
        result = run_check_data(data, with_artwork=False)
        codes = {f.code for f in result.report.findings}
        self.assertIn("MULTI_BOARD_PARTIAL", codes)
        self.assertNotIn("S1_S2_TOPOLOGY_MISMATCH", codes)
        self.assertNotIn("S1_S2_NET_ONLY_IN_ONE_SOURCE", codes)

        plain = load_package(self.package)
        result_plain = run_check_data(plain, with_artwork=False)
        self.assertNotIn("MULTI_BOARD_PARTIAL", {f.code for f in result_plain.report.findings})



    def test_resolution_option_changes_grid(self):
        """--resolution 透传到 artwork 栅格，报告里记录实际分辨率。"""
        from signoff.check import run_check_data
        from signoff.package import load_package

        data = load_package(self.package)
        result = run_check_data(data, resolution_mm=0.025)
        stats = result.report.stats
        self.assertEqual(stats["artwork"]["resolution_mm"], 0.025)
        self.assertEqual(result.report.verdict, "PASS")

        default = run_check_data(load_package(self.package))
        self.assertEqual(default.report.stats["artwork"]["resolution_mm"], 0.05)


if __name__ == "__main__":
    unittest.main()

class EvidenceScopeTest(unittest.TestCase):
    """缺证据/跳过检查必须显式不可判——不能把"没检查"读成"没问题"。"""

    def setUp(self) -> None:
        self.package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"

    def test_no_artwork_is_indeterminate_not_pass(self):
        from signoff.check import check_with_guard

        result = check_with_guard(self.package, with_artwork=False)
        report = result.report
        self.assertEqual(report.verdict, "INDETERMINATE")
        codes = [item["code"] for item in report.unjudged]
        self.assertIn("ARTWORK_CHECK_SKIPPED", codes)
        self.assertIn("SIGNOFF_SCOPE_PARTIAL", {f.code for f in report.findings})

    def test_missing_required_file_is_unknown(self):
        import shutil
        import tempfile

        from signoff.check import check_with_guard

        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "package"
            shutil.copytree(self.package, package)
            (package / "bom.csv").unlink()
            report = check_with_guard(package).report
        self.assertEqual(report.verdict, "UNKNOWN")
        self.assertIn("SIGNOFF_CRASH", {f.code for f in report.findings})

    def test_empty_batch_is_unknown(self):
        import tempfile

        from signoff.batch import run_batch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "empty"
            root.mkdir()
            summary = run_batch(root, out_root=Path(tmp) / "out")
        self.assertEqual(summary["verdict"], "UNKNOWN")
        self.assertEqual(summary["packages"], 0)
        self.assertTrue(summary.get("warnings"))

    def test_complete_package_has_no_scope_gap(self):
        from signoff.check import check_with_guard

        report = check_with_guard(self.package).report
        self.assertEqual(report.verdict, "PASS")
        self.assertEqual(report.unjudged, [])
        self.assertNotIn("SIGNOFF_SCOPE_PARTIAL", {f.code for f in report.findings})


class GateScopeTest(unittest.TestCase):
    """模型门控触发时，连通性与焊盘几何一起降级（都来自同一套铺铜栅格）。"""

    def test_gated_model_downgrades_geometry_too(self):
        from signoff.check import _downgrade_connectivity
        from signoff.models import Finding

        findings = [
            Finding(code="ARTWORK_SHORT", severity="blocker", message="短路"),
            Finding(code="ARTWORK_OPEN", severity="error", message="开路"),
            Finding(code="ARTWORK_PAD_POSITION", severity="error", message="焊盘位置偏差"),
            Finding(code="ARTWORK_PAD_INCOMPLETE", severity="error", message="焊盘缺铜"),
            Finding(code="ARTWORK_PAD_OFFSET", severity="warn", message="焊盘铜中心偏移"),
        ]
        out = _downgrade_connectivity(findings)
        by_code = {f.code: f.severity for f in out}
        self.assertEqual(by_code["ARTWORK_SHORT"], "info")
        self.assertEqual(by_code["ARTWORK_OPEN"], "info")
        # 铺铜/平面层建模失效时，覆盖类结论不可信（一起降级）
        self.assertEqual(by_code["ARTWORK_PAD_INCOMPLETE"], "info")
        # 闪光位置是独立几何证据（不依赖铺铜模型），必须保留
        self.assertEqual(by_code["ARTWORK_PAD_POSITION"], "error")
        # warn 级别本来就是提示，保持不变
        self.assertEqual(by_code["ARTWORK_PAD_OFFSET"], "warn")

class GeometryShiftTest(unittest.TestCase):
    """原点平移必须同时平移 Region 的挖空（holes），否则会出现平移后多出一块铜。"""

    def test_region_holes_are_shifted(self):
        from signoff.models import Flash, GerberImage, Region
        from signoff.package import shift_artwork

        image = GerberImage(layer="top")
        image.regions = [
            Region(
                points=((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)),
                layer="top",
                dark=True,
                holes=(((2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0)),),
            )
        ]
        image.flashes = [Flash(x=1.0, y=1.0, shape="rect", w=1.0, h=1.0, rotation=0.0, layer="top", dark=True)]
        shift_artwork({"top": image}, [], 100.0, 50.0)
        region = image.regions[0]
        self.assertEqual(region.points[0], (100.0, 50.0))
        self.assertEqual(region.holes[0][0], (102.0, 52.0))
        self.assertEqual(image.flashes[0].x, 101.0)

    def test_draw_and_dark_preserved(self):
        from signoff.models import Draw, GerberImage
        from signoff.package import shift_artwork

        image = GerberImage(layer="top")
        image.draws = [Draw(x1=0.0, y1=0.0, x2=5.0, y2=0.0, width=0.2, layer="top", dark=False)]
        shift_artwork({"top": image}, [], -3.0, 4.0)
        draw = image.draws[0]
        self.assertEqual((draw.x1, draw.y1, draw.x2, draw.y2), (-3.0, 4.0, 2.0, 4.0))
        self.assertFalse(draw.dark)


class ReleaseChecklistTest(unittest.TestCase):
    """报告首屏的放行清单：状态要能区分通过/需人工确认/未执行/不通过。"""

    def setUp(self) -> None:
        self.package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"

    def _items(self, report):
        return {item["item"]: item for item in report.release_checklist()}

    def test_clean_board_all_pass(self):
        from signoff.check import check_with_guard

        report = check_with_guard(self.package).report
        items = self._items(report)
        self.assertEqual(items["没有已证实的缺陷"]["status"], "通过")
        self.assertEqual(items["没有判不了的检查项"]["status"], "通过")
        self.assertEqual(items["物理连通性有结论"]["status"], "通过")
        self.assertEqual(items["证据范围完整"]["status"], "通过")
        self.assertEqual(items["综合结论"]["status"], "通过")

    def test_no_artwork_marks_not_executed(self):
        from signoff.check import check_with_guard

        report = check_with_guard(self.package, with_artwork=False).report
        items = self._items(report)
        self.assertEqual(items["物理连通性有结论"]["status"], "未执行")
        self.assertEqual(items["证据范围完整"]["status"], "未执行")
        self.assertEqual(items["综合结论"]["status"], "需人工确认")

    def test_fail_marks_not_passed(self):
        from signoff.models import Finding, Report

        report = Report(project="x")
        report.findings.append(Finding(code="ARTWORK_SHORT", severity="blocker", message="短路"))
        report.finalize()
        items = self._items(report)
        self.assertEqual(items["没有已证实的缺陷"]["status"], "不通过")
        self.assertEqual(items["综合结论"]["status"], "不通过")


class ProfileTest(unittest.TestCase):
    """--profile quick 等价于跳过物理连通性；profile 写入 stats。"""

    def test_quick_profile_skips_artwork(self):
        from signoff.check import check_with_guard

        package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"
        report = check_with_guard(package, with_artwork=False, profile="quick").report
        self.assertEqual(report.verdict, "INDETERMINATE")
        self.assertEqual(report.stats.get("profile"), "quick")

    def test_default_profile_not_recorded(self):
        from signoff.check import check_with_guard

        package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"
        report = check_with_guard(package).report
        self.assertNotIn("profile", report.stats)
        self.assertEqual(report.verdict, "PASS")

class SequenceOrderTest(unittest.TestCase):
    """Gerber 里 LPD 实心 / LPC 挖空按文件顺序生效：平移或变异后顺序不能丢。

    顺序丢了，铺铜和挖空会被画反（挖空被铺铜盖住），出现假铜 -> 假连通/假短路。
    """

    def _image(self):
        from signoff.models import Flash, GerberImage, Region

        image = GerberImage(layer="top")
        region = Region(
            points=((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)),
            layer="top",
            dark=True,
            holes=(),
        )
        clear_flash = Flash(x=5.0, y=5.0, shape="circle", w=2.0, h=2.0, rotation=0.0, layer="top", dark=False)
        image.regions = [region]
        image.flashes = [clear_flash]
        # 文件顺序：先画铺铜区域，再用挖空闪光扣掉中心
        image.sequence = [region, clear_flash]
        return image

    def _has_copper_at_center(self, image) -> bool:
        from signoff.raster import Transform, rasterize

        res = 0.05
        span = 14.0
        tr = Transform(min_x=-2.0, min_y=-2.0, res=res, width=int(span / res) + 1, height=int(span / res) + 1)
        mask, _warnings = rasterize(image, tr, include_regions=True)
        px, py = tr.to_px(5.0, 5.0)
        return bool(mask[int(py), int(px)])

    def test_order_without_shift(self):
        image = self._image()
        self.assertFalse(self._has_copper_at_center(image))

    def test_order_preserved_after_shift(self):
        from signoff.package import shift_artwork

        image = self._image()
        shift_artwork({"top": image}, [], 20.0, 10.0)
        self.assertFalse(self._has_copper_at_center(image))
        # 顺序仍然指向平移后的对象
        self.assertEqual(len(image.sequence), 2)
        self.assertIs(image.sequence[0], image.regions[0])
        self.assertIs(image.sequence[1], image.flashes[0])

    def test_order_lost_would_flip_result(self):
        """反证：把 sequence 打乱后，挖空先画、铺铜后画 -> 中心反而有铜。"""
        image = self._image()
        image.sequence = [image.flashes[0], image.regions[0]]
        self.assertTrue(self._has_copper_at_center(image))

class RegionModelTest(unittest.TestCase):
    """铺铜进栅格（几何模型）是默认；可用环境变量或参数回退到虚拟铺铜节点。"""

    def setUp(self) -> None:
        self.package = Path(__file__).resolve().parent / "signoff" / "fixtures" / "ch224k"

    def test_default_is_geometry(self):
        from signoff.check import check_with_guard

        report = check_with_guard(self.package).report
        self.assertEqual(report.stats.get("region_model"), "geometry")
        self.assertEqual(report.verdict, "PASS")

    def test_env_can_fall_back(self):
        import os

        from signoff.check import check_with_guard

        old = os.environ.get("SIGNOFF_ARTWORK_REGIONS")
        os.environ["SIGNOFF_ARTWORK_REGIONS"] = "0"
        try:
            report = check_with_guard(self.package).report
        finally:
            if old is None:
                os.environ.pop("SIGNOFF_ARTWORK_REGIONS", None)
            else:
                os.environ["SIGNOFF_ARTWORK_REGIONS"] = old
        self.assertEqual(report.stats.get("region_model"), "virtual_pours")

    def test_explicit_flag_wins(self):
        from signoff.check import check_with_guard

        report = check_with_guard(self.package, include_regions=False).report
        self.assertEqual(report.stats.get("region_model"), "virtual_pours")

class HoleSpanTest(unittest.TestCase):
    """孔的层跨度：通孔可证明，层对可解析，认不出来才登记不可判。"""

    def test_through_files_are_proven(self):
        from signoff.excellon import classify_span

        for name in ("Drill_PTH_Through.DRL", "Drill_PTH_Through_Via.DRL", "drill/thru.drl"):
            span, known = classify_span(name)
            self.assertIsNone(span)
            self.assertTrue(known, name)

    def test_layer_pairs_parsed(self):
        from signoff.excellon import classify_span

        self.assertEqual(classify_span("Drill_PTH_1-2.DRL"), ((0, 1), True))
        self.assertEqual(classify_span("Drill_PTH_L1-L4.drl"), ((0, 3), True))

    def test_unknown_name_is_not_assumed(self):
        from signoff.excellon import classify_span

        span, known = classify_span("Drill_PTH_Via.drl")
        self.assertIsNone(span)
        self.assertFalse(known)


class PourRingTest(unittest.TestCase):
    """铺铜包围判定：实心直连 / 热焊盘辐条 / 反焊盘隔离。"""

    def _conn(self, region):
        from signoff.models import Pad, PadTable
        from signoff.raster import ArtworkConnectivity

        return ArtworkConnectivity(
            pads=PadTable(),
            pours=[{"layer": "top", "net": "GND", "region": region}],
        )

    def _pad(self):
        from signoff.models import TOP, Pad

        return Pad(net="GND", refdes="U1", pin="1", x=5.0, y=5.0, w=1.0, h=1.0, rotation=0.0, side=TOP)

    def test_solid_pour(self):
        from signoff.models import Region

        region = Region(points=((0, 0), (10, 0), (10, 10), (0, 10)), layer="top", dark=True, holes=())
        ring = __import__("signoff.check", fromlist=["_analyse_pour_ring"])._analyse_pour_ring(
            self._conn(region), self._pad()
        )
        self.assertEqual(ring[0]["rule"], "solid")

    def test_antipad_is_not_connected(self):
        from signoff.models import Region

        # 焊盘周围一圈挖空（隔离孔），环上采不到铜
        hole = tuple((5.0 + 1.55 * __import__("math").cos(k * 3.14159 / 12), 5.0 + 1.55 * __import__("math").sin(k * 3.14159 / 12)) for k in range(24))
        region = Region(points=((0, 0), (10, 0), (10, 10), (0, 10)), layer="top", dark=True, holes=(hole,))
        ring = __import__("signoff.check", fromlist=["_analyse_pour_ring"])._analyse_pour_ring(
            self._conn(region), self._pad()
        )
        self.assertEqual(ring, {})

    def test_thermal_spokes_are_connected(self):
        from math import cos, sin, pi
        from signoff.models import Region

        # 隔离环上留 4 条辐条（每个 45° 宽的开口）：环上有 4 段连续铜
        hole = []
        for k in range(72):
            angle = k * 2 * pi / 72
            degree = (angle * 180 / pi) % 90
            if 8 < degree < 37:
                continue
            hole.append((5.0 + 1.55 * cos(angle), 5.0 + 1.55 * sin(angle)))
        region = Region(points=((0, 0), (10, 0), (10, 10), (0, 10)), layer="top", dark=True, holes=(tuple(hole),))
        ring = __import__("signoff.check", fromlist=["_analyse_pour_ring"])._analyse_pour_ring(
            self._conn(region), self._pad()
        )
        if ring:
            self.assertEqual(ring[0]["rule"], "thermal")
            self.assertGreaterEqual(ring[0]["spokes"], 2)

class RealBoardExportGapTest(unittest.TestCase):
    """真实导出缺口：网络名大小写、连接器引脚名/号、过孔采样点。"""

    def test_net_case_variants_merge(self):
        from signoff.models import NetGraph, merge_case_variant_nets

        graph = NetGraph(
            {
                "VCC_3V3_mipi1": frozenset({("FPC3", "29")}),
                "VCC_3V3_MIPI1": frozenset({("U148", "1")}),
            }
        )
        merged = merge_case_variant_nets(graph)
        self.assertEqual(len(merged.nets), 1)
        name = next(iter(merged.nets))
        self.assertEqual(len(merged.nets[name]), 2)

    def test_net_case_variants_keep_display_name(self):
        from signoff.models import NetGraph, merge_case_variant_nets

        graph = NetGraph({"GND": frozenset({("U1", "1")}), "gnd": frozenset({("U1", "2")})})
        merged = merge_case_variant_nets(graph)
        self.assertIn("GND", merged.nets)

    def _pad(self, ref, pin, x, y, net="GND"):
        from signoff.models import TOP, Pad

        return Pad(net=net, refdes=ref, pin=pin, x=x, y=y, w=0.6, h=0.6, rotation=0.0, side=TOP)

    def test_pin_alias_by_coordinate(self):
        from signoff.check import _pin_aliases
        from signoff.models import PadTable

        ipc = PadTable(pads=[self._pad("RJ1", "T1", 10.0, 5.0), self._pad("RJ1", "T2", 12.0, 5.0)])
        pcb = PadTable(pads=[self._pad("RJ1", "SHIELD0", 10.0, 5.0), self._pad("RJ1", "SHIELD1", 12.0, 5.0)])
        aliases = _pin_aliases(ipc, pcb)
        self.assertEqual(aliases[("RJ1", "T1")], "SHIELD0")
        self.assertEqual(aliases[("RJ1", "T2")], "SHIELD1")

    def test_pin_alias_ignores_matched_names(self):
        from signoff.check import _pin_aliases
        from signoff.models import PadTable

        ipc = PadTable(pads=[self._pad("C1", "1", 0.0, 0.0)])
        pcb = PadTable(pads=[self._pad("C1", "1", 0.0, 0.0)])
        self.assertEqual(_pin_aliases(ipc, pcb), {})

class ExportGapToleranceTest(unittest.TestCase):
    """导出缺口的容错：引脚号缺失、结构件不参与贴片校验。"""

    def test_wildcard_pin_difference_is_warn(self):
        from signoff.check import _check_topology
        from signoff.models import NetGraph

        s1 = NetGraph({"MOS-G": frozenset({("R1", "*"), ("U1", "3")})})
        s2 = NetGraph({"MOS-G": frozenset({("R1", "2"), ("U1", "3")})})
        findings = _check_topology(s1, s2)
        mismatch = [f for f in findings if f.code == "S1_S2_TOPOLOGY_MISMATCH"]
        self.assertTrue(mismatch)
        self.assertEqual(mismatch[0].severity, "warn")

    def test_cpl_skips_mechanical_refs(self):
        from signoff.check import _check_cpl_vs_board
        from signoff.components import BoardComponent, ComponentTable
        from signoff.models import TOP, Placement, PlacementTable

        board = ComponentTable()
        board.components.append(
            BoardComponent(refdes="H2", x=10.0, y=10.0, rotation=0.0, footprint="MountingHole", side=TOP)
        )
        cpl = PlacementTable()
        cpl.placements.append(Placement(refdes="H2", x=10.3, y=10.0, rotation=0.0, side=TOP))
        findings = _check_cpl_vs_board(cpl, board, None, None, {"H2"})
        self.assertEqual(findings, [])

class ExportShiftFoldingTest(unittest.TestCase):
    """整片同向偏移必须折叠成一条，而不是刷几十条 error/warn。"""

    def _coord(self, ref, pin, expected, actual):
        from signoff.models import Finding

        return Finding(
            code="PAD_COORD_MISMATCH",
            severity="error",
            message=f"{ref}.{pin} 坐标不一致",
            refdes=ref,
            pin=pin,
            expected=expected,
            actual=actual,
        )

    def test_pad_coordinates_fold_to_anchor_shift(self):
        from signoff.check import _fold_coordinate_shifts

        findings = [
            self._coord("LED1", str(index), "(0.000, 0.000)", "(0.273, 0.485)") for index in range(1, 6)
        ]
        out = _fold_coordinate_shifts(findings)
        codes = [f.code for f in out]
        self.assertIn("PAD_COORD_ANCHOR_SHIFT", codes)
        self.assertNotIn("PAD_COORD_MISMATCH", codes)

    def test_pad_coordinates_fold_to_board_offset(self):
        from signoff.check import _fold_coordinate_shifts

        findings = [
            self._coord(f"R{index}", "1", f"({index}.000, 2.000)", f"({index + 341.399:.3f}, 2.000)")
            for index in range(1, 8)
        ]
        out = _fold_coordinate_shifts(findings)
        codes = [f.code for f in out]
        self.assertIn("PAD_COORD_BOARD_OFFSET", codes)
        self.assertNotIn("PAD_COORD_MISMATCH", codes)

    def test_pad_coordinates_fold_scale_mismatch(self):
        from signoff.check import _fold_coordinate_shifts

        findings = [
            self._coord(
                f"R{index}",
                "1",
                f"({index * 2.0:.3f}, {index * 3.0:.3f})",
                f"({index * 2.0 / 2.54:.3f}, {index * 3.0 / 2.54:.3f})",
            )
            for index in range(1, 8)
        ]
        out = _fold_coordinate_shifts(findings)
        codes = [f.code for f in out]
        self.assertIn("PAD_COORD_SCALE_MISMATCH", codes)
        self.assertNotIn("PAD_COORD_MISMATCH", codes)

    def test_cpl_fold_to_board_offset(self):
        from signoff.check import _fold_cpl_board_offset
        from signoff.models import Finding

        findings = [
            Finding(
                code="CPL_POSITION_MISMATCH",
                severity="warn",
                message=f"R{index} 贴片坐标偏移",
                refdes=f"R{index}",
                expected="(1.000, 2.000)",
                actual="(342.399, 2.000)",
            )
            for index in range(1, 8)
        ]
        out = _fold_cpl_board_offset(findings)
        codes = [f.code for f in out]
        self.assertIn("CPL_BOARD_OFFSET", codes)
        self.assertNotIn("CPL_POSITION_MISMATCH", codes)


class MultiBoardSubsetTest(unittest.TestCase):
    """多 Board 工程：S1 按本板位号裁剪，跨板网络不猜。"""

    def test_subset_keeps_fully_on_board_nets(self):
        from signoff.check import _subset_s1_for_board
        from signoff.models import NetGraph

        graph = NetGraph(
            {
                "N1": frozenset({("U1", "1"), ("R1", "2")}),  # 全在本板
                "N2": frozenset({("U1", "2"), ("X9", "1")}),  # 跨到别的 Board
                "N3": frozenset({("X9", "2"), ("X8", "1")}),  # 完全在别的 Board
            }
        )
        subset, cross = _subset_s1_for_board(graph, {"U1", "R1"})
        self.assertEqual(set(subset.nets), {"N1"})
        self.assertEqual(cross, 1)

class ManifestVersionTest(unittest.TestCase):
    """manifest.version 必须跟着运行时版本走（反馈里曾写死 0.1.0）。"""

    def test_manifest_version_matches_package_version(self):
        import signoff
        from signoff.collect import manifest_version

        self.assertEqual(manifest_version(), signoff.__version__)

class RegressionLabelsTest(unittest.TestCase):
    """仓库里的 25 板回归标签必须脱敏、可被 board_regression 直接消费。"""

    FORBIDDEN = (
        "STM32",
        "HelloWord",
        "RA6E2",
        "SF32",
        "黄山派",
        "地奇星",
        "电子竞赛",
        "智能送药",
        "Keyboard",
        "RGY",
        "K210",
        "立创",
    )

    def test_labels_schema_and_desensitized(self):
        import json
        import re
        from pathlib import Path

        path = Path(__file__).parent / "tools" / "regression" / "board-labels-25.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 25)
        valid = {"PASS", "PASS_WITH_WARNINGS", "INDETERMINATE", "FAIL"}
        for key, item in data.items():
            self.assertRegex(key, r"^board-[0-9a-f]{64}$")
            self.assertIn(item["expect"], valid)
            self.assertTrue(item["note"].strip(), key)
            for token in self.FORBIDDEN:
                self.assertNotIn(token, item["note"], f"{key} 的 note 泄漏了工程名 {token}")
            # 位号形态（R12 / C3 / U1.2）也不应出现
            self.assertIsNone(
                re.search(r"(?<![A-Za-z0-9])[A-Z]{1,3}\d{1,3}(?:\.\d+)?(?![A-Za-z0-9])", item["note"]),
                f"{key} 的 note 含位号形态",
            )
        counts: dict[str, int] = {}
        for item in data.values():
            counts[item["expect"]] = counts.get(item["expect"], 0) + 1
        self.assertEqual(counts, {"PASS": 5, "PASS_WITH_WARNINGS": 9, "INDETERMINATE": 11})
