@echo off
rem Wrapper to run SDCC from Arduino CLI recipes on Windows.
rem The actual work is done by sdcc.ps1 in the same directory.
rem
rem Arguments are passed through as is (%*). sdcc.ps1 reads them from the
rem process command line, because batch parameters (%1, %2, ...) are split
rem at "=", "," and ";" as well as spaces.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0sdcc.ps1" %*
exit /b %ERRORLEVEL%
