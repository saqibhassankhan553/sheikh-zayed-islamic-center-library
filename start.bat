@echo off
title SZIC Library
cd /d "%~dp0"
if exist venv\Scripts\pythonw.exe goto ready
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get it from python.org and tick "Add Python to PATH".
  pause
  exit /b 1
)
echo First start: preparing the library. This needs internet and a few minutes.
%PY% -m venv venv
:ready
venv\Scripts\python.exe -c "import flask, oracledb" >nul 2>nul
if errorlevel 1 venv\Scripts\python.exe -m pip install --disable-pip-version-check flask oracledb
venv\Scripts\python.exe -c "import flask, oracledb"
if errorlevel 1 (
  echo The library could not be prepared. Check the internet connection and try again.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = New-Object -ComObject WScript.Shell; $l = $s.CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'SZIC Library.lnk')); $l.TargetPath = (Resolve-Path 'venv\Scripts\pythonw.exe').Path; $l.Arguments = 'app.py'; $l.WorkingDirectory = (Get-Location).Path; $l.IconLocation = (Resolve-Path 'static\library.ico').Path; $l.Save()"
start "" "venv\Scripts\pythonw.exe" app.py
