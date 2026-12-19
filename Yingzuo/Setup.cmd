@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONPATH="
if not exist "requirements.txt" goto fail
if not exist ".venv\Scripts\python.exe" (
  python -c "import sys; sys.exit(sys.version_info[:2] < (3,10))"
  if errorlevel 1 goto python
  python -m venv .venv
  if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] < (3,10) or sys.prefix == sys.base_prefix)"
if errorlevel 1 goto python
echo The following workbench packages will be installed into the local .venv with pip.
type requirements.txt
echo.
echo No engine, model or external node will be installed.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --require-virtualenv -r requirements.txt
if errorlevel 1 goto fail
echo Ready. Run Start.cmd to open the local launcher.
pause
exit /b 0
:python
echo Install standard 64-bit Python 3.10 or later and enable python on PATH.
echo Existing virtual environments must use a compatible interpreter.
pause
exit /b 1
:fail
echo Could not prepare the local environment. Check the installation folder, Python and pip.
pause
exit /b 1
