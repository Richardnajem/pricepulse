@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title UAE Grocery Price Scanner - Live

:: ============================================================
::  UAE Grocery Price Scanner - Live Launcher
::  Usage:
::    live.bat                  -> Launch web app in the browser (default, no prompt)
::    live.bat menu             -> Show the interactive menu
::    live.bat web              -> Launch web app (browser opens once the app is ready)
::    live.bat cli              -> Launch interactive CLI
::    live.bat search milk rice -> Search items via CLI
::    live.bat setup            -> Install dependencies only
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

:: ---------- Create virtual environment ----------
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

:: ---------- Install requirements (once; live.bat setup forces a reinstall) ----------
if /i "%~1"=="setup" if exist "venv\.deps_ok" del "venv\.deps_ok"
if not exist "venv\.deps_ok" (
    echo  [SETUP] Installing dependencies - first run only...
    "%VPY%" -m pip install -r requirements.txt --quiet
    if errorlevel 1 (
        echo  [ERROR] Failed to install dependencies. Run: live.bat setup
        pause
        exit /b 1
    )
    echo ok > "venv\.deps_ok"
)

:: ---------- Ensure Playwright Chromium ----------
:: (Idempotent: skips download if the matching browser is already installed)
echo  [SETUP] Checking Playwright Chromium browser...
"%VPY%" -m playwright install chromium
if errorlevel 1 (
    echo  [ERROR] Failed to install Playwright Chromium.
    pause
    exit /b 1
)

:: ---------- Handle command-line arguments ----------
:: Default (no arguments) launches straight into the browser session - no prompt.
if /i "%~1"=="web"    goto web
if /i "%~1"=="cli"    goto cli_interactive
if /i "%~1"=="setup"  goto done
if /i "%~1"=="search" goto do_search
if /i "%~1"=="menu"   goto menu
if /i "%~1"==""       goto web

:: ---------- Menu (live.bat menu) ----------
:menu
cls
echo.
echo   ==================================================
echo    UAE Grocery Price Scanner - Live Launcher
echo   ==================================================
echo.
echo    [1] Launch Web App      (opens browser once ready)
echo    [2] CLI - Interactive search
echo    [3] CLI - Search for specific item(s)
echo    [4] Reinstall Playwright Chromium
echo    [5] Exit
echo.
set /p choice="   Choose [1-5]: "

if "%choice%"=="1" goto web
if "%choice%"=="2" goto cli_interactive
if "%choice%"=="3" goto menu_items
if "%choice%"=="4" goto reinstall_playwright
if "%choice%"=="5" exit /b 0
goto menu

:: ---------- Menu: ask for items ----------
:menu_items
set /p items="   Item(s) to search (space-separated): "
if not defined items goto menu
goto cli_items_from_var

:: ---------- Arg mode: shift past "search" ----------
:do_search
shift
goto cli_items

:: ---------- Web App (app first - browser opens only when the app is ready) ----------
:web
echo.
:: If the app is already running on port 8000, reuse it (no duplicate server)
:: (:8000[^0-9] avoids false matches on ports like :80000 or :18000)
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto web_browser

echo  [LIVE] Starting the app at http://localhost:8000 ...
echo  [LIVE] The browser will open automatically once the app is ready.
echo  [LIVE] Press Ctrl+C in the server window to stop it.
echo.
start "UAE Grocery Scanner Server" cmd /k ""%VPY%" app.py"

:: Poll up to ~45 seconds for the app before opening the browser
set "tries=0"
:web_wait
set /a tries+=1
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto web_browser
if !tries! geq 45 goto web_failed
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
goto web_wait

:web_browser
echo.
:: Final gate: verify the app actually responds (not just a socket listening)
:: - 200 means ready -> open the browser
:: - anything else -> wait a moment and poll again (never open a dead tab)
set "app_code="
for /f %%C in ('curl -s -o nul -w "%%{http_code}" --noproxy "*" --max-time 5 http://localhost:8000') do set "app_code=%%C"
if "!app_code!"=="200" goto web_open
if !tries! geq 45 goto web_failed
echo  [LIVE] App is starting up - waiting...
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
goto web_wait

:web_open
echo  [LIVE] App is running - opening http://localhost:8000 ...
start "" "http://localhost:8000"
goto done

:web_failed
echo.
echo  [ERROR] The app did not start within 45 seconds.
echo  The browser was NOT opened - check the server window for errors.
echo.
%SystemRoot%\System32\timeout.exe /t 3 /nobreak >nul
goto done

:: ---------- Interactive CLI ----------
:cli_interactive
echo.
echo  [LIVE] Interactive CLI (type 'quit' to exit)...
echo.
"%VPY%" cli.py
goto done

:: ---------- CLI with items (from args) ----------
:cli_items
set "ARGS="
:cli_args_loop
if "%~1"=="" goto cli_run
set "ARGS=!ARGS! "%~1""
shift
goto cli_args_loop

:cli_run
echo.
echo  [LIVE] Searching for: !ARGS!
echo.
"%VPY%" cli.py !ARGS!
goto done

:: ---------- CLI with items (from menu prompt) ----------
:cli_items_from_var
echo.
echo  [LIVE] Searching for: %items%
echo.
"%VPY%" cli.py %items%
goto done

:: ---------- Reinstall Playwright ----------
:reinstall_playwright
echo.
echo  [SETUP] Reinstalling Playwright Chromium...
"%VPY%" -m playwright install chromium
if errorlevel 1 (
    echo  [ERROR] Failed to install Playwright Chromium.
    pause
    exit /b 1
)
echo  [SETUP] Done.
%SystemRoot%\System32\timeout.exe /t 2 /nobreak >nul
goto menu

:done
echo.
echo  [LIVE] All set. Enjoy comparing grocery prices!
echo.
%SystemRoot%\System32\timeout.exe /t 2 /nobreak >nul
exit /b 0
