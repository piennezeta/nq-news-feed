@echo off
title NQ News Feed - Build
echo =========================================
echo  NQ News Feed - Building .exe
echo =========================================
echo.

:: Install PyInstaller if not present
python -m pip install pyinstaller --quiet
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Could not install PyInstaller
    pause
    exit /b 1
)

:: Clean previous build
if exist "dist" rmdir /s /q dist
if exist "build" rmdir /s /q build
if exist "nq-news-feed.spec" del nq-news-feed.spec

:: Build the exe
echo Building standalone executable...
python -m PyInstaller ^
    --onefile ^
    --console ^
    --name "nq-news-feed" ^
    --add-data "frontend;frontend" ^
    --hidden-import "aiohttp" ^
    --hidden-import "feedparser" ^
    --hidden-import "anthropic" ^
    --hidden-import "bs4" ^
    --hidden-import "plyer.platforms.win.notification" ^
    --paths "backend" ^
    backend\main.py

if %ERRORLEVEL% neq 0 (
    echo.
    echo [ERROR] Build failed!
    pause
    exit /b 1
)

echo.
echo =========================================
echo  Build successful!
echo  Output: dist\nq-news-feed.exe
echo =========================================
echo.
echo Creating distribution package...

:: Create dist package
if not exist "dist\package" mkdir "dist\package"
copy "dist\nq-news-feed.exe"  "dist\package\"
copy ".env.example"            "dist\package\"
copy "sources.json"            "dist\package\"
copy "README.txt"              "dist\package\" 2>nul

echo.
echo Distribution package ready in: dist\package\
echo.
echo Contents to share with friends:
echo   - nq-news-feed.exe
echo   - .env.example  (they rename to .env and fill API keys)
echo   - sources.json  (optional customization)
echo   - README.txt
echo.
pause
