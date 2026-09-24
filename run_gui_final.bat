@echo off
cd /d "%~dp0"

set "PY_WIN=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
set "PY_ALT=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"

if exist "%PY_WIN%" (
    "%PY_WIN%" gui_app.py
    exit /b %errorlevel%
)

if exist "%PY_ALT%" (
    "%PY_ALT%" gui_app.py
    exit /b %errorlevel%
)

where py >nul 2>1
if not errorlevel 1 (
    py gui_app.py
    exit /b %errorlevel%
)

where python >nul 2>1
if not errorlevel 1 (
    python gui_app.py
    exit /b %errorlevel%
)

echo.
echo Python n'a pas ete trouve dans cet environnement.
echo Installe Python 3.14 ou ajoute le dossier Python au PATH.
echo.
pause
exit /b 1
