@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if errorlevel 1 exit /b 1
set "PYTHONUTF8=1"
python -X utf8 "%~dp0paper-vision/capture_cam.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo [ERROR] 摄像头采集未成功运行，请保留上方错误信息。
  pause
)
endlocal & exit /b %EXIT_CODE%
