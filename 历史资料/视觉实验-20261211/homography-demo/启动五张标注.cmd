@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if errorlevel 1 exit /b 1
call "%~dp0启动纸面映射.cmd" --batch "%~dp0mapping-runs\five-photo-review-20261211-210925-315056\prepared\batch.json"
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
