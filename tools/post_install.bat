@echo off
rem Arduino IDE / CLI runs this after the installation by Boards Manager.
rem If it fails, sdcc.ps1 downloads the missing tools at the first build.
rem
rem Arduino IDE shows an error instead of the messages if they are not in UTF-8, so change
rem the code page while the messages (which have the path of the tools) are written.
setlocal
set "codepage="
for /f "tokens=2 delims=:" %%c in ('chcp') do set "codepage=%%c"
chcp 65001 >nul
call "%~dp0fetch-tools.bat"
set "result=%ERRORLEVEL%"
if defined codepage chcp %codepage% >nul
exit /b %result%
