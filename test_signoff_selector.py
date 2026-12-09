"""选板脚本的模拟 EDA API 回归。

对应复核 A：请求 Board B 却选到 Board A、PCB 名模糊命中多个时取第一个、
打开的 PCB 与请求不一致却不报错。这组用例用 Node 执行 `tools/selector_probe.js`，
在模拟 EDA API 上锁住三条行为；没装 Node 时跳过（CI 两个平台都自带 Node）。
"""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROBE = ROOT / "tools" / "selector_probe.js"


class SelectorProbeTest(unittest.TestCase):
    def test_selector_probe_passes(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("没有 Node，跳过选板脚本模拟回归")
        if not PROBE.is_file():
            self.skipTest("缺少 tools/selector_probe.js")
        proc = subprocess.run(
            [node, str(PROBE)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, output)
        for marker in (
            "board-only picks B PCB",
            "ambiguous pcb rejects",
            "identity mismatch rejects",
            "exact pcb ok",
        ):
            self.assertIn(marker, output)


if __name__ == "__main__":
    unittest.main()