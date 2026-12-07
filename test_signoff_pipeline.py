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

    def test_findings_are_locatable(self):
        """每条 error/blocker 都必须能定位到坐标或元件，不允许只有结论。"""
        result = run_check(self.package, with_artwork=True)
        for f in result.report.findings:
            if f.severity not in {"blocker", "error"}:
                continue
            located = (f.x is not None and f.y is not None) or f.refdes
            self.assertTrue(located, f"缺少定位信息：{f.code} {f.message}")


if __name__ == "__main__":
    unittest.main()