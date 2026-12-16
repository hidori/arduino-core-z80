@echo off
rem Download the RC2014 ROM (RomWBW) for MAME.
rem The actual work is done by fetch-romwbw.ps1. See it for usage.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch-romwbw.ps1" %*
exit /b %ERRORLEVEL%
