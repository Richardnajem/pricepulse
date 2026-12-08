@echo off
REM ===========================================================================
REM  PricePulse - release
REM  bump backend\__init__.py -> verify (platform list) -> commit + push
REM  Render deploys from the pushed branch (render.yaml); there is no installer.
REM
REM  Usage:  release.bat [--yes] [--build-only] [--check]
REM ===========================================================================
setlocal EnableExtensions
pushd "%~dp0" >nul
title PricePulse - release
set "NAME=PricePulse"
set "BRANCH=master"
set "PY=venv\Scripts\python.exe"
set "YES=0"
set "BUILDONLY=0"
set "CHECK=0"
if "%~1"=="" goto :args_done
:args
if /i "%~1"=="--yes"        set "YES=1"
if /i "%~1"=="-y"           set "YES=1"
if /i "%~1"=="--build-only" set "BUILDONLY=1"
if /i "%~1"=="--check"      set "CHECK=1"
if /i "%~1"=="--help"       goto :help
shift
if not "%~1"=="" goto :args
:args_done

for /f "usebackq delims=" %%v in (`node -p "require('fs').readFileSync('backend/__init__.py','utf8').match(/__version__\s*=\s*[\x27\x22]([^\x27\x22]+)/)[1]" 2^>nul`) do set "VER=%%v"
if not defined VER set "VER=(unknown)"

echo ===============================================================
echo   %NAME%  -  release
echo ===============================================================
echo   version: %VER% (backend\__init__.py)
echo   branch : %BRANCH%   deploy: Render builds the pushed branch
echo.

where node >nul 2>nul || goto :no_node
where git  >nul 2>nul || goto :no_git
if not exist "%PY%" goto :no_venv

if "%CHECK%"=="1" (
  echo [check] %PY% present, cli.py present
  echo [check] no installer: the web app deploys from the pushed branch
  echo [check] nothing was bumped, checked, committed or pushed.
  goto :built
)

if "%BUILDONLY%"=="1" goto :no_bump
node -e "const fs=require('fs');const p='backend/__init__.py';const s=fs.readFileSync(p,'utf8');const m=s.match(/__version__\s*=\s*['\"]([0-9]+\.[0-9]+\.[0-9]+)['\"]/);if(!m){console.error('no __version__ x.y.z found');process.exit(1)}const parts=m[1].split('.').map(Number);parts[2]+=1;const next=parts.join('.');fs.writeFileSync(p,s.replace(m[0],'__version__ = \"'+next+'\"'));console.log(next);"
if errorlevel 1 goto :fail
for /f "usebackq delims=" %%v in (`node -p "require('fs').readFileSync('backend/__init__.py','utf8').match(/__version__\s*=\s*[\x27\x22]([^\x27\x22]+)/)[1]"`) do set "VER=%%v"
echo      bumped to %VER%
:no_bump

echo.
echo [1/2] verify (platforms load, version prints)
call "%PY%" cli.py --version
if errorlevel 1 goto :fail
call "%PY%" cli.py --list-platforms
if errorlevel 1 goto :fail

if "%BUILDONLY%"=="1" goto :built

echo.
echo [2/2] commit + push
git rev-parse --is-inside-work-tree >nul 2>nul || goto :no_repo
git status --short
git status --porcelain | findstr /I /C:"/data/" /C:"ud-" /C:"opera-profile" /C:".env" /C:"/uploads/" >nul 2>nul
if not errorlevel 1 goto :secret_guard
if "%YES%"=="1" goto :do_push
echo.
set /p OK="Commit and push to origin %BRANCH%? [y/N] "
if /i not "%OK%"=="y" goto :built
:do_push
git add -A
git commit -m "chore(release): %VER%"
if errorlevel 1 echo      (nothing to commit - pushing the current tree)
git push origin %BRANCH%
if errorlevel 1 goto :fail

:built
echo.
echo ===============================================================
echo   DONE - %NAME% %VER%
if "%BUILDONLY%"=="1" echo   (build only: nothing was committed or pushed)
echo ===============================================================
popd >nul
if "%CHECK%"=="1" exit /b 0
if "%YES%"=="1" exit /b 0
pause
exit /b 0

:help
echo Usage: release.bat [--yes] [--build-only] [--check]
popd >nul
exit /b 0
:no_node
echo [x] Node.js is not on PATH (used only to read/bump the version).
goto :fail
:no_git
echo [x] git is not on PATH.
goto :fail
:no_venv
echo [x] %PY% is missing - create the venv first.
goto :fail
:no_repo
echo [x] This folder is not a git repository - cannot push.
goto :fail
:secret_guard
echo [x] Refusing to commit: an .env, uploads or a browser profile is staged.
goto :fail
:fail
echo.
echo [x] RELEASE STOPPED. Fix the error above and re-run.
popd >nul
if "%YES%"=="1" exit /b 1
pause
exit /b 1
