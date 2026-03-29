@echo off
title NQ News Feed
cd /d "%~dp0"

echo =========================================
echo  NQ News Feed - Starting...
echo =========================================
echo.

if not exist ".env" (
    echo [ERROR] .env file not found!
    echo Rinomina .env.example in .env e inserisci le API key.
    echo.
    pause
    exit /b 1
)

"C:\Users\ponzo\AppData\Local\Python\pythoncore-3.14-64\python.exe" backend\main.py

if %ERRORLEVEL% neq 0 (
    echo.
    echo [ERROR] Uscito con codice %ERRORLEVEL%
    pause
)
