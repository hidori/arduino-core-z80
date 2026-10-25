@echo off
rem Download the RC2014 ROM and the CP/M 2.2 system track for MAME.
rem The actual work is done by fetch-rc2014.ps1. See it for usage.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch-rc2014.ps1" %*
exit /b %ERRORLEVEL%
