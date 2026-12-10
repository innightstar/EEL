# 确保 Redis 在跑（幂等：已在跑就直接退出）
$ErrorActionPreference = "Stop"
$redisDir = "D:\Redis"
$exe = Join-Path $redisDir "redis-server.exe"
$cli = Join-Path $redisDir "redis-cli.exe"
$log = Join-Path $redisDir "autostart.log"

function Test-Redis {
    try {
        $pong = & $cli -h 127.0.0.1 -p 6379 ping 2>$null
        return ($pong -match "PONG")
    } catch {
        return $false
    }
}

if (Test-Redis) {
    Add-Content -Path $log -Value "$(Get-Date -Format s) 已在运行，跳过" -Encoding utf8
    exit 0
}

if (-not (Test-Path $exe)) {
    Add-Content -Path $log -Value "$(Get-Date -Format s) 找不到 $exe" -Encoding utf8
    exit 1
}

# 注意：配置必须用**相对路径** + 工作目录。
# msys2 构建把参数当 POSIX 路径，"D:\Redis\redis.conf" 会被解析成
# "/Redis/D:\Redis\redis.conf" 然后 startup 失败。
Start-Process -FilePath $exe -ArgumentList "redis.conf" `
    -WorkingDirectory $redisDir -WindowStyle Hidden

for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 300
    if (Test-Redis) {
        Add-Content -Path $log -Value "$(Get-Date -Format s) 启动成功" -Encoding utf8
        exit 0
    }
}

Add-Content -Path $log -Value "$(Get-Date -Format s) 启动后仍无响应" -Encoding utf8
exit 1
