param(
    [switch]$Watch,          # 守护模式：进程没了自动拉起
    [string]$Backend = "acp",
    [string]$Initiative = "on",
    [string]$GroupGate = "semantic",
    [string]$Mic = "off",
    [int]$Port = 8080
)

# 一键启动 / 守护 bot。
# 为什么需要它：之前 bot 死了没人知道——"不回话"只能靠翻日志猜。
# 现在有 /health、有统一启动口、有守护循环。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
Set-Location $root

$py = "C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if (-not (Test-Path $py)) { throw "找不到 python: $py" }

# API key 从 DSH 的 .env 读，不写死在脚本里
$env:PYTHONIOENCODING = "utf-8"
$key = ""
Get-Content "$env:USERPROFILE\.dsh\.env" -Encoding utf8 -ErrorAction SilentlyContinue |
    ForEach-Object { if ($_ -match "^DEEPSEEK_API_KEY=(.+)$") { $key = $Matches[1].Trim() } }
if ($key) {
    $env:VISION_BASE_URL = "https://api.deepseek.com"
    $env:VISION_API_KEY = $key
    $env:VISION_MODEL = "deepseek-flash"
} else {
    Write-Host "警告：没读到 DEEPSEEK_API_KEY，视觉/门控/记忆抽取会不可用" -ForegroundColor Yellow
}

function Stop-Existing {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match "run_qq_bot" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

function Start-Bot {
    Stop-Existing
    $args = @(
        "-u", "scripts/run_qq_bot.py",
        "--backend", $Backend,
        "--send", "never",
        "--hot-sentinel", "127.0.0.1:26379,127.0.0.1:26380",
        "--adversary", "on",
        "--evolve", "on",
        "--amend", "on",
        "--memory", "on",
        "--group-gate", $GroupGate,
        "--gate-name", "鲸鱼娘",
        "--initiative", $Initiative,
        "--mic", $Mic,
        "--initiative-prob", "0.03",
        "--initiative-idle", "180",
        "--initiative-cooldown", "900",
        "--explore", "on",
        "--explore-interval", "120",
        "--explore-idle", "60",
        "--explore-per-hour", "2",
        "--review", "on",
        "--port", "$Port",
        "--host", "0.0.0.0",
        "--base-url", "http://127.0.0.1:3000",
        "--data-dir", "$root\runs\qq-bot"
    )
    Start-Process -FilePath $py -ArgumentList $args -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput "$root\runs\bot.out.log" `
        -RedirectStandardError "$root\runs\bot.err.log"
}

function Wait-Healthy([int]$Seconds = 40) {
    $check = Join-Path $root "scripts\healthcheck.py"
    for ($i = 0; $i -lt $Seconds; $i++) {
        & $py $check 2>$null
        if ($LASTEXITCODE -eq 0) {
            $raw = & $py $check --json 2>$null
            try { return ($raw | ConvertFrom-Json) } catch { return @{ ok = $true } }
        }
        Start-Sleep -Seconds 1
    }
    return $null
}

function Show-Health {
    $check = Join-Path $root "scripts\healthcheck.py"
    & $py $check 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "健康检查失败：服务没在监听 /health" -ForegroundColor Red
        return $false
    }
    $raw = & $py $check --json 2>$null
    try {
        $r = $raw | ConvertFrom-Json
        Write-Host ("健康: 运行 {0}s · 处理 {1} · 跳过 {2} · 门控拦 {3} · 拒绝 {4}" -f `
            $r.uptime_s, $r.handled, $r.skipped, $r.gated, $r.denied) -ForegroundColor Green
        if ($r.errors -and $r.errors.Count -gt 0) {
            Write-Host ("最近错误: " + ($r.errors -join " | ")) -ForegroundColor Yellow
        }
    } catch {
        Write-Host "健康检查通过" -ForegroundColor Green
    }
    return $true
}

if (-not $Watch) {
    Start-Bot
    $health = Wait-Healthy
    if ($health) {
        Write-Host "已启动。" -ForegroundColor Green
        Show-Health
    } else {
        Write-Host "启动后 40s 内没通过健康检查，看日志：" -ForegroundColor Red
        Get-Content "$root\runs\bot.err.log" -Encoding utf8 -ErrorAction SilentlyContinue |
            Select-Object -Last 15
        exit 1
    }
    exit 0
}

# 守护模式
Write-Host "守护模式：每 10s 检查一次，进程没了自动拉起（Ctrl-C 退出）" -ForegroundColor Cyan
Start-Bot
Start-Sleep -Seconds 5
while ($true) {
    $alive = (Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match "run_qq_bot" } | Measure-Object).Count -gt 0
    if (-not $alive) {
        Write-Host ("[{0}] 发现 bot 不在，重启" -f (Get-Date -Format "HH:mm:ss")) -ForegroundColor Yellow
        Start-Bot
        Start-Sleep -Seconds 10
    }
    if (-not (Show-Health)) {
        Write-Host "进程在但 /health 不通，可能卡死，重启" -ForegroundColor Yellow
        Start-Bot
        Start-Sleep -Seconds 10
    }
    Start-Sleep -Seconds 10
}
