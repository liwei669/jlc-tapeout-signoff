"""提交前自检：把「能不能提交」变成一次可重跑的命令。

本地检查不需要网络；加 --online 会额外查询 GitHub 仓库公开性、Topics、Release、
GitHub Pages 与最新 CI 结果（公开仓库的只读 API 不需要令牌）。

用法（仓库根目录）：
    python tools/pre_submit_check.py
    python tools/pre_submit_check.py --online
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "liwei669/jlc-tapeout-signoff"
PAGES_URL = f"https://{REPO.split('/')[0]}.github.io/{REPO.split('/')[1]}/"
API = f"https://api.github.com/repos/{REPO}"
HASHTAGS = ("#嘉立创EDA AI生态热身赛", "#嘉立创EDA CLI API AI硬件开发工具生态热身赛")
def _github_headers() -> dict:
    """可选携带 GitHub Token（GITHUB_TOKEN / GH_TOKEN），避免匿名 API 限流。"""
    import os

    headers = {"User-Agent": "tapeout-signoff-pre-submit-check", "Accept": "application/vnd.github+json"}
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


UA = _github_headers()

results: list[tuple[bool, str, str]] = []


def record(ok: bool, title: str, detail: str = "") -> None:
    results.append((ok, title, detail))


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def check_local() -> None:
    # 1. 工作区与分支
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    record(not status.stdout.strip(), "工作区干净", "有未提交改动" if status.stdout.strip() else "")
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    record(branch.stdout.strip() == "main", "当前分支为 main", branch.stdout.strip())

    # 2. 必备文档
    required = [
        "README.md",
        "README.en.md",
        "CHANGELOG.md",
        "LICENSE",
        "docs/usage.md",
        "docs/usage.en.md",
        "docs/acceptance.md",
        "docs/submission.md",
        "docs/record-card.md",
        "docs/demo-script.md",
        "docs/benchmark.md",
        "docs/evidence/fresh-clone-check.md",
        "docs/evidence/README.md",
        "integrations/README.md",
        "requirements.txt",
        "pyproject.toml",
    ]
    missing = [name for name in required if not (ROOT / name).is_file()]
    record(not missing, "必备文件齐全", "缺少：" + ", ".join(missing) if missing else "")

    # 3. README 首屏要素（评委前 40 行能看到的）
    head = "\n".join(read("README.md").splitlines()[:40])
    for label, token in (
        ("首屏含在线示例链接", "liwei669.github.io/jlc-tapeout-signoff"),
        ("首屏含 30 秒速览", "30 秒了解"),
        ("首屏含一条离线命令", "signoff selftest"),
        ("首屏含 MCP 说明", "MCP"),
    ):
        record(token in head, label, token)

    # 4. 提交文案含两个话题标签
    submission = read("docs/submission.md")
    for tag in HASHTAGS:
        record(tag in submission, f"提交文案含话题 {tag}", "")
    record("仓库地址" in submission and "https://github.com/" in submission, "提交文案含仓库地址", "")

    # 5. 验收表状态
    acceptance = read("docs/acceptance.md")
    record("已达成" in acceptance, "验收表有结论分布", "")
    pending = "演示视频" in acceptance and "未达成" in acceptance
    record(True, "演示视频状态（提示，不计为失败）", "仍标未达成，录完视频后更新" if pending else "已标记达成")

    # 6. 仓库一致性自检
    audit = subprocess.run([sys.executable, str(ROOT / "tools" / "repo_audit.py")], cwd=ROOT, capture_output=True, text=True)
    record(audit.returncode == 0, "仓库一致性自检通过", audit.stdout.strip().splitlines()[-1] if audit.stdout.strip() else "")


def _fetch_with_curl(url: str) -> dict | None:
    """部分 Windows 网络里 urllib 的 TLS 栈会握手失败，退回系统 curl（走 schannel）。"""
    import shutil

    curl = shutil.which("curl") or shutil.which("curl.exe")
    if not curl:
        return None
    try:
        completed = subprocess.run(
            [curl, "-sS", "--max-time", "30", "-H", "Accept: application/vnd.github+json", url],
            capture_output=True,
            text=True,
            timeout=45,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None


def fetch_text(url: str, attempts: int = 2) -> tuple[int, str] | None:
    """取网页文本：先 urllib，失败退回系统 curl（带 -L 跟随跳转）。"""
    import shutil

    for _ in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError):
            continue
    curl = shutil.which("curl") or shutil.which("curl.exe")
    if not curl:
        return None
    try:
        completed = subprocess.run(
            [curl, "-sSL", "--max-time", "30", "-w", "\n%{http_code}", url],
            capture_output=True,
            text=True,
            timeout=45,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    body, _, status = completed.stdout.rpartition("\n")
    try:
        return int(status.strip()), body
    except ValueError:
        return None


def fetch_json(url: str, attempts: int = 3) -> dict | None:
    last_error: Exception | None = None
    for index in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
            last_error = exc
            if index + 1 < attempts:
                import time

                time.sleep(2)
    # urllib 失败时用系统 curl 再试一次（这台机器上 git/curl 的 schannel 能通、OpenSSL 栈不一定）
    payload = _fetch_with_curl(url)
    if payload is not None:
        return payload
    if last_error:
        print(f"  (查询 {url} 失败：{last_error})")
    return None


def check_online() -> None:
    repo = fetch_json(API)
    if not isinstance(repo, dict) or "private" not in repo:
        record(False, "GitHub 仓库可访问", "API 请求失败（网络或仓库状态）")
        return
    record(repo.get("private") is False, "仓库公开", "private=true" if repo.get("private") else "")
    record(bool(repo.get("description")), "仓库简介已填写", repo.get("description", "")[:50])
    topics = repo.get("topics") or []
    record(len(topics) >= 5, "GitHub Topics ≥5", f"当前 {len(topics)} 个")

    def as_list(payload: object) -> list:
        """API 出错时返回的是 {"message": ...} 字典，不能当列表用。"""
        return payload if isinstance(payload, list) else []

    releases = as_list(fetch_json(f"{API}/releases?per_page=10"))
    record(len(releases) >= 2, "至少两个 Release", "、".join(item.get("tag_name", "") for item in releases))

    runs_payload = fetch_json(f"{API}/actions/runs?per_page=1")
    runs = (runs_payload.get("workflow_runs") if isinstance(runs_payload, dict) else None) or []
    runs = [item for item in runs if isinstance(item, dict)]
    if runs:
        latest = runs[0]
        record(
            latest.get("conclusion") == "success",
            "最新 CI 通过",
            f"{latest.get('head_sha', '')[:7]} {latest.get('conclusion')}",
        )
    else:
        record(False, "最新 CI 通过", "查询不到 workflow run")

    page = fetch_text(PAGES_URL)
    if page is None:
        record(False, "在线示例可访问", PAGES_URL)
    else:
        status, body = page
        record(status == 200, "在线示例可访问", f"{PAGES_URL} -> HTTP {status}")
        record("在线示例报告" in body, "在线示例页含说明横幅", "")


def main() -> int:
    parser = argparse.ArgumentParser(description="提交前自检")
    parser.add_argument("--online", action="store_true", help="额外检查 GitHub 仓库、Release、Pages 与 CI")
    args = parser.parse_args()

    check_local()
    if args.online:
        check_online()

    failures = [item for item in results if not item[0]]
    for ok, title, detail in results:
        mark = "PASS" if ok else "FAIL"
        suffix = f"  ({detail})" if detail else ""
        print(f"[{mark}] {title}{suffix}")
    print()
    print(f"合计 {len(results)} 项，失败 {len(failures)} 项。")
    if failures:
        print("提交前必须修掉上面的 FAIL 项。")
        return 1
    print("可以提交：仓库、文档、证据、在线示例与 CI 都就绪；只剩录制视频并在提交页填写链接。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
