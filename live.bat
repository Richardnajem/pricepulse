@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title UAE Grocery Price Scanner - Live

:: ============================================================
::  UAE Grocery Price Scanner - Live Launcher
::  Usage:
::    live.bat                  -> Launch web app in the browser (default, no prompt)
::    live.bat menu             -> Show the interactive menu (includes dev mode)
::    live.bat web              -> Launch web app (browser opens once the app is ready)
::    live.bat cli              -> Launch interactive CLI
::    live.bat search milk rice -> Search items via CLI
::    live.bat setup            -> Install dependencies only
::    dev.bat                   -> Launch in developer mode (?dev=true)
::    dev.bat no-browser        -> Start server only, no browser
:: ============================================================

:: ---------- Find Python ----------
:: The venv carries its own interpreter, so a system Python is only needed to
:: CREATE it. Checking the venv first means the launcher still works on a machine
:: where python is not on PATH - otherwise this exited before anything opened.
set "VPY=venv\Scripts\python.exe"
if exist "%VPY%" goto have_python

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

:have_python
set "VPY=venv\Scripts\python.exe"
if not exist "%VPY%" (
    echo  [ERROR] The virtual environment is missing "%VPY%".
    echo  Delete the "venv" folder and run live.bat setup again.
    pause
    exit /b 1
)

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
    echo  [WARNING] Playwright Chromium could not be installed.
    echo            The website will still open; searches need it, so retry with:
    echo              live.bat setup
    echo.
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
echo    [2] Launch Dev Mode      (?dev=true — debug panel, feedback)
echo    [3] CLI - Interactive search
echo    [4] CLI - Search for specific item(s)
echo    [5] Reinstall Playwright Chromium
echo    [6] Exit
echo.
set /p choice="   Choose [1-6]: "

if "%choice%"=="1" goto web
if "%choice%"=="2" goto dev_mode
if "%choice%"=="3" goto cli_interactive
if "%choice%"=="4" goto menu_items
if "%choice%"=="5" goto reinstall_playwright
if "%choice%"=="6" exit /b 0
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

:: ---------- Dev Mode (launches with ?dev=true) ----------
:dev_mode
echo.
:: Check if already running
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto dev_show_url

echo  [DEV] Starting server in dev mode...
start "PricePulse DEV" cmd /k "set PRICEPULSE_NO_BROWSER=1&& %VPY% backend\app.py"

set "tries=0"
:dev_wait
set /a tries+=1
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto dev_show_url
if !tries! geq 45 goto web_failed
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
goto dev_wait

:dev_show_url
echo.
echo  ============================================
echo   DEVELOPER MODE is RUNNING
echo   URL: http://localhost:8000?dev=true
echo   Dev panel: bottom-right 🛠 button
echo  ============================================
echo.
call :open_browser "http://localhost:8000?dev=true"
goto menu

:: ---------- Web App (app first - browser opens only when the app is ready) ----------
:web
echo.
:: If the app is already running on port 8000, reuse it (no duplicate server)
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto web_show_ip

:: Open Windows Firewall so phones/tablets on LAN can reach port 8000
:: This requires Administrator privileges. Check first and warn if not elevated.
echo  [LIVE] Opening firewall for port 8000 (allows LAN access)...
net session >nul 2>nul
if %errorlevel% equ 0 (
    :: Running as Administrator - add firewall rule
    netsh advfirewall firewall delete rule name="PricePulse-8000" >nul 2>nul
    netsh advfirewall firewall add rule name="PricePulse-8000" dir=in action=allow protocol=TCP localport=8000 >nul 2>nul
    echo  [LIVE] Firewall rule added for port 8000.
) else (
    echo  [WARNING] Not running as Administrator - cannot add firewall rule.
    echo  Your phone may not be able to connect unless you:
    echo    1. Re-run this script as Administrator ^(right-click ^> Run as admin^)
    echo    2. OR disable Windows Firewall temporarily
    echo    3. OR run this command in an elevated Command Prompt:
    echo       netsh advfirewall firewall add rule name="PricePulse-8000" dir=in action=allow protocol=TCP localport=8000
    echo.
)

