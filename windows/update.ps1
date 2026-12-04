# Updates the code, dependencies and .env template keys, then (re)installs the scheduled task.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "== Updating tapo-heating-tracker ==" -ForegroundColor Cyan
git pull --ff-only
& .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet

# add keys that are new in .env.example to the existing .env
$envFile = Join-Path $Root ".env"
$existing = Get-Content $envFile -Encoding UTF8 | ForEach-Object { ($_ -split "=")[0].Trim() }
$missing = Get-Content ".env.example" -Encoding UTF8 | Where-Object { $_ -match "^[A-Z_]+=" } |
    Where-Object { $existing -notcontains (($_ -split "=")[0].Trim()) }
if ($missing) {
    Add-Content $envFile -Encoding UTF8 -Value ""
    Add-Content $envFile -Encoding UTF8 -Value $missing
    Write-Host "Added to .env: $((($missing | ForEach-Object { ($_ -split '=')[0] }) -join ', '))" -ForegroundColor Yellow
}

$token = (Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -match "^NOTION_TOKEN=" }) -replace "^NOTION_TOKEN=", ""
if (-not $token.Trim()) {
    Write-Host "NOTION_TOKEN is empty - Notepad opens now. Paste the Notion token after NOTION_TOKEN=, save and close." -ForegroundColor Yellow
    Start-Process notepad.exe -ArgumentList $envFile -Wait
}

& (Join-Path $PSScriptRoot "install_task.ps1")
