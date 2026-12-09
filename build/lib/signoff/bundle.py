"""离线证据包：把一次签核的产物、制造包与清单打成一个 zip，供离线评审/归档。

评审或同事拿到 zip 后不需要本机 EDA、不需要 Python：解压看 `report/index.html` 与
`report/signoff.pdf` 即可；要复核判定，对 `package/` 重新跑 `signoff check` 就行。
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .models import Report

BUNDLE_README = """投板签核离线证据包
====================

本包由 tapeout-signoff 生成，用来看结论、看证据、看原始输入，不需要安装 Python 或嘉立创EDA。

目录结构
--------
manifest.json    本包清单：结论、问题计数、生成时间、文件 SHA256、复现命令
report/          签核产物
  report.json    机器可读的逐条 finding（代码、级别、位号引脚、坐标、期望/实际）
  report.md      人读版
  index.html     单文件报告，双击可看：结论、规模、问题清单、定位图、输入哈希
  board.png      板面图（顶层红、底层蓝、双层紫）
  signoff.pdf    一页式 A4 签核单，可直接打印归档
  crops/         每条 blocker/error 的放大定位图（4 倍，焊盘点按同网络/异网络着色）
package/         本次判定用的制造包原件（Gerber、钻孔、IPC-356、CPL、BOM、叠层、焊盘、网表）

复核方式
--------
在装有本工具的机器上，对解压出来的 package 目录重新跑一次签核：

    python -m signoff check "<解压目录>/package"

结论应与 manifest.json 里的 verdict / counts 一致；每个输入文件的 SHA256 也记录在 manifest.json。

边界
----
本工具校验制造文件与设计源的一致性，不替代嘉立创官方 DRC/ERC；PASS 只代表这一包制造文件
与设计意图一致，不代表工艺能力。详见报告末尾「边界说明」。
"""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_bundle(
    report: Report,
    artifacts: dict,
    out_zip: str | Path,
    *,
    package_dir: str | Path | None = None,
    command: str = "python -m signoff check <target>",
) -> str:
    """把报告产物与制造包打成离线证据包，返回 zip 路径。"""
    out = Path(out_zip)
    out.parent.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []

    def add_file(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
        if not src.is_file():
            return
        zf.write(src, arcname)
        entries.append(
            {
                "path": arcname,
                "size": src.stat().st_size,
                "sha256": _sha256(src),
            }
        )

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for key, arcname in (
            ("json", "report/report.json"),
            ("md", "report/report.md"),
            ("html", "report/index.html"),
            ("png", "report/board.png"),
            ("pdf", "report/signoff.pdf"),
        ):
            value = artifacts.get(key)
            if value:
                add_file(zf, Path(value), arcname)

        crops_dir = artifacts.get("crops")
        if crops_dir and Path(crops_dir).is_dir():
            for crop in sorted(Path(crops_dir).glob("*.png")):
                add_file(zf, crop, f"report/crops/{crop.name}")

        if package_dir:
            package = Path(package_dir)
            if package.is_dir():
                for item in sorted(package.iterdir()):
                    if item.is_file():
                        add_file(zf, item, f"package/{item.name}")

        manifest = {
            "tool": "tapeout-signoff",
            "version": __version__,
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "project": report.project,
            "verdict": report.verdict,
            "counts": report.counts(),
            "warnings": list(report.warnings),
            "reproduce": command,
            "inputs": report.inputs,
            "files": entries,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("README.txt", BUNDLE_README)
    return str(out)
