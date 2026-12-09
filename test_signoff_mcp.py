"""signoff_mcp 工具契约测试：全部离线，不启动 stdio 服务、不调用 EDA CLI、不联网。

覆盖点：
1. 真实样本制造包签核结论与统计；
2. 不存在的路径返回中文可操作错误；
3. 授权根之外的路径必须被拒绝；
4. 制造包目录与 collect 输出目录（内含 package/）两种形态都能识别；
5. 输出根越界、未配置输出根时拒绝写入；
6. EDA CLI 缺失时 signoff_collect 返回结构化错误而不是抛异常；
7. 缺陷注入基准可小范围运行并返回 recall；
8. 问题代码解释表覆盖关键 code；
9. MCP 工具面与 annotations 契约；
10. 符号链接/目录联接逃逸必须被拒绝。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from signoff.fixtures import REPO_ROOT, package_dir
from signoff_mcp import SIGNOFF_CODES, create_signoff_server

CHINESE = re.compile(r"[\u4e00-\u9fff]")


class _FakeReport:
    """最小报告替身：只提供 signoff_mcp 读取的接口。"""

    def __init__(self, verdict: str = "PASS", findings: list | None = None) -> None:
        self.verdict = verdict
        self.findings = list(findings or [])
        self.stats: dict = {}

    def counts(self) -> dict:
        return {}


def _call(server, name: str, arguments: dict | None = None) -> dict:
    """直接 await 工具（不经过 stdio），返回结构化内容。"""

    async def _invoke() -> dict:
        result = await server.call_tool(name, arguments or {})
        if result.structured_content:
            return result.structured_content
        return json.loads(result.content[0].text)

    return asyncio.run(_invoke())


def _remove_link(path: Path) -> None:
    """只删除链接本身，绝不递归进目标目录。"""
    for remover in (lambda: os.unlink(path), lambda: os.rmdir(path)):
        try:
            remover()
            return
        except OSError:
            continue


def _make_link(link: Path, target: Path) -> bool:
    """创建符号链接；无权限时在 Windows 上退回目录联接（junction）。"""
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
        return True
    except (OSError, NotImplementedError, AttributeError):
        pass
    if os.name != "nt":
        return False
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    checker = getattr(link, "is_junction", None)
    return completed.returncode == 0 and link.exists() and bool(checker and checker())


class SignoffMcpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory(prefix="signoff-mcp-test-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.out_root = (Path(cls.directory.name) / "out").resolve()
        cls.out_root.mkdir(parents=True, exist_ok=True)
        cls.package = package_dir()

    def server(self, roots: list | None = None, **kwargs):
        return create_signoff_server(roots or [REPO_ROOT], out_root=self.out_root, **kwargs)

    # 1. 真实样本：干净板必须 PASS，且只读工具默认不落盘
    def test_check_package_real_fixture_passes(self) -> None:
        server = self.server()
        before = sorted(item.name for item in self.out_root.iterdir())
        result = _call(server, "signoff_check_package", {"package_path": str(self.package)})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["counts"], {"blocker": 0, "error": 0, "warn": 0, "info": 0})
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["findings_total"], 0)
        self.assertEqual(result["stats"]["scale"]["pcb_pads"], 53)
        self.assertEqual(result["stats"]["scale"]["s1_nets"], 13)
        self.assertGreaterEqual(result["stats"]["elapsed_ms"], 0)
        self.assertIn("artwork", result["stats"])
        self.assertEqual(result["report_paths"], {})
        self.assertEqual(sorted(item.name for item in self.out_root.iterdir()), before)

        # 显式传 out_dir 时才写报告，且只写到输出根内
        written = _call(
            server,
            "signoff_check_package",
            {"package_path": str(self.package), "out_dir": "ch224k"},
        )
        self.assertTrue(written["ok"], written)
        paths = written["report_paths"]
        self.assertIn("json", paths)
        self.assertEqual(Path(paths["json"]), self.out_root / "ch224k" / "report.json")
        for path in paths.values():
            self.assertTrue(Path(path).is_file(), path)

    # 2. 不存在的路径：结构化中文错误
    def test_missing_path_returns_chinese_error(self) -> None:
        server = self.server()
        for bad in (str(self.out_root / "不存在的包"), ""):
            result = _call(server, "signoff_check_package", {"package_path": bad})
            self.assertFalse(result["ok"], bad)
            self.assertIsInstance(result["error"], str)
            self.assertRegex(result["error"], CHINESE)

    # 3. 授权根之外：例如 C:\Windows，必须拒绝
    def test_outside_authorized_root_is_rejected(self) -> None:
        outside = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        if not outside.is_dir() or outside.is_relative_to(REPO_ROOT):
            self.skipTest("找不到授权根之外的系统目录")
        server = self.server()
        result = _call(server, "signoff_check_package", {"package_path": str(outside)})
        self.assertFalse(result["ok"])
        self.assertIn("授权", result["error"])

        # 未配置任何授权根时，连样本包也不允许读
        unconfigured = create_signoff_server([], out_root=self.out_root)
        denied = _call(unconfigured, "signoff_check_package", {"package_path": str(self.package)})
        self.assertFalse(denied["ok"])
        self.assertRegex(denied["error"], CHINESE)

    # 4. package 目录 / collect 输出父目录两种形态 + 写入边界
    def test_package_and_collect_output_forms_are_recognized(self) -> None:
        captured: list[Path] = []

        def stub_check(package, *, out_dir=None, with_artwork=True, resolution_mm=None):
            captured.append(Path(package))
            return SimpleNamespace(report=_FakeReport(), artifacts={}, inputs={})

        parent = self.out_root / "collect-run"
        nested_package = parent / "package"
        nested_package.mkdir(parents=True, exist_ok=True)
        for name in ("gerber.zip", "ipc356a.txt"):
            (nested_package / name).write_bytes(b"")

        server = create_signoff_server(
            [REPO_ROOT, self.out_root], out_root=self.out_root, check_func=stub_check
        )
        direct = _call(server, "signoff_check_package", {"package_path": str(self.package)})
        nested = _call(server, "signoff_check_package", {"package_path": str(parent)})
        self.assertTrue(direct["ok"], direct)
        self.assertTrue(nested["ok"], nested)
        self.assertEqual(
            [Path(item).resolve() for item in captured],
            [self.package.resolve(), nested_package.resolve()],
        )

        # 输出目录越界：拒绝
        escaped = _call(
            server,
            "signoff_check_package",
            {"package_path": str(self.package), "out_dir": str(self.out_root.parent / "elsewhere")},
        )
        self.assertFalse(escaped["ok"])
        self.assertIn("输出", escaped["error"])

        # 未配置输出根：拒绝写入
        no_out = create_signoff_server([REPO_ROOT], out_root=None, check_func=stub_check)
        denied = _call(
            no_out, "signoff_check_package", {"package_path": str(self.package), "out_dir": "x"}
        )
        self.assertFalse(denied["ok"])
        self.assertIn("输出", denied["error"])

    # 5. EDA CLI 缺失：返回结构化错误而不是抛异常
    def test_collect_without_cli_returns_structured_error(self) -> None:
        missing = str(self.out_root / "missing-lceda.exe")
        server = create_signoff_server([REPO_ROOT], out_root=self.out_root, cli=missing)
        before = sorted(item.name for item in self.out_root.iterdir())
        with mock.patch.dict(os.environ, {"LCEDA_CLI": missing}), mock.patch(
            "signoff.collect.DEFAULT_CLI", missing
        ):
            result = _call(server, "signoff_collect", {"project_path": str(self.package.parent)})
        self.assertFalse(result["ok"])
        self.assertRegex(result["error"], CHINESE)
        self.assertIn("LCEDA_CLI", result["error"])
        # 失败发生在导出之前，不应留下半成品目录
        self.assertEqual(sorted(item.name for item in self.out_root.iterdir()), before)

    # 6. 小范围缺陷注入基准：返回 recall 与分类型统计
    def test_benchmark_small_kinds_returns_recall(self) -> None:
        server = self.server()
        result = _call(
            server,
            "signoff_benchmark",
            {"package_path": str(self.package), "kinds": ["cpl_rotation"], "out_dir": "bench"},
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["kinds"], ["cpl_rotation"])
        self.assertIn("recall", result)
        self.assertGreaterEqual(result["recall"], 0.0)
        self.assertLessEqual(result["recall"], 1.0)
        self.assertGreater(result["recall"], 0.0)
        kind = result["per_kind"]["cpl_rotation"]
        self.assertGreaterEqual(kind["total"], 1)
        self.assertEqual(kind["recall"], result["recall"])
        self.assertIsInstance(result["avg_ms"], int)
        self.assertEqual(result["clean"]["verdict"], "PASS")
        self.assertEqual(result["clean"]["error_or_blocker"], 0)
        for path in result["report_paths"].values():
            self.assertTrue(Path(path).is_file(), path)

        # 未知变异类型：给出可选值提示
        unknown = _call(server, "signoff_benchmark", {"package_path": str(self.package), "kinds": ["bogus"]})
        self.assertFalse(unknown["ok"])
        self.assertIn("cpl_rotation", unknown["error"])

    # 7. 问题代码解释表
    def test_explain_codes_covers_key_codes(self) -> None:
        result = _call(self.server(), "signoff_explain_codes")
        self.assertTrue(result["ok"])
        codes = set(result["codes"])
        self.assertEqual(codes, set(SIGNOFF_CODES))
        self.assertIn("ARTWORK_SHORT", codes)
        self.assertIn("CPL_ROTATION_MISMATCH", codes)
        for prefix in ("S1_S2_", "PAD_", "ARTWORK_", "CPL_", "BOM_"):
            self.assertTrue(any(code.startswith(prefix) for code in codes), prefix)
        self.assertEqual(result["count"], len(codes))
        for code, meta in result["codes"].items():
            self.assertTrue(meta["meaning"].strip(), code)
            self.assertRegex(meta["meaning"], CHINESE)
            self.assertIn(meta["severity"], {"info", "warn", "error", "blocker"})
            self.assertIn(meta["category"], {"网表一致性", "焊盘与坐标", "artwork 物理连通", "叠层与工艺", "贴片（CPL）", "BOM", "服务"})

    # 8. MCP 工具面与 annotations 契约
    def test_check_tool_returns_unjudged(self) -> None:
        """MCP 必须把"不可判"随结论返回：客户端要能区分没判定和没问题。"""
        server = self.server()
        result = _call(server, "signoff_check_package", {"package_path": str(self.package), "with_artwork": False})
        self.assertTrue(result["ok"])
        self.assertIn("unjudged", result)
        codes = [item["code"] for item in result["unjudged"]]
        self.assertIn("ARTWORK_CHECK_SKIPPED", codes)
        self.assertEqual(result["verdict"], "INDETERMINATE")

    def test_batch_tool_judges_each_package(self) -> None:
        """signoff_batch：递归发现、逐块判定、写汇总，单块失败不影响其它块。"""
        calls: list[Path] = []

        def stub_check(package, *, out_dir=None, with_artwork=True, resolution_mm=None):
            calls.append(Path(package))
            verdict = "PASS" if len(calls) == 1 else "PASS_WITH_WARNINGS"
            report = _FakeReport(verdict=verdict)
            report.counts = lambda: {"warn": 0 if verdict == "PASS" else 2}
            return SimpleNamespace(report=report, artifacts={}, inputs={})

        server = create_signoff_server(
            [self.package.parent],
            out_root=self.out_root,
            check_func=stub_check,
        )
        import shutil

        root = self.package.parent / "batch-root"
        empty = self.package.parent / "empty-root"
        try:
            for index in (1, 2):
                package = root / f"pkg{index}" / "package"
                package.mkdir(parents=True, exist_ok=True)
                for name in ("gerber.zip", "ipc356a.txt"):
                    (package / name).write_bytes(b"")

            result = _call(server, "signoff_batch", {"root_path": str(root), "out_dir": "batch-out"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["packages"], 2)
            self.assertEqual(result["verdicts"], {"PASS": 1, "PASS_WITH_WARNINGS": 1})
            self.assertEqual(len(calls), 2)
            self.assertIn("json", result["summary_paths"])
            self.assertTrue(Path(result["summary_paths"]["json"]).exists())
            self.assertTrue(Path(result["summary_paths"]["markdown"]).exists())

            empty.mkdir(parents=True, exist_ok=True)
            failed = _call(server, "signoff_batch", {"root_path": str(empty)})
            self.assertFalse(failed["ok"])
            self.assertIn("没有发现制造包", failed["error"])
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(empty, ignore_errors=True)

    def test_tool_surface_and_annotations(self) -> None:
        server = self.server()
        tools = asyncio.run(server.list_tools())
        names = {tool.name for tool in tools}
        self.assertEqual(
            names,
            {
                "signoff_check_package",
                "signoff_batch",
                "signoff_collect",
                "signoff_benchmark",
                "signoff_explain_codes",
            },
        )
        annotations = {tool.name: tool.annotations for tool in tools}
        self.assertFalse(annotations["signoff_collect"].read_only_hint)
        self.assertFalse(annotations["signoff_collect"].destructive_hint)
        self.assertFalse(annotations["signoff_collect"].open_world_hint)
        for name in names - {"signoff_collect"}:
            self.assertTrue(annotations[name].read_only_hint, name)
            self.assertFalse(annotations[name].destructive_hint, name)
            self.assertFalse(annotations[name].open_world_hint, name)

    # 9. 符号链接/目录联接逃逸：必须拒绝
    def test_link_escape_is_rejected(self) -> None:
        target = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        if not target.is_dir():
            self.skipTest("找不到用于测试逃逸的目标目录")
        link = self.out_root / "escape-link"
        if link.exists() or link.is_symlink():
            _remove_link(link)
        if not _make_link(link, target):
            self.skipTest("当前系统不允许创建符号链接/目录联接")
        self.addCleanup(_remove_link, link)

        server = create_signoff_server([self.out_root], out_root=self.out_root)
        result = _call(server, "signoff_check_package", {"package_path": str(link)})
        self.assertFalse(result["ok"])
        self.assertIn("链接", result["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)