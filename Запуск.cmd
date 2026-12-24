@echo off
setlocal
pushd "%~dp0" || exit /b 1
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "VENV_PY=.venv\Scripts\python.exe"
if exist "%VENV_PY%" goto install
py -3.12 -V >nul 2>&1
if errorlevel 1 goto fallback
py -3.12 -m venv .venv || goto fail
goto install
:fallback
python -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if errorlevel 1 goto missing
python -m venv .venv || goto fail
:install
echo Проверка и установка библиотек...
"%VENV_PY%" -m pip install --disable-pip-version-check --only-binary=:all: -q -r requirements.txt || goto fail
"%VENV_PY%" launch.py "%~1" || goto fail
popd
exit /b 0
:missing
echo Установите Python 3.12 x64 с python.org и включите Add Python to PATH.
:fail
echo Запуск прерван. Проверьте сообщение выше и доступ к интернету.
pause
popd
exit /b 1
