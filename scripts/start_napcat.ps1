# Ensure NapCat (injected QQ) is running and logged in.
# Idempotent: if OneBot HTTP (port 3000) is already serving and online, exit.
$napcatDir = "D:\NapCat"
$log = Join-Path "C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace\eel-replica\runs" "napcat-start.log"
$oneBotConfig = Join-Path $napcatDir "config\onebot11_242649208.json"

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

function Test-Online {
    try {
        $token = ""
        if (Test-Path $oneBotConfig) {
            $cfg = Get-Content $oneBotConfig -Encoding utf8 -Raw | ConvertFrom-Json
            $token = [string]$cfg.network.httpServers[0].token
        }
        $headers = @{ "Authorization" = ("Bearer " + $token) }
        $result = Invoke-RestMethod -Uri "http://127.0.0.1:3000/get_status" -Method Post `
            -ContentType "application/json" -Headers $headers -Body "{}" -TimeoutSec 5
        return [bool]$result.data.online
    } catch {
        return $false
    }
}

if (Test-Port 3000) {
    if (Test-Online) {
        Write-Log "NapCat already online, skip"
        exit 0
    }
    Write-Log "port 3000 is up but QQ is not online; killing QQ and relaunching NapCat"
}

# Plain QQ started by the registry Run key has no NapCat injection.
Get-Process QQ -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

Write-Log "launching NapCat (D:\NapCat\launcher-user.bat)"
Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "cd /d D:\NapCat && launcher-user.bat" `
    -WorkingDirectory $napcatDir -WindowStyle Hidden

for ($i = 0; $i -lt 180; $i++) {
    Start-Sleep -Seconds 1
    if ((Test-Port 3000) -and (Test-Online)) {
        Write-Log ("NapCat online after " + $i + "s")
        exit 0
    }
}
Write-Log "NapCat FAILED to come online within 180s"
exit 1
