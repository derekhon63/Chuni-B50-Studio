@echo off
setlocal
title chu-gen-v2 remote entry
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_remote.ps1"
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo start_remote.ps1 exited with code %RC%.
pause
exit /b %RC%
