@echo off
rem Download the tools used by the Core from their distributors.
rem The actual work is done by fetch-tools.ps1. See it for usage.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch-tools.ps1" %*
exit /b %ERRORLEVEL%
