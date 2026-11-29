@echo off
rem Install Cycles for Maya 2026 (maCycles). Double-click, or run with options: install.bat -InstallDir D:\maCycles
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set rc=%errorlevel%
pause
exit /b %rc%
