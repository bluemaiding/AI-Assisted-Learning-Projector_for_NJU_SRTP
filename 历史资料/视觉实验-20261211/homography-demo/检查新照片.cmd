@echo off
setlocal
chcp 65001 >nul
rem Keep this Windows launcher in CRLF format.
cd /d "%~dp0"
if errorlevel 1 exit /b 1
set "PYTHONUTF8=1"
python -X utf8 fresh_paper_review.py
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo [ERROR] 无法打开新照片检查。请保留上方报错，不要立即重装环境。
  pause
)
endlocal & exit /b %EXIT_CODE%
