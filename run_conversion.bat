@echo off
cd /d "%~dp0"

where py >nul 2>nul
if not errorlevel 1 (
    echo Installation des dependances...
    py -m pip install -r requirements.txt
    echo.
    echo Lancement du script...
    py conversion_standalone.py
) else (
    echo Python n'est pas accessible.
    echo 1 Desactive l'alias Python dans Windows
    echo 2 Ou installe Python depuis python.org et coche "Add Python to PATH"
    echo.
    pause
    exit /b 1
)

echo.
pause