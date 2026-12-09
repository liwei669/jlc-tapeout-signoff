"""测试与演示用的固定样本（fixture）定位。

真实样本来自 collect.py 的输出目录 out/signoff/<项目>-<时间>/package/。
测试默认取最新一份；也可用环境变量 SIGNOFF_PACKAGE 指定。
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = REPO_ROOT / "out" / "signoff"

# CH224K 真板的稳定快照（随仓库提交的测试样本，避免测试依赖本机 EDA）
FIXTURE_DIR = REPO_ROOT / "signoff" / "fixtures" / "ch224k"


def package_dir() -> Path:
    explicit = os.environ.get("SIGNOFF_PACKAGE")
    if explicit:
        p = Path(explicit)
        if p.is_dir():
            return p
        raise FileNotFoundError(f"SIGNOFF_PACKAGE 不存在：{p}")
    if FIXTURE_DIR.is_dir() and (FIXTURE_DIR / "gerber.zip").exists():
        return FIXTURE_DIR
    candidates = sorted(DEFAULT_ROOT.glob("*/package"), key=lambda p: p.stat().st_mtime, reverse=True)
    for cand in candidates:
        if (cand / "gerber.zip").exists():
            return cand
    raise FileNotFoundError("找不到样本包：先运行 python -m signoff collect，或设置 SIGNOFF_PACKAGE")


def path(name: str) -> Path:
    p = package_dir() / name
    if not p.exists():
        raise FileNotFoundError(f"样本缺少文件：{p}")
    return p


def read_text(name: str) -> str:
    return path(name).read_text(encoding="utf-8", errors="replace")