@echo off
rem chu-gen-v2 one-click launcher (double-click this file).
rem ASCII only: cmd.exe may read this file as cp950, so keep text plain.
setlocal
cd /d "%~dp0"
title chu-gen-v2

set "PYTHONIOENCODING=utf-8"
if not defined CHUGEN_PORT set "CHUGEN_PORT=8080"
if not defined CHUGEN_SHOW set "CHUGEN_SHOW=1"

rem Dev copy first: _data is a local copy/junction of the frozen old repo's data.
if exist "_data" if not defined CHUGEN_DATA_ROOT set "CHUGEN_DATA_ROOT=%CD%\_data"

set "PY_EXE=%CD%\python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

echo.
echo   chu-gen-v2
echo   ----------------
if defined CHUGEN_DATA_ROOT (echo   data: %CHUGEN_DATA_ROOT%) else (echo   data: from global_config.yaml)
echo   url : http://127.0.0.1:%CHUGEN_PORT%/save
echo.
echo   Closing this window stops the app.
echo.

"%PY_EXE%" app.py
if errorlevel 1 (
    echo.
    echo   App exited with an error. See the messages above.
    pause
)
endlocal
