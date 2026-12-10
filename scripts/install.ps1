$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $projectRoot
try {
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 or newer is required.' }
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    & .\.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements.txt -r requirements-build.txt
    if ($LASTEXITCODE -ne 0) { throw 'Locked dependency installation failed.' }
    & .\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation .
    if ($LASTEXITCODE -ne 0) { throw 'Local package installation failed.' }
    Write-Output 'Installed the security fork. Text sending requires local configuration and approval for each message. No client configuration was changed.'
}
finally {
    Pop-Location
}
