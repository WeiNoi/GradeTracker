@echo off
setlocal
set "APP_HOME=%~dp0"
set "GT_JAVA_HOME="
if exist "%APP_HOME%gradle-java-home.txt" set /p "GT_JAVA_HOME="<"%APP_HOME%gradle-java-home.txt"
if exist "%GT_JAVA_HOME%\bin\java.exe" set "JAVA_HOME=%GT_JAVA_HOME%"
if defined JAVA_HOME set "PATH=%JAVA_HOME%\bin;%PATH%"
if not exist "%APP_HOME%gradle\wrapper\gradle-wrapper.jar" (
  echo Gradle Wrapper JAR is missing. Run prepare-gradle-wrapper.bat first.
  exit /b 1
)
if not defined JAVA_HOME (
  echo JAVA_HOME is not set. Run prepare-gradle-wrapper.bat first or set a JDK 17/21.
  exit /b 1
)
"%JAVA_HOME%\bin\java.exe" -classpath "%APP_HOME%gradle\wrapper\gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain %*
endlocal
