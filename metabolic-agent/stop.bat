@echo off
setlocal
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
"%~dp0runtime\python\python.exe" "%~dp0runtime\launcher.py" --stop
echo.
pause
