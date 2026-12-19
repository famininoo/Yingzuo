@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONPATH="
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -X utf8 launch.py %*
) else (
  python -B -X utf8 launch.py %*
)
set "result=%errorlevel%"
if "%result%"=="0" exit /b 0
if "%~1"=="" (
  echo If Python is missing, install Python 3.10+ and run Setup.cmd.
  pause
)
exit /b %result%
