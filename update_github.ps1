# Push your latest AURA changes to GitHub as a NORMAL commit (no force, history kept).
# Use this for every update after the first push. Run from the AURA-AI folder:
#   powershell -ExecutionPolicy Bypass -File .\update_github.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host "Install Git first: https://git-scm.com/download/win" -ForegroundColor Red; exit 1 }
if (-not (Test-Path ".git")) { Write-Host "No git repo here yet. Run push_to_github.ps1 once first." -ForegroundColor Red; exit 1 }

# never publish secrets or personal data
git rm -r --cached --ignore-unmatch .env aura_data models 2>$null | Out-Null
git add -A
$bad  = git diff --cached --name-only | Select-String -Pattern "(^|/)\.env$|aura_data/|^models/|\.log$|\.venv"
$leak = git grep --cached -n -I -E "gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|sk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}" 2>$null
if ($bad -or $leak) { Write-Host "STOP: secrets or personal data are staged:" -ForegroundColor Red; $bad; $leak; git reset | Out-Null; exit 1 }

$changes = git diff --cached --name-only
if (-not $changes) { Write-Host "Nothing new to push." -ForegroundColor Yellow; exit 0 }
Write-Host "Files in this update:"; $changes | Select-Object -First 40

$msg = Read-Host "Commit message (Enter = 'AURA update')"
if (-not $msg) { $msg = "AURA update" }
git commit -m $msg | Out-Null
git branch -M main

git fetch origin 2>$null
$behind = git rev-list --count "HEAD..origin/main" 2>$null
if ($behind -and [int]$behind -gt 0) {
    Write-Host "GitHub has $behind newer commit(s); merging them first..."
    git pull --rebase origin main
}
git push -u origin main
Write-Host "Done. Your update is on GitHub (nothing was overwritten)." -ForegroundColor Green
