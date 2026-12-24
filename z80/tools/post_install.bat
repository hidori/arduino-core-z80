@echo off
rem Arduino IDE / CLI runs this after the installation by Boards Manager.
rem If it fails, sdcc.ps1 downloads the missing tools at the first build.
call "%~dp0fetch-tools.bat"
exit /b %ERRORLEVEL%
