"""生成 GitHub Pages 上的在线示例报告。

做法：对内置真实制造包注入一条桥连（复用缺陷注入模块，不修改任何输入文件），
跑一次完整签核，把产物放进目标目录，并在 HTML 顶部加一条说明横幅。生成的目录可直接
作为 `gh-pages` 分支内容发布。

用法（仓库根目录）：
    python tools/build_pages.py --out out/pages
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BANNER = """
<div style="margin:0 0 18px 0;padding:12px 16px;border:1px solid #d0d7de;border-left:6px solid #cf222e;border-radius:6px;background:#fff8f8">
  <b>在线示例报告</b>：对仓库内置的真实制造包（CH224K）注入了一条 0.25mm 桥连（模拟两个不该连的网络被连起来），
  这是工具检出的实际报告。页面顶部是「放行清单」（能不能投），下面是逐条定位与输入哈希。纯静态页面，无需安装任何东西。
  <br><span style="color:#57606a;font-size:13px">仓库：<a href="https://github.com/liwei669/jlc-tapeout-signoff">liwei669/jlc-tapeout-signoff</a>
  · 复现：<code>python -m signoff benchmark</code>（40 个变异体，含这一条）· 下载：<a href="./signoff.pdf">一页签核单 PDF</a></span>
</div>
"""

KEEP = {"index.html", "board.png", "signoff.pdf", "report.json", "report.md", "crops"}


def main() -> int:
    parser = argparse.ArgumentParser(description="生成在线示例报告（gh-pages 内容）")
    parser.add_argument("--out", default="out/pages", help="输出目录（默认 out/pages）")
    args = parser.parse_args()

    from signoff.check import run_check_data
    from signoff.defects import build_mutants
    from signoff.fixtures import package_dir
    from signoff.package import load_package

    out = Path(args.out).resolve()
    if out.exists():
        shutil.rmtree(out)

    data = load_package(package_dir())
    mutant = next(m for m in build_mutants(data) if m.name.startswith("bridge"))
    mutant.apply()
    try:
        result = run_check_data(data, project="CH224K（示例：注入桥连）", out_dir=out)
    finally:
        mutant.undo()

    html_path = out / "index.html"
    text = html_path.read_text(encoding="utf-8")
    if "<body>" not in text:
        raise SystemExit("报告 HTML 结构变了，找不到 <body>")
    html_path.write_text(text.replace("<body>", "<body>" + BANNER, 1), encoding="utf-8")

    for item in list(out.iterdir()):
        if item.name in KEEP:
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
    (out / ".nojekyll").write_text("", encoding="utf-8")

    print(f"页面已生成：{out}")
    print(f"结论：{result.report.verdict}（注入桥连后应为 FAIL）")
    print(f"发布方式：把该目录推送到 gh-pages 分支，例如 git subtree / 临时仓库 push")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
