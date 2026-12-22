@echo off
chcp 65001 >nul
title HedgeDoc - Tai khoan
cd /d "%~dp0"
".venv\Scripts\python.exe" manage_accounts.py
if errorlevel 1 pause
