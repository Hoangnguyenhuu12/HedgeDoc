@echo off
chcp 65001 >nul
title HedgeDoc - Restore
cd /d "%~dp0"
".venv\Scripts\python.exe" scripts\restore_backup.py
pause
