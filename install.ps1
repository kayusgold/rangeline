$ErrorActionPreference = "Stop"

$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinDir = Join-Path $env:USERPROFILE ".local\bin"
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null

$CmdShim = Join-Path $BinDir "dl.cmd"
"@echo off`r`npython `"$RepoDir\cli\dl`" %*`r`n" | Set-Content -Path $CmdShim -Encoding ASCII

python "$RepoDir\host\install_host.py"

Write-Host ""
Write-Host "Done! Add $BinDir to your user PATH to use 'dl' from any terminal."
Write-Host "  - Chrome / Edge / Brave: Load unpacked -> $RepoDir\extension"
Write-Host "  - Firefox: Load Temporary Add-on -> $RepoDir\extension-firefox\manifest.json"
