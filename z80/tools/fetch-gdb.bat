@echo off
rem Download the Z80 GDB (z80-unknown-elf-gdb) into the Core.
rem The actual work is done by fetch-gdb.ps1. See it for usage.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch-gdb.ps1" %*
exit /b %ERRORLEVEL%
