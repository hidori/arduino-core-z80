@echo off
rem Run a .COM file on MAME's RC2014 Zed Pro (CP/M 2.2 in RomWBW).
rem The actual work is done by run-cpm.ps1. See it for usage.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-cpm.ps1" %*
exit /b %ERRORLEVEL%
