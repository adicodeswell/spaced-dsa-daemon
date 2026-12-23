param([string]$Message = "Update SpacedDSA daemon")
$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoDir

Write-Host "==> Running unit tests..."
py -3 -m unittest discover -s tests -v

Write-Host "==> Staging and committing changes..."
git add -A
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) {
    git commit -m $Message
} else {
    Write-Host "No new changes to commit."
}

Write-Host "==> Pushing to GitHub..."
git push origin master
Write-Host "==> Update complete!"
