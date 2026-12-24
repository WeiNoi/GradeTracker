@echo off
setlocal
call "%~dp0build-MoiZnaniya-Fix34.bat"
set "RESULT=%ERRORLEVEL%"
endlocal & exit /b %RESULT%
