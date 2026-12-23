@echo off
chcp 65001 >nul
title HedgeDoc - Accounts
cd /d "%~dp0"
".venv\Scripts\python.exe" scripts\manage_accounts.py
if errorlevel 1 pause
