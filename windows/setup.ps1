# One-time setup on Windows: installs Python/Git if missing, creates the
# virtual environment, installs dependencies and creates .env from the template.
# Run via setup.bat (double-click) from the repository root.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

function Find-Python {
    foreach ($cmd in @("py", "python")) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($c -and $c.Source -notlike "*WindowsApps*") {
            try {
                $v = & $cmd -c "import sys; print(sys.version_info >= (3, 10))" 2>$null
                if ($v -eq "True") { return $cmd }
            } catch {}
        }
    }
    return $null
}

Write-Host "== Tapo Heating Tracker setup ==" -ForegroundColor Cyan

$py = Find-Python
if (-not $py) {
    Write-Host "Python not found -> installing Python 3.12 via winget..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    Refresh-Path
    $py = Find-Python
    if (-not $py) {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
        if (Test-Path $candidate) { $py = $candidate }
    }
    if (-not $py) { throw "Python installation failed. Install Python 3.12 manually from python.org and run setup.bat again." }
}
Write-Host "Python: $py" -ForegroundColor Green

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment .venv ..."
    if ($py -eq "py") { & py -3 -m venv .venv } else { & $py -m venv .venv }
}

Write-Host "Installing dependencies ..."
& .venv\Scripts\python.exe -m pip install --upgrade pip --quiet
& .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet
Write-Host "Dependencies installed." -ForegroundColor Green

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host ""
    Write-Host "Created .env - Notepad will open now." -ForegroundColor Yellow
    Write-Host "Fill in TAPO_USERNAME and TAPO_PASSWORD, save (Ctrl+S) and close Notepad." -ForegroundColor Yellow
    Start-Process notepad.exe -ArgumentList (Resolve-Path ".env") -Wait
} else {
    Write-Host ".env already exists - not touched."
}

Write-Host ""
Write-Host "Setup finished. Next: double-click check.bat" -ForegroundColor Cyan
