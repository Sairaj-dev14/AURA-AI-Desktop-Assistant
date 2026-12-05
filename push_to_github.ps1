# Push this folder to GitHub, REPLACING the old code, but keep the old version safe on a backup branch first.
# Run from the AURA-AI folder:   powershell -ExecutionPolicy Bypass -File .\push_to_github.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host "Install Git first: https://git-scm.com/download/win" -ForegroundColor Red; exit 1 }
if (-not (Test-Path ".git")) { git init | Out-Null }

$remote = ""
try { $remote = (git remote get-url origin 2>$null) } catch {}
if (-not $remote) {
    $remote = Read-Host "Paste your GitHub repo URL (e.g. https://github.com/yourname/AURA.git)"
    git remote add origin $remote
}
Write-Host "Repo: $remote"

# never publish secrets
git rm -r --cached .env aura_data models 2>$null | Out-Null
git add -A
$bad = git diff --cached --name-only | Select-String -Pattern "(^|/)\.env$|aura_data/|^models/|\.log$"
$leak = git grep --cached -n -I -E "gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}" 2>$null
if ($bad -or $leak) { Write-Host "STOP: secrets or personal data are staged:" -ForegroundColor Red; $bad; $leak; exit 1 }

git commit -m "AURA v4: instant router, cloud+local brain, auto listening, neural emotional voice, plugins" | Out-Null
git branch -M main

git fetch origin 2>$null
$hasOld = git ls-remote --heads origin main
if ($hasOld) {
    Write-Host "Saving the OLD version to branch 'backup-before-v4' on GitHub..."
    git push origin "refs/remotes/origin/main:refs/heads/backup-before-v4"
}
$ok = Read-Host "Replace GitHub 'main' with this version now? (y/n)"
if ($ok -ne "y") { Write-Host "Cancelled. Nothing was replaced."; exit 0 }
git push -u origin main --force
Write-Host "Done. Old code is still on branch backup-before-v4." -ForegroundColor Green
