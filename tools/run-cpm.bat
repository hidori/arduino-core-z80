@echo off
rem Run a .COM file on MAME's RC2014 Pro (the official RC2014 CP/M 2.2).
rem The actual work is done by run-cpm.ps1. See it for usage.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-cpm.ps1" %*
exit /b %ERRORLEVEL%
