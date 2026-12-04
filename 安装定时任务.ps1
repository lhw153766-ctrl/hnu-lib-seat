# 安装 / 卸载 Windows 计划任务：每天 21:59:30 自动抢座
# 用法（在当前目录打开 PowerShell）：
#   .\安装定时任务.ps1              安装（默认每天 21:59:30 启动）
#   .\安装定时任务.ps1 -At 21:59:30 指定时间
#   .\安装定时任务.ps1 -Test        立刻按配置抢一次（测试用）
#   .\安装定时任务.ps1 -Remove      卸载计划任务
param(
    [string]$At = "21:59:00",
    [switch]$Test,
    [switch]$Remove,
    [string]$TaskName = "HNU-Seat-图书馆抢座"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

# 1) 找 python
$py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command py.exe -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw "没找到 Python，请先安装 Python 3.9+ 并勾选 Add to PATH" }
Write-Host "Python: $py"

# 2) 依赖
Write-Host "检查依赖 ..."
& $py -c "import requests, cryptography" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "安装依赖 requests / cryptography ..."
    & $py -m pip install -r (Join-Path $root "requirements.txt") -q
}

# 3) 会话检查
if (-not (Test-Path (Join-Path $root "session.json"))) {
    Write-Host "`n[!] 还没有 session.json，先抓会话：" -ForegroundColor Yellow
    Write-Host "    1. PC 微信打开「湖南大学图书馆」小程序 -> 座位预约"
    Write-Host "    2. 完全退出微信（托盘右键 -> 退出微信）"
    Write-Host "    3. 运行：python get_session.py`n"
}

if ($Test) {
    Write-Host "`n=== 立刻按 config.json 抢一次 ===" -ForegroundColor Cyan
    & $py -X utf8 (Join-Path $root "hnu_seat.py") now
    exit
}

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "已删除计划任务：$TaskName"
    exit
}

# 4) 注册计划任务
$pythonw = Join-Path (Split-Path -Parent $py) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $py }

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument "-X utf8 `"$root\autopilot.py`" --once" -WorkingDirectory $root

$trigger = New-ScheduledTaskTrigger -Daily -At $At

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -WakeToRun -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "`n已安装计划任务：$TaskName" -ForegroundColor Green
Write-Host "  触发时间：每天 $At（需保持当前 Windows 账号登录）"
Write-Host "  工作目录：$root"
Write-Host "  运行日志：$root\logs\seat.log"
Write-Host "`n查看：  Get-ScheduledTask -TaskName '$TaskName'"
Write-Host "立即跑：.\安装定时任务.ps1 -Test"
Write-Host "卸载：  .\安装定时任务.ps1 -Remove`n"
