# 一次性环境准备：在 D 盘创建虚拟环境并安装后端依赖
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Venv = "D:\venvs\EmptySeatNavigation"

if (-not (Test-Path $Venv)) {
    Write-Host "creating venv at $Venv ..."
    python -m venv $Venv
}

$Py = Join-Path $Venv "Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r (Join-Path $Root "backend\requirements.txt")

Write-Host ""
Write-Host "done. next: powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1" -ForegroundColor Cyan
