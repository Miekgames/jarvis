@echo off
REM JARVIS: double-click to start.
REM
REM Before every start it makes sure everything JARVIS needs is installed
REM (scripts\install.py). The first run sets up a private Python environment
REM in .venv with JARVIS's packages and the browser it drives, which takes a
REM few minutes; after that it starts straight away, until an update needs
REM something new.
REM
REM   start.bat            start JARVIS
REM   start.bat --build    build the interface, then serve everything from one port
REM   start.bat --setup    run every install step again
REM   start.bat --check    say what's installed and change nothing
setlocal
title JARVIS
cd /d "%~dp0"

REM -- which Python --------------------------------------------------------
REM .venv when there is one. Otherwise a Python that already has JARVIS's
REM packages (set up by hand from the README) is used as it is. Otherwise a
REM fresh .venv is made, so nothing is installed into your own Python.
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if defined PY goto install

set "BASE="
for %%C in (python "py -3") do if not defined BASE %%~C -c "import sys, fastapi, uvicorn, anthropic, psutil, ddgs; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && set "BASE=%%~C"
if defined BASE goto usebase

call :findpython
if not defined BASE call :getpython
if not defined BASE goto nopython

echo.
echo   Setting up JARVIS for the first time, in a private Python environment (.venv).
if exist ".venv" rmdir /s /q ".venv"
%BASE% -m venv .venv
if errorlevel 1 goto failed
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install --disable-pip-version-check -q --upgrade pip
goto install

:usebase
set "PY=%BASE%"

REM -- install what's missing, then start ---------------------------------
:install
if /i "%~1"=="--check" goto check
if /i "%~1"=="--setup" goto setup
%PY% scripts\install.py
if errorlevel 1 goto failed

REM A download comes with the interface already built and no Node.js
REM toolchain, so it's served as it is.
set "MODE="
if exist "frontend\dist\index.html" if not exist "frontend\node_modules" if /i not "%~1"=="--build" set "MODE=--prebuilt"
%PY% start.py %MODE% %*
if errorlevel 1 pause
exit /b

:check
%PY% scripts\install.py --check
pause
exit /b 0

:setup
%PY% scripts\install.py --force
if errorlevel 1 goto failed
echo   Done. Double-click start.bat to start JARVIS.
pause
exit /b 0

REM -- finding or getting Python ------------------------------------------
:findpython
REM 3.12 first: every one of JARVIS's packages has a ready-made build for it.
for %%V in (3.12 3.11 3.10 3.13 3.9) do if not defined BASE py -%%V -c "" >nul 2>nul && set "BASE=py -%%V"
if not defined BASE python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && set "BASE=python"
REM Just installed, so not on this window's PATH yet.
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe") do if not defined BASE if exist "%%~P" set "BASE="%%~P""
exit /b 0

:getpython
echo.
echo   JARVIS needs Python 3.9 or newer, and it isn't installed.
where winget >nul 2>nul || exit /b 0
choice /c YN /m "  Install Python 3.12 now with winget"
if errorlevel 2 exit /b 0
winget install -e --id Python.Python.3.12
call :findpython
exit /b 0

:nopython
echo.
echo   JARVIS needs Python 3.9 or newer, and it isn't installed.
echo.
echo   Install it from https://www.python.org/downloads/
echo   (tick "Add python.exe to PATH" in the installer), or in a terminal run:
echo.
echo       winget install Python.Python.3.12
echo.
echo   Then double-click start.bat again.
echo.
pause
exit /b 1

:failed
echo.
echo   Setup didn't finish - see the messages above. Check your internet
echo   connection and double-click start.bat to try again.
echo.
pause
exit /b 1
