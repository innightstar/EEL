# Ensure the whole Redis topology is up (idempotent).
# Order: master 6380 -> replica 6379 -> sentinels 26379/26380.
$ErrorActionPreference = "Stop"
$redisDir = "D:\Redis"
$exe = Join-Path $redisDir "redis-server.exe"
$sentinelExe = Join-Path $redisDir "redis-sentinel.exe"
$log = Join-Path $redisDir "autostart.log"

function Write-Log([string]$message) {
    Add-Content -Path $log -Value ((Get-Date -Format s) + " " + $message) -Encoding utf8
}

function Test-Port([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $port, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(500)) {
            $client.EndConnect($async)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-Port([int]$port, [int]$seconds = 15) {
    for ($i = 0; $i -lt ($seconds * 2); $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Port $port) { return $true }
    }
    return $false
}

function Ensure-Redis([string]$config, [int]$port, [string]$label) {
    if (Test-Port $port) {
        Write-Log ($label + " already running (port " + $port + ")")
        return
    }
    Start-Process -FilePath $exe -ArgumentList $config -WorkingDirectory $redisDir -WindowStyle Hidden
    if (Wait-Port $port) {
        Write-Log ($label + " started (port " + $port + ")")
    } else {
        Write-Log ($label + " FAILED to start (port " + $port + ")")
    }
}

function Ensure-Sentinel([string]$config, [int]$port, [string]$label) {
    if (Test-Port $port) {
        Write-Log ($label + " already running (port " + $port + ")")
        return
    }
    Start-Process -FilePath $sentinelExe -ArgumentList $config -WorkingDirectory $redisDir -WindowStyle Hidden
    if (Wait-Port $port) {
        Write-Log ($label + " started (port " + $port + ")")
    } else {
        Write-Log ($label + " FAILED to start (port " + $port + ")")
    }
}

Ensure-Redis "replica.conf" 6380 "redis-master"
Ensure-Redis "redis.conf" 6379 "redis-replica"
Ensure-Sentinel "sentinel-1.conf" 26379 "sentinel-1"
Ensure-Sentinel "sentinel-2.conf" 26380 "sentinel-2"

$c1 = Join-Path $redisDir "redis-cli.exe"
if ((Test-Port 26379) -and (Test-Port 26380)) {
    Write-Log ("sentinel master: " + ((& $c1 -p 26379 sentinel get-master-addr-by-name eel-master 2>$null) -join ":"))
}
