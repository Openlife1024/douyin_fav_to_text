@echo off
REM 抖音收藏视频转文字 - Windows 启动脚本
REM 双击运行，或命令行: run.bat --zip 你的导出文件.zip

cd /d "%~dp0"

set PYTHON=C:\Users\Ling\.workbuddy\binaries\python\versions\3.13.12\python.exe

if not exist "%PYTHON%" (
    echo Python not found at %PYTHON%
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   抖音收藏视频转文字工具
echo ============================================================
echo.

REM 检查 ffmpeg
where ffmpeg >nul 2>nul
if %errorlevel% neq 0 (
    echo [WARNING] ffmpeg not found! Please install ffmpeg first:
    echo   Option 1: winget install ffmpeg
    echo   Option 2: Download from https://ffmpeg.org/download.html
    echo   Option 3: choco install ffmpeg
    echo.
)

REM 运行主程序
"%PYTHON%" main.py %*

echo.
echo Done!
pause
