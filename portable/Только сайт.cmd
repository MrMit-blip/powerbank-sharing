@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0runtime" || exit /b 1
.\python.exe -I -B -X utf8 fallback.py
if errorlevel 1 pause
popd
