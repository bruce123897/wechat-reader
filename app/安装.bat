@echo off
powershell -NoProfile -File "%~dp0install.ps1" -Pause
exit /b %errorlevel%
