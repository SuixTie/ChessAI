<#
.SYNOPSIS
    Builds the standalone ChessAI executable with PyInstaller.

.DESCRIPTION
    Produces dist\ChessAI.exe (single file) by default, or dist\ChessAI\ChessAI.exe
    with -OneDir.  Stockfish is not bundled: the app locates an existing engine or
    downloads the official build on first use.

.PARAMETER OneDir
    Build a one-folder distribution instead of a single file (starts faster).

.PARAMETER RunTests
    Run the pytest suite (offscreen Qt) before building and abort on failure.

.EXAMPLE
    .\scripts\build_exe.ps1

.EXAMPLE
    .\scripts\build_exe.ps1 -RunTests -OneDir
#>
param(
    [switch]$OneDir,
    [switch]$RunTests
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if ($RunTests) {
    Write-Host "Running tests..." -ForegroundColor Cyan
    $previousPlatform = $env:QT_QPA_PLATFORM
    $env:QT_QPA_PLATFORM = "offscreen"
    try {
        python -m pytest tests -q
        if ($LASTEXITCODE -ne 0) { throw "Tests failed - build aborted." }
    }
    finally {
        if ($null -eq $previousPlatform) { Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue }
        else { $env:QT_QPA_PLATFORM = $previousPlatform }
    }
}

if ($OneDir) { $env:CHESSAI_ONEDIR = "1" }
else { Remove-Item Env:CHESSAI_ONEDIR -ErrorAction SilentlyContinue }

Write-Host "Building with PyInstaller ($(if ($OneDir) { 'one folder' } else { 'single file' }))..." -ForegroundColor Cyan
python -m PyInstaller ChessAI.spec --noconfirm --clean
$code = $LASTEXITCODE
Remove-Item Env:CHESSAI_ONEDIR -ErrorAction SilentlyContinue
if ($code -ne 0) { throw "PyInstaller build failed (exit code $code)." }

if ($OneDir) {
    $exe = Join-Path $root "dist\ChessAI\ChessAI.exe"
} else {
    $exe = Join-Path $root "dist\ChessAI.exe"
}
if (-not (Test-Path $exe)) { throw "Build finished but $exe was not found." }

$size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "Built $exe ($size MB)" -ForegroundColor Green
Write-Host "Verify it with:  `"$exe`" --self-test `"$env:TEMP\chessai_exe_report.json`"" -ForegroundColor DarkGray
