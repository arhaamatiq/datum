<#
.SYNOPSIS
    Launches DatumSolidWorksWorker inside the logged-in interactive Windows desktop session (Session 1).
    Can be triggered over SSH via `schtasks /Run /TN DatumSolidWorksWorker` so COM automation
    never executes in Session 0.
#>
param(
    [string]$ProjectDir = "C:\datum\repo\native\SolidWorksWorker",
    [string]$WorkRoot = "C:\datum"
)

$ErrorActionPreference = "Stop"
$OutDir = Join-Path $WorkRoot "worker-bin"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Write-Host "Building DatumSolidWorksWorker..."
& dotnet publish $ProjectDir -c Release -o $OutDir --nologo

$ExePath = Join-Path $OutDir "DatumSolidWorksWorker.exe"
$TaskName = "DatumSolidWorksWorker"

# Register interactive-only scheduled task (/IT) for current logged-in user so SSH can start/restart it in Session 1
$action = New-ScheduledTaskAction -Execute $ExePath -WorkingDirectory $WorkRoot
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName $TaskName -Action $action -Settings $settings -Principal $principal -Force | Out-Null

# Stop any prior instance and launch fresh in interactive session
Get-Process -Name "DatumSolidWorksWorker" -ErrorAction SilentlyContinue | Stop-Process -Force
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 3

$health = Invoke-RestMethod -Uri "http://127.0.0.1:7700/health" -TimeoutSec 10
Write-Host "Worker healthy: $($health | ConvertTo-Json -Compress)"
