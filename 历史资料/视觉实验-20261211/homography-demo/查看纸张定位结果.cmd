@echo off
setlocal
chcp 65001 >nul
rem Keep this Windows launcher in CRLF format.
cd /d "%~dp0"
if errorlevel 1 exit /b 1
set "PYTHONUTF8=1"
python -X utf8 paper_detection_viewer.py --results "%~dp0mapping-runs/five-photo-review-20261211-210925-315056/prepared/improvement-20261211-213830-875620/evaluation/results.json"
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo [ERROR] 无法打开纸张定位结果。请保留上方错误信息。
  pause
)
endlocal & exit /b %EXIT_CODE%
