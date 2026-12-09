@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto setup_failed
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto setup_failed
echo Setup complete. Drag the scan ZIP onto Rebuild-Map.cmd.
exit /b 0
:setup_failed
echo Setup failed. Install Python 3.12 and open Setup.cmd again.
pause
exit /b 1
