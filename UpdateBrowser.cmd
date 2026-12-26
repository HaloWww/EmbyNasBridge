@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
if /i "%~1"=="--check" (
  "%PY%" -X utf8 install_windows.py --check
) else (
  "%PY%" -X utf8 install_windows.py --browser-only
)
set "RC=%ERRORLEVEL%"
popd
if /i not "%~1"=="--check" pause
exit /b %RC%
