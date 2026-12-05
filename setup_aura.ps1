# One-click setup. Run from the AURA-AI folder:  powershell -ExecutionPolicy Bypass -File aura_v4\setup_aura.ps1
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$v4 = Join-Path $root "aura_v4"
foreach ($f in "aura_writer.py","aura_screen.py","aura_gestures.py") {
    if (Test-Path (Join-Path $root $f)) { Copy-Item (Join-Path $root $f) $v4 -Force; Write-Host "copied $f" }
    else { Write-Host "missing $f (needed in $root)" -ForegroundColor Yellow }
}
$py = Join-Path $root ".venv312\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host ".venv312 not found, creating with py -3.12" ; py -3.12 -m venv (Join-Path $root ".venv312") }
Set-Location $v4
& $py --version
& $py -m pip install -r requirements.txt
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    ollama pull qwen2.5:7b
    ollama pull qwen2.5vl:3b
} else { Write-Host "Ollama not found - install from ollama.com" -ForegroundColor Yellow }
& $py doctor.py
Write-Host "`nDone. Start AURA with:  $py main.py"
