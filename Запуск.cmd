@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
if not exist "%~dp0portable\runtime\python.exe" goto missing
pushd "%~dp0portable\runtime"
if errorlevel 1 goto missing
set "check="
if /i "%~1"=="--check" set "check=--check"
.\python.exe -I -B -X utf8 start.py --backup %check%
set "rc=%errorlevel%"
popd
if "%rc%"=="0" exit /b 0
echo Код завершения %rc%
if not defined check pause
exit /b 1
:missing
echo Нет доступа к portable\runtime\python.exe. Распакуйте всю папку комплекта.
pause
exit /b 1
