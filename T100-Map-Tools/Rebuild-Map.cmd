@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Drop a T100 ZIP onto this file, or run: Rebuild-Map.cmd ^<T100-ZIP^>
  pause
  exit /b 2
)
"%~dp0.venv\Scripts\python.exe" "%~dp0rebuild_map.py" %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
