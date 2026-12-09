"""仓库一致性自检：文档链接、数字、版本、脱敏与关键文件。
# 注：docs/verdict-standard.md 是投板判定标准（2026-12 外部实测后新增）

为什么放进 CI：这个仓库的核心卖点是「证据可复核」，文档里写错一个数字、留一处本机路径，
都会让评审对结论打折扣。把「文档与代码一致」变成机器检查，比人工复核可靠。

用法（仓库根目录）：
    python tools/repo_audit.py

有任何问题返回退出码 1；全部通过返回 0。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
STALE_COUNTS = ("121 个", "124 个", "126 个", "128 个", "130 个", "133 个", "135 个", "138 个", "139 个")


def markdown_files() -> list[Path]:
    files = list(ROOT.glob("*.md")) + list((ROOT / "docs").glob("*.md"))
    files += list((ROOT / "integrations").glob("*.md"))
    files += list((ROOT / "demo").glob("*.md"))
    return [path for path in files if path.is_file()]


def check_links(problems: list[str]) -> None:
    for md in markdown_files():
        text = md.read_text(encoding="utf-8")
        for target in LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            clean = target.split("#", 1)[0].strip()
            if not clean:
                continue
            if not (md.parent / clean).resolve().exists():
                problems.append(f"{md.relative_to(ROOT)}: 链接目标不存在 {target}")


def current_test_count() -> int:
    total = 0
    for test_file in ROOT.glob("test_signoff*.py"):
        total += len(re.findall(r"^\s+def test_", test_file.read_text(encoding="utf-8"), re.MULTILINE))
    return total


def check_current_test_count(problems: list[str]) -> None:
    """README 与验收表里的用例数必须与测试文件里的实际数量一致。"""
    expected = f"{current_test_count()} 个"
    for name in ("README.md", "docs/acceptance.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        if expected not in text:
            problems.append(f"{name}: 未出现当前用例数 {expected}")


def check_stale_numbers(problems: list[str]) -> None:
    for md in markdown_files():
        text = md.read_text(encoding="utf-8")
        for token in STALE_COUNTS:
            if token in text:
                problems.append(f"{md.relative_to(ROOT)}: 残留旧测试数字 {token}")


def check_versions(problems: list[str]) -> None:
    init_text = (ROOT / "signoff" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "([^"]+)"', init_text)
    if not match:
        problems.append("signoff/__init__.py: 找不到 __version__")
        return
    version = match.group(1)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if f'version = "{version}"' not in pyproject:
        problems.append(f"pyproject.toml: 版本与 __version__ ({version}) 不一致")
    for md in markdown_files():
        text = md.read_text(encoding="utf-8")
        for found in re.findall(r"tapeout-signoff (\d+\.\d+\.\d+)", text):
            if found != version:
                problems.append(f"{md.relative_to(ROOT)}: 文档里版本写成 {found}，应为 {version}")


def check_sensitive(problems: list[str]) -> None:
    try:
        result = subprocess.run(
            [
                "git",
                "grep",
                "-n",
                "-I",
                "-E",
                r"C:\\\\Users|C:/Users|ark-[0-9a-f]{8}|sk-[A-Za-z0-9]{16}",
                "HEAD",
                # 本文件自身带着这些正则，扫描时要排除，否则永远自指
                "--",
                ".",
                ":(exclude)tools/repo_audit.py",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        problems.append(f"脱敏检查无法执行：{exc}")
        return
    if result.stdout.strip():
        problems.append("git HEAD 中出现疑似本机路径或密钥：\n" + result.stdout[:800])


def check_files(problems: list[str]) -> None:
    expected = (
        "README.md",
        "README.en.md",
        "CHANGELOG.md",
        "docs/usage.md",
        "docs/usage.en.md",
        "docs/acceptance.md",
        "docs/benchmark.md",
        "docs/evidence/README.md",
        "integrations/README.md",
        "tools/repo_audit.py",
        "tools/build_pages.py",
        "docs/ci.md",
        "docs/evidence/multilayer-boards.md",
        "docs/evidence/readme-walkthrough.md",
        "docs/evidence/more-boards.md",
        "docs/evidence/real-board-pour-cpl.md",
        "docs/evidence/mature-board-recall.md",
        "docs/evidence/mature-board-round2.md",
        "docs/evidence/identity-and-evidence-scope.md",
        "docs/evidence/region-model-ab.md",
        "docs/evidence/eda-cross-check.md",
        "docs/evidence/oshwhub-flagship-board.md",
        "docs/evidence/feedback-20261209.md",
        "docs/evidence/feedback-20261209b.md",
        "docs/results.md",
        "docs/evaluation.md",
        "docs/verdict-standard.md",
        "signoff/batch.py",
        "signoff/bundle.py",
        "signoff/pdf.py",
    )
    for name in expected:
        if not (ROOT / name).is_file():
            problems.append(f"缺少文件 {name}")


def main() -> int:
    problems: list[str] = []
    check_links(problems)
    check_stale_numbers(problems)
    check_current_test_count(problems)
    check_versions(problems)
    check_sensitive(problems)
    check_files(problems)
    if problems:
        print(f"仓库自检发现 {len(problems)} 个问题：")
        for item in problems:
            print(" -", item)
        return 1
    print("仓库自检通过：链接、数字、版本、脱敏、关键文件均一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
