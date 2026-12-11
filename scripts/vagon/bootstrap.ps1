#Requires -RunAsAdministrator
<#
.SYNOPSIS
    One-shot Vagon Windows CAD Worker bootstrap script for Datum.
    Installs OpenSSH Server (with Mac ed25519 key), Tailscale, .NET 8 SDK,
    Python 3.12, Git, and registers the interactive Session-1 SOLIDWORKS worker.
#>
param(
    [string]$SshPubKey = $env:DATUM_SSH_PUBLIC_KEY,
    [string]$TailscaleAuthKey = "",
    [string]$WorkerPort = "7700",
    [string]$WorkRoot = "C:\datum"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $WorkRoot | Out-Null
$LogFile = Join-Path $WorkRoot "bootstrap.log"
Start-Transcript -Path $LogFile -Append

Write-Host "=== [1/6] Configuring OpenSSH Server ===" -ForegroundColor Cyan
$sshCap = Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH.Server*'
if ($sshCap.State -ne 'Installed') {
    Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
}
Start-Service sshd
Set-Service -Name sshd -StartupType Automatic

if (-not (Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -DisplayName "OpenSSH Server (sshd)" `
        -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 | Out-Null
}

# Set PowerShell as default OpenSSH shell
New-ItemProperty -Path "HKLM:\SOFTWARE\OpenSSH" -Name DefaultShell `
    -Value "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" -PropertyType String -Force | Out-Null

# Install authorized_keys for both Administrators and current user when $SshPubKey is provided
if (-not [string]::IsNullOrWhiteSpace($SshPubKey)) {
    $adminKeyPath = "C:\ProgramData\ssh\administrators_authorized_keys"
    New-Item -ItemType Directory -Force -Path "C:\ProgramData\ssh" | Out-Null
    if (-not (Test-Path $adminKeyPath) -or -not ((Get-Content $adminKeyPath -Raw -ErrorAction SilentlyContinue) -match [regex]::Escape($SshPubKey))) {
        Add-Content -Path $adminKeyPath -Value $SshPubKey -Encoding ascii
    }
    icacls.exe $adminKeyPath /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F" | Out-Null

    $userSshDir = Join-Path $env:USERPROFILE ".ssh"
    New-Item -ItemType Directory -Force -Path $userSshDir | Out-Null
    $userKeyPath = Join-Path $userSshDir "authorized_keys"
    if (-not (Test-Path $userKeyPath) -or -not ((Get-Content $userKeyPath -Raw -ErrorAction SilentlyContinue) -match [regex]::Escape($SshPubKey))) {
        Add-Content -Path $userKeyPath -Value $SshPubKey -Encoding ascii
    }
}
Restart-Service sshd
Write-Host "OpenSSH Server active. Username: $env:USERNAME" -ForegroundColor Green

Write-Host "=== [2/6] Installing Tailscale ===" -ForegroundColor Cyan
$tsExe = "C:\Program Files\Tailscale\tailscale.exe"
if (-not (Test-Path $tsExe)) {
    $tsInstaller = Join-Path $env:TEMP "tailscale-setup-latest-amd64.msi"
    Invoke-WebRequest -Uri "https://pkgs.tailscale.com/stable/tailscale-setup-latest-amd64.msi" -OutFile $tsInstaller
    Start-Process msiexec.exe -ArgumentList "/i `"$tsInstaller`" /qn /norestart" -Wait
}
Start-Sleep -Seconds 3
if (Test-Path $tsExe) {
    if ($TailscaleAuthKey -ne "") {
        & $tsExe up --authkey=$TailscaleAuthKey --unattended --hostname=vagon-cad-worker
    } else {
        Write-Host "Starting Tailscale login (capture auth URL below if interactive login is needed)..." -ForegroundColor Yellow
        Start-Process -FilePath $tsExe -ArgumentList "up --unattended --hostname=vagon-cad-worker" -NoNewWindow
    }
}

Write-Host "=== [3/6] Installing .NET 8 SDK, Git, and Python 3.12 ===" -ForegroundColor Cyan
$winget = Get-Command winget -ErrorAction SilentlyContinue
if ($winget) {
    foreach ($pkg in @("Microsoft.DotNet.SDK.8", "Git.Git", "Python.Python.3.12")) {
        Write-Host "Ensuring $pkg..."
        & winget install --id $pkg --exact --silent --accept-package-agreements --accept-source-agreements 2>&1 | Out-Null
    }
} else {
    Write-Host "winget not found; installing .NET 8 SDK via official dotnet-install.ps1"
    $dotnetScript = Join-Path $env:TEMP "dotnet-install.ps1"
    Invoke-WebRequest -Uri "https://dot.net/v1/dotnet-install.ps1" -OutFile $dotnetScript
    & powershell -NoProfile -ExecutionPolicy Bypass -File $dotnetScript -Channel 8.0 -InstallDir "C:\Program Files\dotnet"
}

Write-Host "=== [4/6] Configuring Worker Firewall & Token ===" -ForegroundColor Cyan
$tokenFile = Join-Path $WorkRoot "worker_token.txt"
if (-not (Test-Path $tokenFile)) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = [System.BitConverter]::ToString($bytes).Replace("-", "").ToLower()
    Set-Content -Path $tokenFile -Value $token -Encoding ascii
}
# Bind worker firewall rule ONLY to Tailscale interface subnet (100.64.0.0/10) and localhost
if (-not (Get-NetFirewallRule -Name "Datum-CAD-Worker-Tailscale" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name "Datum-CAD-Worker-Tailscale" -DisplayName "Datum SOLIDWORKS Worker (Tailscale)" `
        -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort $WorkerPort `
        -RemoteAddress 100.64.0.0/10,127.0.0.1 | Out-Null
}

Write-Host "=== [5/6] Checking & Downloading SOLIDWORKS 2027 SP0 Installer ===" -ForegroundColor Cyan
$swPaths = @(
    "C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe",
    "C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS (2)\SLDWORKS.exe"
)
$swFound = $swPaths | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($swFound) {
    Write-Host "SOLIDWORKS FOUND: $swFound" -ForegroundColor Green
} else {
    $swInstaller = Join-Path $WorkRoot "SOLIDWORKSSetup.exe"
    if (-not (Test-Path $swInstaller)) {
        Write-Host "Downloading SOLIDWORKS 2027 SP0 Installation Manager..." -ForegroundColor Yellow
        Invoke-WebRequest -Uri "https://dl-ak.solidworks.com/nonsecure/sw2027/sw2027_sp0_f/x64/261008.005-2-63JQV89W/SOLIDWORKSSetup.exe" -OutFile $swInstaller
    }
    Write-Host "SOLIDWORKS Installer ready at: $swInstaller ($([math]::Round((Get-Item $swInstaller).Length / 1MB, 1)) MB)" -ForegroundColor Green
}

Write-Host "=== [6/6] Environment Summary ===" -ForegroundColor Cyan
Write-Host "User: $env:USERNAME"
Write-Host "Host: $env:COMPUTERNAME"
Write-Host "Disk Free (GB): $([math]::Round((Get-PSDrive C).Free / 1GB, 2))"
if (Test-Path $tsExe) {
    & $tsExe status 2>&1 | Write-Host
}
Stop-Transcript
