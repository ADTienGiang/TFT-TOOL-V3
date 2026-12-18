# Build standalone TFT-Tool-V3.exe using PyInstaller inside .venv
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    throw "Khong tim thay .venv. Hay tao venv va cai requirements.txt truoc."
}

& $py -m pip show pyinstaller | Out-Null
if ($LASTEXITCODE -ne 0) {
    uv pip install --python $py pyinstaller
}

& $py -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "TFT-Tool-V3" `
    --add-data "tft_v3\ui\web;tft_v3\ui\web" `
    --add-data "config.default.yaml;." `
    run.py

if ($LASTEXITCODE -eq 0) {
    Write-Output "Build xong: $root\dist\TFT-Tool-V3.exe"
    Write-Output "Dat TFT-Tool-V3.exe cung thu muc voi config.yaml, tesseract\ va cache\ de chay doc lap."
}
