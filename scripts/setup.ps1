# 一次性环境准备：创建虚拟环境并安装后端依赖
param(
    [switch]$Vision
)
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
# 优先使用 VENV_DIR；兼容旧的 D 盘路径；默认放在项目下 .venv
$Venv = if ($env:VENV_DIR) {
    $env:VENV_DIR
} elseif (Test-Path "D:\venvs\EmptySeatNavigation") {
    "D:\venvs\EmptySeatNavigation"
} else {
    Join-Path $Root ".venv"
}

if (-not (Test-Path $Venv)) {
    Write-Host "creating venv at $Venv ..."
    python -m venv $Venv
}

$Py = Join-Path $Venv "Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r (Join-Path $Root "backend\requirements.txt")

if ($Vision) {
    Write-Host "installing vision dependencies ..."
    & $Py -m pip install -r (Join-Path $Root "vision\requirements-vision.txt")
}

Write-Host ""
Write-Host "done. next: powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1" -ForegroundColor Cyan
