@echo off
setlocal
cd /d "%~dp0"
where gradle >nul 2>nul
if errorlevel 1 (
  echo Gradle is not installed or not on PATH.
  echo Open Android Studio Terminal and run this command from clients\android:
  echo gradle wrapper --gradle-version 8.9 --distribution-type bin
  exit /b 1
)
gradle wrapper --gradle-version 8.9 --distribution-type bin
if errorlevel 1 exit /b 1
echo.
echo Gradle Wrapper generated. You can now run gradlew.bat --version
