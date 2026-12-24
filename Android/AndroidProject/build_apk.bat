@echo off
setlocal
cd /d "%~dp0" || exit /b 1

if not exist "gradle\wrapper\gradle-wrapper.jar" (
    echo Gradle Wrapper is missing: gradle\wrapper\gradle-wrapper.jar
    exit /b 1
)

call "%~dp0gradlew.bat" --no-daemon --console=plain clean :app:assembleDebug
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
    echo.
    echo Android build failed. Check the Gradle output above.
    exit /b %RESULT%
)

if not exist "app\build\outputs\apk\debug\app-debug.apk" (
    echo.
    echo Gradle finished, but the expected APK was not found.
    exit /b 1
)

echo.
echo Build completed:
echo %~dp0app\build\outputs\apk\debug\app-debug.apk
exit /b 0
