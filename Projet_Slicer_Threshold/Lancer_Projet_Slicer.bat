@echo off
setlocal

set "APP_SCRIPT=%~dp0ThresholdSTL.py"

if defined SLICER_EXE if exist "%SLICER_EXE%" goto launch

for /d %%D in ("%ProgramFiles%\Slicer*") do (
    if exist "%%~fD\Slicer.exe" set "SLICER_EXE=%%~fD\Slicer.exe"
)

if not defined SLICER_EXE if defined LOCALAPPDATA (
    for /d %%D in ("%LOCALAPPDATA%\NA-MIC\Slicer*") do (
        if exist "%%~fD\Slicer.exe" set "SLICER_EXE=%%~fD\Slicer.exe"
    )
)

if not defined SLICER_EXE (
    for /f "delims=" %%S in ('where Slicer.exe 2^>nul') do (
        if not defined SLICER_EXE set "SLICER_EXE=%%S"
    )
)

if not defined SLICER_EXE (
    echo 3D Slicer est introuvable.
    echo Definis SLICER_EXE avec le chemin complet vers Slicer.exe, puis relance.
    pause
    exit /b 1
)

:launch
start "Rob-Vet Slicer" "%SLICER_EXE%" --python-script "%APP_SCRIPT%"
endlocal