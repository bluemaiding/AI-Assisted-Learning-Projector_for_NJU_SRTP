@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=C:\Users\bluem\AppData\Local\Programs\Python\Python313\python.exe"
set "PATH=C:\Users\bluem\AppData\Local\Programs\Python\Python313\Scripts;%PATH%"

where pio >nul 2>nul
if errorlevel 1 (
  echo [ERROR] 找不到 pio（PlatformIO）。请确认 Python313\Scripts 在 PATH 里。
  pause
  exit /b 1
)

echo ===================== 串口 =====================
"%PY%" port.py list
set "PORT="
for /f "delims=" %%p in ('"%PY%" port.py pick 2^>nul') do set "PORT=%%p"

if not defined PORT goto askport
echo.
echo 自动选定端口: %PORT%
goto compile

:askport
echo.
echo 自动选择失败（没有串口或有多个候选）。
echo 提示：只插开发板那根线；板子上有两个 Type-C，请插标 COM/UART 的那个。
set /p PORT=请手工输入 COM 号（例如 COM5，直接回车退出）:
if not defined PORT goto noport
goto compile

:noport
echo 已退出。
pause
exit /b 1

:compile
echo.
echo ===================== 编译 =====================
call pio run -e esp32s3_n16r8
if errorlevel 1 (
  echo.
  echo [ERROR] 编译失败，未进入烧录。上方是编译器原始输出。
  pause
  exit /b 1
)

echo.
echo ===================== 烧录 =====================
call pio run -e esp32s3_n16r8 -t upload --upload-port %PORT%
if errorlevel 1 (
  echo.
  echo [ERROR] 烧录失败。常见处置：
  echo   1. 按住 BOOT 键不放，按一下 RST，再松开 BOOT，然后重跑本脚本
  echo   2. 换板子另一个 Type-C 口
  echo   3. 关掉占用该 COM 的串口工具
  pause
  exit /b 1
)

echo.
echo =====================================================
echo  烧录完成。接下来：
echo   1. 双击 2-看串口.cmd 看启动日志
echo   2. 日志出现 chip id = 0x5640 说明 SCCB 通了
echo   3. 手机/电脑连 WiFi: OV5640-TEST / 12345678
echo   4. 浏览器打开 http://192.168.4.1/
echo =====================================================
pause
endlocal & exit /b 0
