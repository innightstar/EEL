# EEL boot orchestrator (formerly run by Startup\EEL-Boot.cmd; autostart
# removed 2026-12-27; run manually when needed).
# Order: Redis topology -> NapCat/QQ -> sentinels -> bot.
# ASCII only: Windows PowerShell 5 reads BOM-less files as ANSI.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$root = "C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace\eel-replica"
$py = "C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
$log = Join-Path $root "runs\boot-eel.log"

function Write-Log([string]$message) {
    Add-Content -Path $log -Value ((Get-Date -Format s) + " " + $message) -Encoding utf8
}

function Test-Health {
    & $py (Join-Path $root "scripts\healthcheck.py") 2>$null
    return ($LASTEXITCODE -eq 0)
}

Write-Log "==== boot start ===="

# 1) Redis: master 6380, replica 6379, sentinels 26379/26380
try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "scripts\start_redis.ps1") -WindowStyle Hidden
} catch {
    Write-Log ("start_redis failed: " + $_.Exception.Message)
}
Write-Log "redis step done"

# 2) NapCat (injected QQ; auto-login account from webui.json)
try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "scripts\start_napcat.ps1") -WindowStyle Hidden
} catch {
    Write-Log ("start_napcat failed: " + $_.Exception.Message)
}
Write-Log "napcat step done"

# 2.5) RVC voice worker (woyanisha08 ONNX, localhost:5057)
try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "scripts\start_rvc.ps1") -WindowStyle Hidden
} catch {
    Write-Log ("start_rvc failed: " + $_.Exception.Message)
}
Write-Log "rvc step done"

# 3) Sentinels (start only missing ids)
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue
foreach ($id in @("s1", "s2", "s3")) {
    $running = $procs | Where-Object {
        $_.CommandLine -match "run_sentinel\.py" -and $_.CommandLine -match ("--id\s+" + $id + "(\s|$)")
    }
    if ($running) {
        Write-Log ("sentinel " + $id + " already running")
        continue
    }
    Start-Process -FilePath $py -ArgumentList @(
        "-u", "scripts/run_sentinel.py", "--id", $id, "--interval", "10",
        "--sentinel-addrs", "127.0.0.1:26379,127.0.0.1:26380",
        "--qq-watch", "on", "--qq-interval", "300", "--keep-awake", "on"
    ) -WorkingDirectory $root -WindowStyle Hidden
    Write-Log ("started sentinel " + $id)
    Start-Sleep -Milliseconds 400
}

# 4) Bot: wait for health; if still down after 45s, start it directly.
$healthy = $false
for ($i = 0; $i -lt 30; $i++) {
    if (Test-Health) { $healthy = $true; break }
    Start-Sleep -Seconds 2
}
if (-not $healthy) {
    Write-Log "bot not healthy after 60s; starting via start_bot.ps1"
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", (Join-Path $root "scripts\start_bot.ps1"),
        "-Initiative", "on"
    ) -WindowStyle Hidden
    for ($i = 0; $i -lt 60; $i++) {
        if (Test-Health) { $healthy = $true; break }
        Start-Sleep -Seconds 2
    }
}
if ($healthy) {
    Write-Log "==== boot done: healthy ===="
} else {
    Write-Log "==== boot done: NOT healthy (check bot.err.log / bot.log) ===="
}
