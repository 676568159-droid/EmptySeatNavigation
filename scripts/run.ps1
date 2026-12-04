# 启动开发服务器（默认模拟数据，打开 http://127.0.0.1:8000）
param(
    [ValidateSet("mock", "file", "vision")]
    [string]$Source = "mock",
    [int]$Port = 8000,
    [switch]$Reload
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
$Py = Join-Path $Venv "Scripts\python.exe"

if (-not (Test-Path $Py)) {
    Write-Host "venv not found, run .\scripts\setup.ps1 first" -ForegroundColor Red
    exit 1
}

$env:PYTHONPATH = $Root
$env:SEAT_SOURCE = $Source

Set-Location $Root
$args = @("-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$Port")
if ($Reload) { $args += "--reload" }

Write-Host "EmptySeatNavigation -> http://127.0.0.1:$Port  (source=$Source)" -ForegroundColor Cyan
& $Py @args
