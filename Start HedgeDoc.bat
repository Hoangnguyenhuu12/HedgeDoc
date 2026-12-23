@echo off
chcp 65001 >nul
title HedgeDoc
cd /d "%~dp0"
".venv\Scripts\python.exe" run_app.py
if errorlevel 1 pause
