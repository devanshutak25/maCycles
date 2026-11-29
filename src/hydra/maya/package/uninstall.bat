@echo off
rem Uninstall Cycles for Maya 2026 (maCycles): restores the Maya module file and shortcuts, removes this folder.
rem One line, run from %TEMP%, ending with "exit" (not "exit /b", which reads the deleted file): the folder
rem and this file are removed while it runs.
cd /d "%TEMP%" & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Uninstall %* & pause & exit
