"""异常处理演示：制造包缺文件、工程路径不存在。

两件事必须让评审看到：
1. 制造包不全时，工具不猜、不跳过，而是判"没签核成功"（SIGNOFF_CRASH），报告照常生成；
2. 退出码分开：板子不合格 = 2，工具自身出错 = 1，流水线能据此区分"板子的问题"和"工具的问题"。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "demo" / "abnormal"


def run(args: list[str]) -> int:
    print("$ python " + " ".join(args))
    proc = subprocess.run([sys.executable, "-m", "signoff", *args], cwd=ROOT, capture_output=True, text=True)
    tail = [line for line in (proc.stdout + proc.stderr).strip().splitlines() if line.strip()][-6:]
    for line in tail:
        print("  " + line)
    print(f"  退出码：{proc.returncode}")
    return proc.returncode


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    broken = OUT / "package-missing-bom"
    if broken.exists():
        shutil.rmtree(broken)
    shutil.copytree(ROOT / "signoff" / "fixtures" / "ch224k", broken)
    (broken / "bom.csv").unlink()

    print("=" * 78)
    print("场景一：制造包缺 bom.csv（导出漏了一步）")
    code1 = run(["check", str(broken), "--out", str(OUT / "report-missing-bom")])

    print("=" * 78)
    print("场景二：工程路径不存在（工具输入错误）")
    code2 = run(["collect", r"C:\不存在的工程\demo.eprj3", "--out", str(OUT / "report-bad-path")])

    print("=" * 78)
    print(f"退出码汇总：缺文件={code1}（期望 2，判为板子文件不合格） 路径错={code2}（期望 1，工具自身出错）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())