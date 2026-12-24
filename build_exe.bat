@echo off
setlocal EnableExtensions
chcp 65001 >nul 2>&1
cd /d "%~dp0"
if errorlevel 1 goto no_dir
set "LOG=%~dp0build.log"
set "VENV=%~dp0.build-venv"
set "PY=%VENV%\Scripts\python.exe"
set "BASEPY="
set "PYTHONUTF8=1"
>"%LOG%" echo GradeTracker Qt Essentials build
>>"%LOG%" echo %DATE% %TIME%
where py >nul 2>&1
if not errorlevel 1 (set "BASEPY=py -3") else (where python >nul 2>&1 && set "BASEPY=python")
if not defined BASEPY goto no_python
%BASEPY% -c "import sys,struct; assert sys.version_info >= (3,10), 'Python 3.10+ required'; assert struct.calcsize('P') == 8, '64-bit Python required'; print(sys.version)" >>"%LOG%" 2>&1
if errorlevel 1 goto failed
if not exist "%PY%" (
  echo Creating build environment...
  %BASEPY% -m venv "%VENV%" >>"%LOG%" 2>&1
  if errorlevel 1 goto failed
)
echo Installing minimal Qt runtime and build dependencies...
"%PY%" -m pip install --upgrade pip >>"%LOG%" 2>&1
if errorlevel 1 goto failed
"%PY%" -m pip install -r requirements.txt >>"%LOG%" 2>&1
if errorlevel 1 goto failed
echo Running project tests...
"%PY%" -m unittest discover -s tests -v >>"%LOG%" 2>&1
if errorlevel 1 goto failed
echo Building GradeTracker.exe...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name GradeTracker ^
  --hidden-import PySide6.QtCore ^
  --hidden-import PySide6.QtGui ^
  --hidden-import PySide6.QtWidgets ^
  --hidden-import websocket ^
  --hidden-import websocket._abnf ^
  --hidden-import websocket._core ^
  --hidden-import websocket._handshake ^
  --hidden-import websocket._http ^
  --hidden-import websocket._socket ^
  --hidden-import grade_core ^
  --hidden-import homework_core ^
  --hidden-import browser_connector ^
  --hidden-import performance_core ^
  --hidden-import search_core ^
  --hidden-import download_core ^
  --hidden-import refresh_core ^
  --exclude-module PySide6.Qt3DCore ^
  --exclude-module PySide6.Qt3DRender ^
  --exclude-module PySide6.Qt3DInput ^
  --exclude-module PySide6.Qt3DLogic ^
  --exclude-module PySide6.QtCharts ^
  --exclude-module PySide6.QtDataVisualization ^
  --exclude-module PySide6.QtMultimedia ^
  --exclude-module PySide6.QtPdf ^
  --exclude-module PySide6.QtPdfWidgets ^
  --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.QtQuickControls2 ^
  --exclude-module PySide6.QtQuickWidgets ^
  --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtWebEngineQuick ^
  --exclude-module PySide6.QtLocation ^
  --exclude-module PySide6.QtPositioning ^
  --exclude-module PySide6.QtRemoteObjects ^
  --exclude-module PySide6.QtSensors ^
  --exclude-module PySide6.QtSerialPort ^
  --exclude-module PySide6.QtSerialBus ^
  --exclude-module PySide6.QtSpatialAudio ^
  --exclude-module PySide6.QtTest ^
  --exclude-module PySide6.QtVirtualKeyboard ^
  --exclude-module PySide6.QtWebChannel ^
  --exclude-module PySide6.QtWebSockets ^
  main.py >>"%LOG%" 2>&1
if errorlevel 1 goto failed
if not exist "dist\GradeTracker.exe" goto failed
copy /y "dist\GradeTracker.exe" "%~dp0GradeTracker.exe" >>"%LOG%" 2>&1
if errorlevel 1 goto failed
for %%I in ("%~dp0GradeTracker.exe") do set "SIZE=%%~zI"
set /a SIZE_MB=SIZE/1048576
echo.
echo BUILD SUCCESS: %~dp0Assets\GradeTracker.exe
echo EXE SIZE: %SIZE_MB% MB
if %SIZE_MB% GTR 75 echo WARNING: size exceeds 75 MB target. See build.log.
echo See build.log for details.
pause
exit /b 0
:no_python
echo Python 3.10+ x64 was not found.>>"%LOG%"
echo Install Python 3.10+ x64 and retry.
goto failed
:no_dir
echo Could not open project folder.
pause
exit /b 1
:failed
echo.
echo BUILD FAILED. Details in build.log.
if exist "%LOG%" powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 60"
echo.
pause
exit /b 1