@echo off
setlocal EnableExtensions
chcp 65001 >nul 2>&1
cd /d "%~dp0" || goto no_dir

set "LOG=%~dp0build.log"
set "VENV=%~dp0.build-venv"
set "PY=%VENV%\Scripts\python.exe"
set "BASEPY="
set "PYTHONUTF8=1"

>"%LOG%" echo GradeTracker build
>>"%LOG%" echo %DATE% %TIME%

where py >nul 2>&1
if not errorlevel 1 set "BASEPY=py -3"
if not defined BASEPY (
    where python >nul 2>&1
    if not errorlevel 1 set "BASEPY=python"
)
if not defined BASEPY goto no_python

%BASEPY% -c "import sys,struct; assert sys.version_info >= (3,10), 'Python 3.10+ is required'; assert struct.calcsize('P') == 8, '64-bit Python is required'; print(sys.version)" >>"%LOG%" 2>&1
if errorlevel 1 goto failed

if not exist "%PY%" (
    echo Creating build environment...
    %BASEPY% -m venv "%VENV%" >>"%LOG%" 2>&1
    if errorlevel 1 goto failed
)

echo Installing build dependencies...
"%PY%" -m pip install --upgrade pip >>"%LOG%" 2>&1
if errorlevel 1 goto failed
"%PY%" -m pip install -r requirements.txt >>"%LOG%" 2>&1
if errorlevel 1 goto failed

echo Checking source files...
"%PY%" -m compileall -q main.py qt_main.py browser_connector.py grade_core.py homework_core.py download_core.py performance_core.py refresh_core.py search_core.py >>"%LOG%" 2>&1
if errorlevel 1 goto failed

if exist tests (
    echo Running tests...
    "%PY%" -m unittest discover -s tests -v >>"%LOG%" 2>&1
    if errorlevel 1 goto failed
)

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo Building GradeTracker.exe...
"%PY%" -m PyInstaller --noconfirm --clean GradeTracker.spec >>"%LOG%" 2>&1
if errorlevel 1 goto failed
if not exist "dist\GradeTracker.exe" goto failed

for %%I in ("dist\GradeTracker.exe") do set "SIZE=%%~zI"
set /a SIZE_MB=SIZE/1048576

echo.
echo Build completed.
echo Output: %~dp0dist\GradeTracker.exe
echo Size: %SIZE_MB% MB
echo Log: %LOG%
pause
exit /b 0

:no_python
echo Python 3.10+ x64 was not found. Install it and run this script again.
goto failed

:no_dir
echo Could not open the project folder.
pause
exit /b 1

:failed
echo.
echo Build failed. See build.log for details.
if exist "%LOG%" powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 60"
pause
exit /b 1
