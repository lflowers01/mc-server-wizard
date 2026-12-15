param (
    [switch]$test,
    [switch]$clean
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ($clean) {
    if (Test-Path dist) {
        Remove-Item -Recurse -Force dist
    }
    if (Test-Path build) {
        Remove-Item -Recurse -Force build
    }
}

pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

if (Test-Path dist) {
    Get-ChildItem -Path dist -Filter "*.exe" | Remove-Item -Force
}

pyinstaller mc-utils.spec
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

if ($test) {
    .\dist\mc-utils.exe
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
