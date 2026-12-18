@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=C:\Users\bluem\AppData\Local\Programs\Python\Python313\python.exe"
set "PATH=C:\Users\bluem\AppData\Local\Programs\Python\Python313\Scripts;%PATH%"
"%PY%" -X utf8 run.py flash %*
set "RC=%ERRORLEVEL%"
pause
endlocal & exit /b %RC%
