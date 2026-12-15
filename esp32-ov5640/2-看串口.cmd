@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=C:\Users\bluem\AppData\Local\Programs\Python\Python313\python.exe"
set "PATH=C:\Users\bluem\AppData\Local\Programs\Python\Python313\Scripts;%PATH%"

"%PY%" port.py list
set "PORT="
for /f "delims=" %%p in ('"%PY%" port.py pick 2^>nul') do set "PORT=%%p"

if not defined PORT (
  echo.
  set /p PORT=无法自动选端口，请手工输入 COM 号（例如 COM5）:
)
if not defined PORT (
  echo 已退出。
  pause
  exit /b 1
)

echo.
echo 打开 %PORT% @115200。按 Ctrl+C 退出监视。
echo 提示：如需烧录，先按 Ctrl+C 释放串口，否则烧录会报端口占用。
echo.
call pio device monitor --port %PORT% --baud 115200
pause
endlocal & exit /b 0
