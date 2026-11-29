# 启动开发服务器（默认模拟数据，打开 http://127.0.0.1:8000）
param(
    [string]$Source = "mock",
    [int]$Port = 8000,
    [switch]$Reload
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Venv = "D:\venvs\EmptySeatNavigation"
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
