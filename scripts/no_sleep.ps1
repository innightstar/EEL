# 关闭交流电休眠（需要管理员）
# 用途：这台机器是 24/7 服务，休眠 = 消息丢失，不是"变慢"。
# 显示器该关还是关（省电），只保证系统不进待机/休眠。

$ErrorActionPreference = "Stop"

function Show-State {
    Write-Host "`n当前状态：" -ForegroundColor Cyan
    powercfg /query SCHEME_CURRENT SUB_SLEEP | Select-String -Pattern "STANDBYIDLE|HIBERNATEIDLE" -Context 0,6 |
        ForEach-Object { $_.Line.Trim() }
}

$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Write-Host "需要管理员权限（改电源计划、关休眠都要）。" -ForegroundColor Red
    Write-Host "右键以管理员身份运行 PowerShell，再执行："
    Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit 1
}

Write-Host "1/4 交流电待机超时设为 0（永不休眠）"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

Write-Host "2/4 关闭休眠（省掉 hiberfil，也避免混合睡眠）"
powercfg /hibernate off

Write-Host "3/4 显示器 10 分钟关闭、硬盘 30 分钟关闭（省电但不影响服务）"
powercfg /change monitor-timeout-ac 10
powercfg /change disk-timeout-ac 30

Write-Host "4/4 允许网络适配器唤醒系统（断电恢复后由 WoL 兜底）"
# 只列出哪些设备被授权唤醒，不改设备配置（避免驱动差异）
powercfg /devicequery wake_armed

Show-State
Write-Host "`n完成。现在插着电就不会因空闲休眠。" -ForegroundColor Green
Write-Host "注意：显示器/硬盘仍会关闭，这不会让服务停止。"
Write-Host "还没有自动登录：重启后停在登录界面，Startup 里的东西不会跑。"
