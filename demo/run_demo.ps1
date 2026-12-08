<#
投板签核 现场演示脚本（Windows PowerShell）

作用：把录屏要用的四条命令按顺序跑一遍，每步之间停顿，方便边操作边讲解。
用法（仓库根目录）：
    powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1            # 完整演示（含真实工程导出）
    powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1 -Offline   # 跳过导出，用内置样本

说明：
- -Offline 不依赖嘉立创EDA专业版，用仓库内置的真实制造包快照（signoff\fixtures\ch224k）。
- 真实导出需要本机安装嘉立创EDA专业版；路径默认 C:\Program Files\lceda-pro\lceda-pro.exe，
  可用 -Cli 或环境变量 LCEDA_CLI 覆盖。
- 每一步都会打印耗时，方便按真实数字讲解；不要改脚本里的等待时长。
#>
[CmdletBinding()]
param(
    [string]$Project = "",
    [string]$OutDir = "out\demo",
    [string]$Cli = "",
    [switch]$Offline,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Write-Step([string]$n, [string]$title) {
    Write-Host ""
    Write-Host ("=" * 78) -ForegroundColor Cyan
    Write-Host ("步骤 {0}  {1}" -f $n, $title) -ForegroundColor Cyan
    Write-Host ("=" * 78) -ForegroundColor Cyan
}

function Wait-Key {
    if ($NoPause) { return }
    Write-Host ""
    Write-Host "按回车继续……" -ForegroundColor DarkGray
    [void](Read-Host)
}

function Get-Python {
    foreach ($p in @("$root\.venv\Scripts\python.exe", "$root\venv\Scripts\python.exe")) {
        if (Test-Path $p) { return $p }
    }
    return "python"
}

$py = Get-Python
Write-Host "仓库根目录：$root"
Write-Host "Python     ：$py"
& $py -m signoff --version

Write-Step 1 "能力总览：四条子命令"
Write-Host "collect    从嘉立创EDA工程一键导出制造包（Gerber/钻孔/CPL/BOM/IPC-356/叠层/网表）"
Write-Host "check      对工程或制造包做三源同构签核，输出 json/md/html/png"
Write-Host "selftest   用仓库内置真实样本离线跑一遍"
Write-Host "benchmark  缺陷注入基准：40 个单点变异体，统计召回与耗时"
& $py -m signoff --help
Wait-Key

if (-not $Offline) {
    Write-Step 2 "真实导出：从 .eprj3 工程生成制造包"
    if (-not $Project) {
        Write-Host "未提供 -Project，改用内置样本（等同 -Offline）。" -ForegroundColor Yellow
        $Offline = $true
    } else {
        $args = @("-m", "signoff", "collect", $Project, "--out", $OutDir)
        if ($Cli) { $args += @("--cli", $Cli) }
        Write-Host ("执行：{0} {1}" -f $py, ($args -join " "))
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        & $py @args
        $sw.Stop()
        Write-Host ("导出耗时：{0:N0} ms" -f $sw.Elapsed.TotalMilliseconds)
        Write-Host "要点：只写工作副本，原工程前后哈希一致；每个产物一次扩展调用，失败只重试这一步。" -ForegroundColor DarkGray
        Wait-Key
    }
}

if ($Offline) {
    Write-Step 3 "好板签核（内置样本，离线可复现）"
    & $py -m signoff check "signoff\fixtures\ch224k" --out "$OutDir\check-fixture"
} else {
    Write-Step 3 "好板签核（对刚导出的制造包）"
    $pkg = Get-ChildItem -Path $OutDir -Recurse -Directory -Filter "package" |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $pkg) { throw "在 $OutDir 下找不到 package 目录，请先跑步骤 2。" }
    & $py -m signoff check $pkg.FullName --out "$OutDir\check"
    Write-Host "产物：report.json / report.md / index.html / board.png" -ForegroundColor DarkGray
}
Wait-Key

Write-Step 4 "缺陷注入演示：层偏 0.20mm 与真实短路"
Write-Host "不修改工程、不修改制造包，只在内存里改图元，跑完立刻还原。" -ForegroundColor DarkGray
& $py "demo\mutants_demo.py"
Wait-Key

Write-Step 5 "缺陷注入基准：召回与耗时"
& $py -m signoff benchmark --out "$OutDir\benchmark"
Write-Host "命中定义：出现该缺陷类型允许的代码，而不是随便报一条。" -ForegroundColor DarkGray
Wait-Key

Write-Step 6 "异常处理：制造包缺文件 / 工程路径不存在"
& $py "demo\abnormal_demo.py"
Write-Host "退出码分开：板子不合格 = 2；工具自身出错 = 1。流水线据此区分。" -ForegroundColor DarkGray

Write-Host ""
Write-Host ("演示结束。产物目录：{0}" -f (Join-Path $root $OutDir)) -ForegroundColor Green