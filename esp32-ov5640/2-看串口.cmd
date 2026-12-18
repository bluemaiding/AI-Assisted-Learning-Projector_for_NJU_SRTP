@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=C:\Users\bluem\AppData\Local\Programs\Python\Python313\python.exe"
"%PY%" -X utf8 run.py monitor
set "RC=%ERRORLEVEL%"
pause
endlocal & exit /b %RC%
