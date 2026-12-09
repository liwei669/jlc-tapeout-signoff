"""制造包导出流水线：把嘉立创EDA真实工程变成一份可复核的"下单包"。

硬性调用契约（实测踩过，不要再犯）：
1. 一次 invoke 只做一件事；批跑会 REQUEST_TIMEOUT 且结果全丢。
2. 调 pcb_* 之前必须先 openDocument(pcbUuid)，否则当前文档是原理图时会挂到超时。
3. 必须带 --ext-uuid eda，否则 saveFileToFileSystem 被外部交互权限拦。
4. 导出返回 File 对象而不是路径，必须 saveFileToFileSystem(绝对路径, file)。
5. --timeout 到期不会中断 JS，重试前要先探活（会话是否还活着）。
"""
from __future__ import annotations

from . import __version__

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CLI = r"C:\Program Files\lceda-pro\lceda-pro.exe"
JS_DIR = Path(__file__).resolve().parent / "js"


def _pids_from_tasklist(text: str) -> set[int]:
    """从 tasklist /FO CSV 输出里抠出 lceda-pro 的 PID；纯函数，便于测试。"""
    pids: set[int] = set()
    for line in (text or "").splitlines():
        parts = [piece.strip().strip('"') for piece in line.split('","')]
        if len(parts) < 2 or "lceda-pro" not in parts[0].lower():
            continue
        try:
            pids.add(int(parts[1].strip('"')))
        except ValueError:
            continue
    return pids


def _eda_pids() -> set[int]:
    if os.name != "nt":
        return set()
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq lceda-pro.exe", "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    return _pids_from_tasklist(completed.stdout or "")


def running_eda_processes() -> int:
    """统计本机残留的 lceda-pro 进程数；非 Windows 或查询失败返回 0。

    实测踩过：上一次导出留下的无窗口进程会占住单实例锁，下一次 open 或 invoke
    就在 120 秒预算里空转直到 REQUEST_TIMEOUT，看起来像"工程太大"，其实是残留进程。
    """
    return len(_eda_pids())


def cleanup_spawned_eda(pids_before: set[int]) -> int:
    """收尾：结束本次导出新拉起的 lceda-pro 进程，返回结束个数。

    只结束「本次运行之前不存在」的 PID——用户自己开着的 EDA 窗口不会被波及。
    已经过 session close --destroy 后仍可能残留无窗口的子进程，它们会堵住下一次导出。
    """
    if os.name != "nt":
        return 0
    killed = 0
    for pid in sorted(_eda_pids() - pids_before):
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=_creationflags(),
            )
            killed += 1
        except (OSError, subprocess.SubprocessError):
            continue
    return killed


def _timeout_hint() -> str:
    count = running_eda_processes()
    if count:
        return (
            f"；检测到 {count} 个 lceda-pro 进程仍在运行（多为上次导出残留），"
            "关掉后重试：Get-Process lceda-pro | Stop-Process -Force"
        )
    return "；未检测到残留进程，可能是本机负载高或工程较大，可加 --keep-work 保留 _work 目录排查"


class CollectError(RuntimeError):
    def __init__(self, message: str, *, step: str = "", detail: str = "") -> None:
        super().__init__(message)
        self.step = step
        self.detail = detail


@dataclass
class CollectResult:
    project: str
    out_dir: Path
    session_id: str | None = None
    package_dir: Path | None = None
    manifest_path: Path | None = None
    files: dict[str, str] = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "project": self.project,
            "out_dir": str(self.out_dir),
            "session_id": self.session_id,
            "package_dir": str(self.package_dir) if self.package_dir else None,
            "manifest": str(self.manifest_path) if self.manifest_path else None,
            "files": self.files,
            "steps": self.steps,
            "warnings": self.warnings,
        }


def find_cli(explicit: str | None = None) -> str:
    for candidate in (explicit, os.environ.get("LCEDA_CLI"), DEFAULT_CLI):
        if candidate and Path(candidate).exists():
            return candidate
    raise CollectError(
        "找不到嘉立创EDA专业版 CLI，请用 --cli 指定，或设置 LCEDA_CLI 环境变量",
        step="find_cli",
    )