echo  [LIVE] Starting server - all network interfaces (0.0.0.0:8000) ...
echo  [LIVE] Press Ctrl+C in the server window to stop it.
echo.
start "UAE Grocery Scanner Server" cmd /k "set PRICEPULSE_NO_BROWSER=1&& %VPY% backend\app.py"

:: Poll up to ~45 seconds for the app before opening the browser
set "tries=0"
:web_wait
set /a tries+=1
netstat -ano | findstr /r ":8000[^0-9]" | findstr /i "LISTENING" >nul 2>nul
if not errorlevel 1 goto web_check_http
if !tries! geq 45 goto web_failed
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
goto web_wait

:web_check_http
set "app_code="
for /f %%C in ('curl -s -o nul -w "%%{http_code}" --noproxy "*" --max-time 5 http://localhost:8000') do set "app_code=%%C"
if "!app_code!"=="200" goto web_show_ip
if !tries! geq 45 goto web_failed
echo  [LIVE] App is starting up - waiting...
%SystemRoot%\System32\timeout.exe /t 1 /nobreak >nul
goto web_wait

:web_show_ip
echo.
echo  ============================================================
echo   PricePulse is RUNNING
echo   Local:     http://localhost:8000
echo.
:: Detect the real LAN IPv4 using a temp file to avoid goto-inside-for-loop issues
set "LAN_IP="
set "LAN_TEMP=%TEMP%\pp_lan_ip.txt"
ipconfig | findstr /R "IPv4" > "%LAN_TEMP%" 2>nul
for /f "tokens=2 delims=:" %%A in ('type "%LAN_TEMP%"') do (
    for /f "tokens=1" %%B in ("%%A") do (
        echo %%B | findstr /r "^127\." >nul 2>nul
        if errorlevel 1 (
            echo %%B | findstr /r "^169\.254\." >nul 2>nul
            if errorlevel 1 (
                if not defined LAN_IP (
                    set "LAN_IP=%%B"
                )
            )
        )
    )
)
del "%LAN_TEMP%" >nul 2>nul

if defined LAN_IP (
    echo   Phone:     http://!LAN_IP!:8000
    echo.
    echo   To open on your phone:
    echo     1. Make sure your phone is on the same WiFi network
    echo     2. Open a browser on your phone and go to:
    echo        http://!LAN_IP!:8000
) else (
    echo   Phone:     Run 'ipconfig' and use your IPv4 address with :8000
    echo.
    echo   To find your IP: Open Command Prompt and type 'ipconfig'
    echo   Look for "IPv4 Address" under your WiFi/Ethernet adapter
)
echo  ============================================================
echo.
call :open_browser "http://localhost:8000"
goto done

:: ---------- Open the site in the default browser ----------
:open_browser
set "OPEN_URL=%~1"
echo  [LIVE] Opening !OPEN_URL! ...
:: Use Python's webbrowser: it goes through the registered default browser
:: (Opera GX, Chrome, Edge, ...) and gives a real exit code. `start "" <url>`
:: can silently do nothing when the shell association differs from the user's
:: browser, which left the page never opening.
"!VPY!" -c "import sys,webbrowser; sys.exit(0 if webbrowser.open(r'!OPEN_URL!') else 1)" >nul 2>nul
if not errorlevel 1 goto open_browser_done
start "" "!OPEN_URL!"
:open_browser_done
echo  [LIVE] Address: !OPEN_URL!
echo  [LIVE] If no browser window appeared, copy that address into your browser.
echo.
exit /b 0

:web_failed
echo.
echo  [ERROR] The app did not start within 45 seconds.
echo  The browser was NOT opened - check the server window for errors.
echo.
echo  The website address is: http://localhost:8000
echo.
echo  Common fixes:
echo    1. Check the server window for Python import errors
echo    2. Run: live.bat setup
echo    3. Make sure port 8000 is not in use by another app
echo.
%SystemRoot%\System32\timeout.exe /t 5 /nobreak >nul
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
