@echo off
cd /d "%~dp0"

where py >nul 2>nul
if not errorlevel 1 (
    py gui_auto.py
) else (
    where python >nul 2>nul
    if not errorlevel 1 (
        python gui_auto.py
    ) else (
        echo Python est introuvable.
        echo Installe Python puis coche "Add Python to PATH".
        pause
        exit /b 1
    )
)

if errorlevel 1 (
    echo.
    echo Une erreur est survenue pendant le traitement.
    echo.
    pause
    exit /b 1
)

pause
