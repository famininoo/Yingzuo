@echo off
setlocal
pushd "%~dp0.."
python -B -X utf8 -m post serve --root post-projects --port 18868 --open
if errorlevel 1 pause
popd
