$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 "$ScriptDir\install.py"
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python "$ScriptDir\install.py"
} else {
    Write-Error "Python 3.10+ is required. Install it from https://www.python.org/downloads/ and re-run .\install.ps1"
    exit 1
}
