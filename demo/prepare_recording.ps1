# 录屏前预跑：一条命令完成所有准备工作，并打印录制时该敲的命令
#
# 用法（仓库根目录，Windows PowerShell 5.1 / PowerShell 7 均可）：
#   powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1
#   powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1 -Project "C:\boards\board.eprj3"
#
# 做四件事：
#   1. 找到解释器（优先 .venv），确认版本号；
#   2. 跑离线自检、四个单点变异、缺陷注入基准，全部通过才算准备好；
#   3. 传了 -Project 就顺手跑一次真实导出（录屏时再跑第二次会快很多）；
#   4. 打印录制时要用的具体命令，含刚生成的 package 真实路径，直接复制。

param(
    [string]$Project = "",
    [string]$OutDir = "out\signoff"
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host ("=" * 78)
    Write-Host $Text
    Write-Host ("=" * 78)
}

function Fail([string]$Text) {
    Write-Host "[失败] $Text" -ForegroundColor Red
    exit 2
}

function Get-Python {
    foreach ($candidate in @(".\.venv\Scripts\python.exe", ".\venv\Scripts\python.exe")) {
        if (Test-Path $candidate) { return $candidate }
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    Fail "找不到 Python，请先在仓库根目录执行 python -m venv .venv 并 pip install -r requirements.txt"
}

$py = Get-Python
Write-Host "解释器：$py"
Write-Host "仓库：$repo"

Write-Step "1/5 版本与依赖"
& $py -m signoff --version
if ($LASTEXITCODE -ne 0) { Fail "--version 失败，依赖没装好" }

Write-Step "2/5 离线自检（内置真实制造包）"
& $py -m signoff selftest
if ($LASTEXITCODE -ne 0) { Fail "selftest 未通过，先修好再录" }

Write-Step "3/5 四个单点变异（录屏 2:25 镜头）"
& $py demo\mutants_demo.py
if ($LASTEXITCODE -ne 0) { Fail "mutants_demo 未全中，先看输出" }

Write-Step "4/5 缺陷注入基准（录屏 3:30 镜头）"
& $py -m signoff benchmark --out out\benchmark
if ($LASTEXITCODE -ne 0) { Fail "benchmark 检查失败（召回不足或干净板有 error）" }

Write-Step "5/5 真实导出预跑"
if (-not $Project) {
    Write-Host "未传 -Project，跳过真实导出。"
    Write-Host "需要拍真实导出镜头时这样跑："
    Write-Host '  powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1 -Project "<工程.eprj3 的路径>"'
} elseif (-not (Test-Path $Project)) {
    Fail "工程不存在：$Project"
} else {
    $running = @(Get-Process lceda-pro -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        Write-Host "注意：本机已有 $($running.Count) 个 lceda-pro 进程。" -ForegroundColor Yellow
        Write-Host "      如果是上次导出残留（没有窗口），先关掉再导出，否则会请求超时："
        Write-Host "        Get-Process lceda-pro | Where-Object { -not \$_.MainWindowTitle } | Stop-Process -Force"
        Write-Host "      工具收尾会自动结束本次拉起的进程，这里只需清理历史残留。"
        Write-Host ""
    }
    $started = Get-Date
    & $py -m signoff collect $Project --out $OutDir
    if ($LASTEXITCODE -ne 0) { Fail "导出失败，录屏时改用 demo\run_demo.ps1 -Offline" }
    $elapsed = [int]((Get-Date) - $started).TotalSeconds
    $latest = Get-ChildItem $OutDir -Directory | Sort-Object LastWriteTime | Select-Object -Last 1
    $package = Join-Path $latest.FullName "package"
    # 录屏时终端提示符在仓库根目录，打印相对路径：既能直接粘贴，也不暴露用户名
    $relPackage = "$OutDir\$($latest.Name)\package"
    if ([System.IO.Path]::IsPathRooted($OutDir)) {
        $relPackage = Resolve-Path -Relative $package
    }
    Write-Host ""
    Write-Host "本次导出耗时 ${elapsed}s（第二次会明显更快）。"
    Write-Host "录屏时 1:35 镜头用这条命令（仓库根目录直接粘贴）："
    Write-Host ""
    Write-Host ('  python -m signoff check "' + $relPackage + '"')
    Write-Host ""
    Write-Host "要看报告的路径（相对仓库根目录）："
    Write-Host ("  " + (Split-Path -Parent $relPackage) + "\report")
    Write-Host ""
    Write-Host "注：目录名来自工程文件夹名；若要连工程名一起脱敏，先把整个工程文件夹复制并改名，再对副本执行 collect。"
}

Write-Step "准备完成"
Write-Host "按 docs\record-card.md 的主表顺序录制；终端宽度建议 >= 120 列。"
Write-Host "录前确认：没有窗口露出私人路径与 .env。"
