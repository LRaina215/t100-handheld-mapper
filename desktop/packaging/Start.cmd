@echo off
setlocal
title T100 Map Workbench
pushd "%~dp0" || exit /b 1
if not exist "runtime\python.exe" (
    echo Extract the complete ZIP before running Start.cmd.
    pause
    exit /b 1
)
chcp 65001 >nul
"runtime\python.exe" -B -X utf8 "desktop\server.py" %*
set "status=%ERRORLEVEL%"
popd
if not "%status%"=="0" pause
exit /b %status%
