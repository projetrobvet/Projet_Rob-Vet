@echo off
setlocal
cd /d "%~dp0"

set "PY_WIN=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
set "PY_ALT=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"

if exist "%PY_WIN%" (
    set "PYTHON=%PY_WIN%"
    goto :run
)

if exist "%PY_ALT%" (
    set "PYTHON=%PY_ALT%"
    goto :run
)

where py >nul 2>nul
if not errorlevel 1 (
    set "PYTHON=py"
    goto :run
)

where python >nul 2>nul
if not errorlevel 1 (
    set "PYTHON=python"
    goto :run
)

echo.
echo Python n'a pas ete trouve dans cet environnement.
echo Installe Python 3.14 ou ajoute le dossier Python au PATH.
echo.
pause
exit /b 1

:run
echo Python utilise : %PYTHON%
echo Installation/verifications des dependances...
"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Echec de l'installation des dependances.
    pause
    exit /b 1
)

echo Lancement du pipeline DICOM vers STL...
"%PYTHON%" gui_app.py
set "EXIT_CODE=%errorlevel%"
pause
exit /b %EXIT_CODE%
