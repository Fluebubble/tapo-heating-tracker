# Bootstrap for a fresh Windows PC: installs Git if missing, clones the
# repository next to this script and runs setup.bat.

$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Repo = Join-Path $Here "tapo-heating-tracker"

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "Git not found -> installing via winget..." -ForegroundColor Yellow
    winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

if (-not (Test-Path (Join-Path $Repo ".git"))) {
    git clone https://github.com/Fluebubble/tapo-heating-tracker.git $Repo
} else {
    git -C $Repo pull
}

& (Join-Path $Repo "windows\setup.ps1")
