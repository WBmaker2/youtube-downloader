@echo off
rem Double-click to prepare the tools and start the app. Messages are in English
rem because Korean text can break batch files on some Windows code pages.
cd /d "%~dp0"
set "VENV=%USERPROFILE%\.youtube-downloader\venv"
set "PY=%VENV%\Scripts\python.exe"
set "PYTHONUTF8=1"

rem pip is missing if the first installation was interrupted, so rebuild only this folder.
"%PY%" -m pip --version >nul 2>&1
if not errorlevel 1 goto update
set "BASE="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "BASE=py -3"
if not defined BASE python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "BASE=python"
if not defined BASE (
  echo Python 3.11 or newer is required. Install it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
echo Installing the tools for the first run. Please wait.
%BASE% -m venv --clear "%VENV%"
if errorlevel 1 (
  pause
  exit /b 1
)

:update
echo Checking for updates.
"%PY%" -m pip install -q --disable-pip-version-check -U -r requirements.txt
if not errorlevel 1 goto run
"%PY%" -c "import yt_dlp" >nul 2>&1
if errorlevel 1 (
  echo Could not install the tools. Check your internet connection and run this again.
  pause
  exit /b 1
)
echo Could not check for updates. Starting the installed version.

:run
"%PY%" app.py %*
if errorlevel 1 pause