def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run_cli(cli: str, args: list[str], *, timeout: float = 120.0) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [cli, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_creationflags(),
        )
    except subprocess.TimeoutExpired as exc:
        raise CollectError(
            f"CLI 调用超时：{args[0]}{_timeout_hint()}",
            step=args[0],
            detail=(exc.stdout or "")[-2000:] if isinstance(exc.stdout, str) else "",
        ) from exc


def manifest_version() -> str:
    """manifest 里写的工具版本：必须与 `python -m signoff --version` 一致。"""
    return __version__


def _parse_envelope(proc: subprocess.CompletedProcess, step: str) -> dict:
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    payload: dict | None = None
    if stdout:
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError:
            start = stdout.find("{")
            if start >= 0:
                try:
                    payload = json.loads(stdout[start:])
                except json.JSONDecodeError:
                    payload = None
    if payload is None:
        raise CollectError(
            f"{step} 未返回可解析的 JSON（exit={proc.returncode}）",
            step=step,
            detail=(stderr or stdout)[-2000:],
        )
    if not payload.get("ok"):
        err = payload.get("error") or {}
        code = err.get("code") or "UNKNOWN"
        message = f"{step} 失败：{code} {err.get('message') or ''}".strip()
        if code in {"REQUEST_TIMEOUT", "TIMEOUT"}:
            message += _timeout_hint()
        raise CollectError(
            message,
            step=step,
            detail=json.dumps(err, ensure_ascii=False)[:2000],
        )
    return payload


def open_project(cli: str, project: str, *, headless: bool = True, timeout: float = 180.0) -> str:
    proc = run_cli(
        cli,
        ["open", "--path", project.replace("\\", "/"), "--headless", "true" if headless else "false"],
        timeout=timeout,
    )
    payload = _parse_envelope(proc, "open")
    session = (payload.get("value") or {}).get("sessionId")
    if not session:
        raise CollectError("open 未返回 sessionId", step="open", detail=json.dumps(payload)[:1000])
    return str(session)


def close_session(cli: str, session: str, *, destroy: bool = True) -> None:
    try:
        run_cli(cli, ["session", "close", "--session", session, "--destroy", "true"], timeout=90.0)
    except Exception:
        # 关闭失败不应掩盖主流程结果；调用方会再检查 session list
        pass


def invoke(cli: str, session: str, source: str, *, timeout_ms: int = 120_000, work_dir: Path) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    js_path = Path(tempfile.mkstemp(prefix="signoff-", suffix=".js", dir=str(work_dir))[1])
    js_path.write_text(source, encoding="utf-8")
    proc = run_cli(
        cli,
        [
            "invoke",
            "--session",
            session,
            "--code-file",
            str(js_path),
            "--ext-uuid",
            "eda",
            "--timeout",
            str(timeout_ms),
        ],
        timeout=timeout_ms / 1000.0 + 30.0,
    )
    payload = _parse_envelope(proc, f"invoke:{js_path.name}")
    return payload.get("value")


def _render_js(name: str, out_dir: Path, extra: dict[str, str] | None = None) -> str:
    template = (JS_DIR / name).read_text(encoding="utf-8")
    rendered = template.replace("__OUT__", str(out_dir).replace("\\", "/"))
    for key, value in (extra or {}).items():
        rendered = rendered.replace(key, value)
    return rendered


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_tree(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root)).replace("\\", "/")] = sha256_file(p)
    return out


def locate_project(path: str | Path) -> tuple[Path, str | None]:
    """返回（工程根目录，要打开的 .eprj3 文件名）。

    两种真实形态都要支持：
    - `foo.eprj3` 是工程索引文件，工程根目录是它的父目录（本机当前形态）；
    - `foo.eprj3` 本身是目录（旧版文件夹工程）。
    """
    p = Path(path).resolve()
    if p.is_file():
        return p.parent, p.name
    if p.suffix.lower() == ".eprj3":
        return p, None
    candidates = sorted(p.glob("*.eprj3"))
    if len(candidates) == 1:
        return p, candidates[0].name
    return p, None


