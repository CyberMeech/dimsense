# Builds the Linux x86_64 desktop packages (.deb, .rpm, .AppImage) using
# Docker, since PyInstaller and Tauri cannot cross-compile from Windows.
#
# Requires Docker Desktop running. Output lands in .\dist-linux\ along with
# the bare Linux sidecar binary and a SHA256SUMS.txt.
#
# First run takes 10-20 minutes (toolchain download + Rust compile); later
# runs reuse cached layers and are much faster.
$ErrorActionPreference = "Stop"

$root = $PSScriptRoot
$out = Join-Path $root "dist-linux"

docker info 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker engine is not reachable. Start Docker Desktop and retry."
    exit 1
}

if (Test-Path $out) { Remove-Item $out -Recurse -Force }

# Absolute, forward-slash paths: Docker's BuildKit resolves -f and the
# context itself and is picky about relative paths on Windows.
$dockerfile = (Join-Path $root "linux\Dockerfile") -replace '\\', '/'
$context = $root -replace '\\', '/'
$dest = $out -replace '\\', '/'

docker build `
    -f $dockerfile `
    --target export `
    --output "type=local,dest=$dest" `
    $context
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "Linux packages written to $out" -ForegroundColor Green
Get-ChildItem $out | Format-Table Name, Length, LastWriteTime -AutoSize
