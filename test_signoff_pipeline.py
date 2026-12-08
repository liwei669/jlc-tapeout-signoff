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


    def test_multilayer_board_is_declared_unsupported(self):
        """多层板必须显式声明内层未校验，不能给出“看起来完整的 PASS”。"""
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
        self.assertIn("STACKUP_MULTILAYER_UNSUPPORTED", codes)
        layer_finding = next(f for f in findings if f.code == "STACKUP_MULTILAYER_UNSUPPORTED")
        self.assertEqual(layer_finding.severity, "warn")
        self.assertIn("内层", layer_finding.message)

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
        self.assertNotIn("STACKUP_MULTILAYER_UNSUPPORTED", {f.code for f in clean})
        self.assertEqual(clean, [])

    def test_explain_codes_covers_multilayer_code(self):
        from signoff_mcp import _explain_payload

        payload = _explain_payload()
        codes = payload.get("codes") or {}
        self.assertIn("STACKUP_MULTILAYER_UNSUPPORTED", codes)
        self.assertEqual(codes["STACKUP_MULTILAYER_UNSUPPORTED"]["severity"], "warn")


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
            self.assertEqual(summary["verdict"], "FAIL")
            by_name = {item["name"]: item for item in summary["items"]}
            self.assertEqual(by_name["good"]["verdict"], "PASS")
            self.assertEqual(by_name["bad"]["verdict"], "FAIL")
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


if __name__ == "__main__":
    unittest.main()