def _slug(text: str) -> str:
    keep = [c if (c.isalnum() or c in "-_") else "-" for c in text]
    slug = "".join(keep).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:60] or "project"


def collect(
    project: str | Path,
    out_root: str | Path,
    *,
    cli: str | None = None,
    copy_project: bool = True,
    keep_work: bool = True,
    headless: bool = True,
    board: str = "",
    pcb: str = "",
) -> CollectResult:
    """导出一份制造包并把全部产物与哈希写入 manifest。"""
    project_arg = Path(project).resolve()
    if not project_arg.exists():
        raise CollectError(f"工程不存在：{project_arg}", step="collect")
    project_root, project_file = locate_project(project_arg)
    # 开源平台下载的是单个归档（.epro2/.epro）：EDA CLI 能直接打开，
    # 哈希与复制都只针对这个文件，不能把整个下载目录当工程。
    archive = project_file if project_file and Path(project_file).suffix.lower() in (".epro2", ".epro") else ""
    cli_path = find_cli(cli)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = ""
    if board or pcb:
        suffix = "-" + _slug(pcb or board)
    out_dir = Path(out_root).resolve() / f"{_slug(project_root.name)}{suffix}-{stamp}"
    package_dir = out_dir / "package"
    work_dir = out_dir / "_work"
    package_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    result = CollectResult(project=str(project_arg), out_dir=out_dir, package_dir=package_dir)
    if archive:
        archive_path = project_root / archive
        original_hashes = {archive: sha256_file(archive_path)}
    else:
        original_hashes = hash_tree(project_root)

    open_path = project_root / project_file if project_file else project_root
    if copy_project:
        if archive:
            copy_dir = out_dir / "project"
            copy_dir.mkdir(parents=True, exist_ok=True)
            copy_file = copy_dir / archive
            shutil.copy2(project_root / archive, copy_file)
            open_path = copy_file
            result.files["project_copy"] = str(copy_file)
        else:
            copy_dir = out_dir / "project" / project_root.name
            shutil.copytree(project_root, copy_dir)
            open_path = copy_dir / project_file if project_file else copy_dir
            result.files["project_copy"] = str(copy_dir)

    session: str | None = None
    pids_before = _eda_pids()
    try:
        t0 = time.time()
        session = open_project(cli_path, str(open_path), headless=headless)
        result.session_id = session
        result.steps.append({"step": "open", "ms": int((time.time() - t0) * 1000)})

        # 先切到 PCB 文档；后续所有 pcb_* 导出都依赖它
        t0 = time.time()
        selector = {
            "__WANT_BOARD__": (board or "").replace('"', ""),
            "__WANT_PCB__": (pcb or "").replace('"', ""),
        }
        try:
            info = invoke(
                cli_path,
                session,
                _render_js("00_open_pcb.js", package_dir, selector),
                work_dir=work_dir,
            )
        except CollectError as exc:
            # 打开文档与枚举 PCB 都是异步的：CURRENT_PCB_UNKNOWN / NO_PCB_FOUND
            # 在大型多 Board 工程里会偶发（反馈实证 HelloWord 11 块板），重试一次通常就过。
            message = str(exc)
            if not (pcb or board) and ("CURRENT_PCB_UNKNOWN" in message or "NO_PCB_FOUND" in message):
                result.warnings.append(f"选板首次失败（{message.strip()[:80]}），已自动重试一次")
                time.sleep(2.0)
                info = invoke(
                    cli_path,
                    session,
                    _render_js("00_open_pcb.js", package_dir, selector),
                    work_dir=work_dir,
                )
            else:
                raise
        selector_error = info.get("error")
        if selector_error == "PCB_AMBIGUOUS" or selector_error == "BOARD_AMBIGUOUS":
            candidates = "、".join(info.get("candidates") or [])
            raise CollectError(
                f"指定的名称匹配到多个候选（{selector_error}）：{candidates}；请写成完整名称",
                step="open_pcb",
                detail=json.dumps(info, ensure_ascii=False)[:1000],
            )
        if selector_error in ("PCB_NOT_FOUND", "BOARD_NOT_FOUND"):
            available = "、".join(info.get("available") or info.get("availableBoards") or [])
            target = pcb or board
            kind = "PCB" if selector_error == "PCB_NOT_FOUND" else "Board"
            raise CollectError(
                f"没有找到指定的 {kind}：{target}；可选：{available}",
                step="open_pcb",
                detail=json.dumps(info, ensure_ascii=False)[:1000],
            )
        if selector_error in ("PCB_IDENTITY_MISMATCH", "PCB_BOARD_MISMATCH"):
            raise CollectError(
                f"选板身份不一致：请求 {info.get('requested')}，实际打开 {info.get('actual')}；"
                "拒绝用错误的板导出制造包",
                step="open_pcb",
                detail=json.dumps(info, ensure_ascii=False)[:1000],
            )
        (package_dir / "pcb_info.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result.steps.append({"step": "open_pcb", "ms": int((time.time() - t0) * 1000)})
        # 多 Board / 多 PCB 工程（例如核心板 + 测试底板）一次只导出一个 PCB，必须说清楚
        boards = info.get("boards") or []
        pcbs = info.get("pcbs") or []
        if len(boards) > 1 or len(pcbs) > 1:
            chosen = (info.get("current") or {}).get("name") or (pcbs[0].get("name") if pcbs else "")
            result.warnings.append(
                f"工程含 {len(boards)} 个 Board / {len(pcbs)} 个 PCB，本次只导出并签核第一个（{chosen}）；"
                "其余 Board/PCB 需要分别导出后各自签核"
            )

        exports = [
            ("gerber", "10_gerber.js", 180_000, "gerber.zip"),
            ("cpl", "11_cpl.js", 120_000, "cpl.csv"),
            ("bom", "12_bom.js", 120_000, "bom.csv"),
            ("ipc356a", "13_ipc356.js", 120_000, "ipc356a.txt"),
        ]
        for label, js_name, timeout_ms, expected in exports:
            t0 = time.time()
            value = invoke(cli_path, session, _render_js(js_name, package_dir), timeout_ms=timeout_ms, work_dir=work_dir)
            target = package_dir / expected
            if not target.exists():
                raise CollectError(f"{label} 导出后文件不存在：{target}", step=label)
            result.files[label] = str(target)
            result.steps.append(
                {
                    "step": label,
                    "ms": int((time.time() - t0) * 1000),
                    "size": target.stat().st_size,
                    "value": value,
                }
            )

        # 叠层 / 焊盘 / 原理图网表：只读查询，各自单独 invoke
        for label, js_name, timeout_ms in (
            ("stackup", "14_stackup.js", 90_000),
            ("pads", "15_pads.js", 120_000),
            ("components", "17_components.js", 120_000),
            ("sch_netlist", "16_sch_netlist.js", 120_000),
        ):
            t0 = time.time()
            value = invoke(cli_path, session, _render_js(js_name, package_dir), timeout_ms=timeout_ms, work_dir=work_dir)
            target = package_dir / f"{label}.json"
            target.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            result.files[label] = str(target)
            result.steps.append({"step": label, "ms": int((time.time() - t0) * 1000)})

        # 原理图制造网表（PADS 格式）：JS 自己落盘，这里只记录产物
        t0 = time.time()
        value = invoke(cli_path, session, _render_js("16b_sch_netlist_file.js", package_dir), timeout_ms=120_000, work_dir=work_dir)
        netlist_file = package_dir / "sch_netlist.asc"
        if not netlist_file.exists():
            raise CollectError("原理图网表导出后文件不存在", step="sch_netlist_asc")
        result.files["sch_netlist_asc"] = str(netlist_file)
        result.steps.append({"step": "sch_netlist_asc", "ms": int((time.time() - t0) * 1000), "value": value})
    finally:
        if session:
            close_session(cli_path, session)
        # close --destroy 只关会话窗口，无窗口的子进程会留着堵住下一次导出，这里收尾
        killed = cleanup_spawned_eda(pids_before)
        if killed:
            result.steps.append({"step": "cleanup_eda", "killed": killed})

    if archive:
        after = {archive: sha256_file(project_root / archive)}
    else:
        after = hash_tree(project_root)
    changed = sorted(k for k in set(original_hashes) | set(after) if original_hashes.get(k) != after.get(k))
    if changed:
        result.warnings.append(f"原工程文件发生变化（{len(changed)} 个）：{changed[:5]}")
    result.files["original_unchanged"] = str(not changed)

    manifest = {
        "tool": "tapeout-signoff",
        "version": manifest_version(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": str(project_arg),
        "session_id": session,
        "steps": result.steps,
        "warnings": result.warnings,
        "files": {
            name: {"path": str(Path(p)), "size": Path(p).stat().st_size, "sha256": sha256_file(Path(p))}
            for name, p in result.files.items()
            if name not in {"project_copy", "original_unchanged"} and Path(p).is_file()
        },
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    result.manifest_path = manifest_path

    if not keep_work:
        shutil.rmtree(work_dir, ignore_errors=True)
    return result


def collect_all(
    project: str | Path,
    out_root: str | Path,
    *,
    cli: str | None = None,
    copy_project: bool = True,
    keep_work: bool = True,
    headless: bool = True,
) -> list:
    """多 Board / 多 PCB 工程：逐块导出全部 PCB，每块一个独立制造包。

    实现方式：先按默认方式导出第一块（这次调用会把工程里所有 Board/PCB 列进
    pcb_info.json），再对剩余 PCB 逐个调用 collect(pcb=名字)。
    每块板都有独立的 manifest 与哈希校验，最后写一份 collect-all.json 汇总。
    """
    out_root_path = Path(out_root).resolve()
    first = collect(
        project,
        out_root_path,
        cli=cli,
        copy_project=copy_project,
        keep_work=keep_work,
        headless=headless,
    )
    info_path = Path(first.package_dir) / "pcb_info.json"
    info = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
    names = [item.get("name", "") for item in (info.get("pcbs") or []) if item.get("name")]
    first_name = ((info.get("current") or {}).get("name") or "")
    results = [first]
    failures = []
    # 第一块已经按默认方式导出过，不要重复导出
    pending = [name for name in names if name != first_name]
    for name in pending:
        try:
            results.append(
                collect(
                    project,
                    out_root_path,
                    cli=cli,
                    copy_project=False,
                    keep_work=keep_work,
                    headless=headless,
                    pcb=name,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 单块失败不影响其余板
            failures.append({"pcb": name, "error": str(exc)[:500]})

    summary = {
        "tool": "tapeout-signoff",
        "project": str(Path(project).resolve()),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "boards": len(info.get("boards") or []),
        "pcbs": len(names),
        "exported": [
            {
                "pcb": (json.loads((Path(item.package_dir) / "pcb_info.json").read_text(encoding="utf-8")).get("current") or {}).get("name", "")
                if (Path(item.package_dir) / "pcb_info.json").exists()
                else "",
                "package": str(item.package_dir),
                "manifest": str(item.manifest_path),
                "warnings": item.warnings,
            }
            for item in results
        ],
        "failures": failures,
    }
    out_root_path.mkdir(parents=True, exist_ok=True)
    (out_root_path / "collect-all.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for item in results:
        # 逐块导出模式下，"本次只导出第一个"的提示已经不适用，换成范围说明
        item.warnings = [w for w in item.warnings if not w.startswith("工程含")]
        item.warnings.append(
            f"多 Board 工程逐块导出：本次共 {len(results)}/{len(names)} 个 PCB；汇总见 {out_root_path / 'collect-all.json'}"
        )
    return results
