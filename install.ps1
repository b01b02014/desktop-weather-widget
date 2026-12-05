# Desktop Weather Widget - one-step installer for Windows
#
# Run from the project folder in PowerShell:
#     powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# What it does:
#   1. installs the Python packages from requirements.txt + PyInstaller
#   2. builds a single DesktopWeather.exe
#   3. copies it to %LOCALAPPDATA%\Programs\DesktopWeather\DesktopWeather.exe
#   4. creates Start Menu and Desktop shortcuts and starts the widget
#
# Options:
#   -NoDesktopShortcut   skip the Desktop shortcut
#   -NoLaunch            do not start the widget at the end

param(
    [switch]$NoDesktopShortcut,
    [switch]$NoLaunch
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$AppName    = "DesktopWeather"
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\$AppName"
$ExePath    = Join-Path $InstallDir "$AppName.exe"

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

# --- Python ---------------------------------------------------------------
Step "Checking Python"
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if (-not $python) {
    Write-Host "Python 3.8+ was not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this script again." -ForegroundColor Red
    exit 1
}
$py = $python.Source
& $py --version

# --- Dependencies ------------------------------------------------------------
Step "Installing packages (PyQt5, requests, holidays, pyinstaller)"
& $py -m pip install --upgrade --disable-pip-version-check -r requirements.txt pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# --- Build -----------------------------------------------------------------------
Step "Building $AppName.exe (this takes a minute)"
Get-Process -Name $AppName -ErrorAction SilentlyContinue | Stop-Process -Force
$iconArgs = @()
if (Test-Path "weather.ico") { $iconArgs = @("--icon", "weather.ico") }
& $py -m PyInstaller --noconfirm --clean --onefile --windowed --name $AppName @iconArgs `
    --collect-submodules holidays weather_widget_final.pyw
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

# --- Install -------------------------------------------------------------------
Step "Installing to $InstallDir"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item -Force (Join-Path "dist" "$AppName.exe") $ExePath

$shell = New-Object -ComObject WScript.Shell
function New-Shortcut($path) {
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $ExePath
    $lnk.WorkingDirectory = $InstallDir
    $lnk.IconLocation = "$ExePath,0"
    $lnk.Description = "Desktop Weather Widget"
    $lnk.Save()
}
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Desktop Weather.lnk"
New-Shortcut $startMenu
if (-not $NoDesktopShortcut) {
    New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Desktop Weather.lnk")
}

# If "start with Windows" was enabled by an older version, point it at the new exe
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
if (Get-ItemProperty -Path $runKey -Name "WeatherWidget" -ErrorAction SilentlyContinue) {
    Set-ItemProperty -Path $runKey -Name "WeatherWidget" -Value "`"$ExePath`""
}

Write-Host "`nInstalled: $ExePath" -ForegroundColor Green
Write-Host "Start Menu: Desktop Weather"
if (-not $NoLaunch) { Start-Process $ExePath }
