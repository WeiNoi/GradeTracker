@echo off
setlocal
set "APP_HOME=%~dp0"

if not exist "%APP_HOME%gradle\wrapper\gradle-wrapper.jar" (
    echo Gradle Wrapper JAR is missing: gradle\wrapper\gradle-wrapper.jar
    exit /b 1
)

if defined JAVA_HOME if exist "%JAVA_HOME%\bin\java.exe" goto run_gradle

for %%I in (java.exe) do set "JAVA_EXE=%%~$PATH:I"
if not defined JAVA_EXE (
    echo Java was not found. Install JDK 17 and set JAVA_HOME or add java.exe to PATH.
    exit /b 1
)
for %%I in ("%JAVA_EXE%") do set "JAVA_HOME=%%~dpI.."

:run_gradle
"%JAVA_HOME%\bin\java.exe" -classpath "%APP_HOME%gradle\wrapper\gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain %*
set "RESULT=%ERRORLEVEL%"
endlocal & exit /b %RESULT%
