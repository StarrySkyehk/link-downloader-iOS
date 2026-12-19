@echo off
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -X utf8 tools\build_release.py
exit /b %errorlevel%
