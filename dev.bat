@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title PricePulse - Developer Mode

:: ============================================================
::  PricePulse Developer Launcher
::  Starts the backend and opens http://localhost:8000?dev=true
::  Gives access to the dev panel (🛠 button) with:
::    - Environment info
::    - Feedback submission
::    - Quick links to /docs, /api/platforms, health check
::  Usage:
::    dev.bat               -> Start server + open browser in dev mode
::    dev.bat no-browser    -> Start server only (no browser launch)
:: ============================================================

:: ---------- Find Python ----------
set "PY="
where python >nul 2>nul
if not errorlevel 1 (set "PY=python") else (
    where py >nul 2>nul
    if not errorlevel 1 (set "PY=py -3")
)
if not defined PY (
    echo.
    echo  [ERROR] Python was not found on this system.
    echo  Install Python 3.9+ from https://www.python.org/downloads/
    echo  Make sure to tick "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

:: Verify Python actually runs and is version 3.9+
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 (
    echo.
    echo  [ERROR] Python 3.9+ is required but could not be verified.
    echo  Install Python from https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

:: ---------- Create virtual environment if missing ----------
if not exist "venv\Scripts\python.exe" (
    echo  [SETUP] Creating virtual environment...
    %PY% -m venv venv
    if errorlevel 1 (
        echo  [ERROR] Failed to create the virtual environment.
        pause
        exit /b 1
    )
)
set "VPY=venv\Scripts\python.exe"

:: ---------- Install requirements if needed ----------
if not exist "venv\.deps_ok" (
    echo  [SETUP] Installing dependencies...
    "%VPY%" -m pip install -r requirements.txt --quiet
    if errorlevel 1 (
        echo  [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
    echo ok > "venv\.deps_ok"
)

:: ---------- Ensure Playwright Chromium is installed ----------
echo  [SETUP] Checking Playwright Chromium browser...
"%VPY%" -m playwright install chromium
if errorlevel 1 (
    echo  [ERROR] Failed to install Playwright Chromium.
    pause
    exit /b 1
)

echo.
echo  ======================================================
echo   PricePulse DEV MODE Launcher
echo   Python: %VPY%
echo  ======================================================
echo.

:: ---------- Check if already running ----------
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 (
    echo  [DEV] Server already running on port 8000.
    goto show_urls
)

:: ---------- Open firewall (admin check) ----------
net session >nul 2>nul
if %errorlevel% equ 0 (
    echo  [DEV] Adding firewall rule for port 8000...
    netsh advfirewall firewall delete rule name="PricePulse-8000" >nul 2>nul
    netsh advfirewall firewall add rule name="PricePulse-8000" dir=in action=allow protocol=TCP localport=8000 >nul 2>nul
    echo  [DEV] Firewall OK.
) else (
    echo  [WARNING] Not Administrator - firewall rule skipped.
    echo  Right-click dev.bat and choose "Run as administrator" for LAN access.
    echo.
)

:: ---------- Start server ----------
echo  [DEV] Starting PricePulse backend...
start "PricePulse SERVER" cmd /k "set PRICEPULSE_NO_BROWSER=1&& %VPY% backend\app.py"

:: ---------- Wait for server to be ready ----------
set "tries=0"
:wait_loop
set /a tries+=1
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto check_http
if !tries! geq 45 (
    echo.
    echo  [ERROR] Server did not start within 45 seconds. Check the server window.
    pause
    exit /b 1
)
if !tries! == 1 echo  [DEV] Waiting for server to be ready...
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
goto wait_loop

:check_http
set "app_code="
for /f %%C in ('curl -s -o nul -w "%%{http_code}" --noproxy "*" --max-time 5 http://localhost:8000') do set "app_code=%%C"
if "!app_code!"=="200" goto show_urls
if !tries! geq 45 goto show_urls
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
set /a tries+=1
goto check_http

:show_urls
echo.

:: ---------- Detect LAN IP via temp file (avoids goto-in-loop issues) ----------
set "LAN_IP="
set "LAN_TEMP=%TEMP%\pp_dev_ip.txt"
ipconfig | findstr /R "IPv4" > "%LAN_TEMP%" 2>nul
for /f "tokens=2 delims=:" %%A in ('type "%LAN_TEMP%"') do (
    for /f "tokens=1" %%B in ("%%A") do (
        echo %%B | findstr /r "^127\." >nul 2>nul
        if errorlevel 1 (
            echo %%B | findstr /r "^169\.254\." >nul 2>nul
            if errorlevel 1 (
                if not defined LAN_IP set "LAN_IP=%%B"
            )
        )
    )
)
del "%LAN_TEMP%" >nul 2>nul

echo  ============================================================
echo   PricePulse DEV MODE is RUNNING
echo.
echo   Local:      http://localhost:8000?dev=true
if defined LAN_IP (
    echo   Network:    http://!LAN_IP!:8000?dev=true
)
echo.
echo   Swagger UI: http://localhost:8000/docs
echo   Health:     http://localhost:8000/health
echo.
echo   Dev panel:  Click the orange 🛠 button (bottom-right)
echo  ============================================================
echo.

if /i "%~1"=="no-browser" (
    echo  [DEV] Skipping browser launch ^(no-browser flag set^).
    goto done
)

"%VPY%" -c "import sys,webbrowser; sys.exit(0 if webbrowser.open(r'http://localhost:8000?dev=true') else 1)" >nul 2>nul
if errorlevel 1 start "" "http://localhost:8000?dev=true"

:done
echo.
pause
