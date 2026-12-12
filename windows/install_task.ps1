# Registers a Windows Scheduled Task that runs the collector every hour and
# shortly after the user logs on. No admin rights needed (current user only).
# Run via install_task.bat (double-click) from the repository root.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$TaskName = "TapoHeatingTracker"
$Pythonw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "Virtual environment not found. Run setup.bat first." }

$action = New-ScheduledTaskAction -Execute $Pythonw -Argument "-m tracker.collect" -WorkingDirectory $Root

$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(7) `
    -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Days 3650)
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$logon.Delay = "PT3M"  # give Wi-Fi a moment after logon

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($hourly, $logon) `
        -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "Task '$TaskName' registered: every 15 min + 3 min after logon." -ForegroundColor Green
} catch {
    Write-Host "Logon trigger not allowed without admin rights, registering the 15-minute trigger only." -ForegroundColor Yellow
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $hourly `
        -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "Task '$TaskName' registered: every 15 min (runs missed runs as soon as the PC is on)." -ForegroundColor Green
}

Write-Host "Running the collector once now..."
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 40
Get-ScheduledTaskInfo -TaskName $TaskName | Select-Object LastRunTime, LastTaskResult, NextRunTime | Format-List
Write-Host "Log: $Root\data\collect.log"
