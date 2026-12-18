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

set /a TRY=0

:detect
echo ===================== 串口 =====================
"%PY%" port.py list
set "PORT="
for /f "delims=" %%p in ('"%PY%" port.py pick 2^>nul') do set "PORT=%%p"
if defined PORT goto compile

set /a TRY+=1
if %TRY% GEQ 3 goto giveup
echo.
echo 没自动认出来。板子上有两个 Type-C，插哪个都行
echo   原生 USB 口  -> VID 303A:1001
echo   CH340 串口口 -> VID 1A86:7523
echo 前提是这根线能传数据，不是纯充电线。
set /p PORT=请输入 COM 号（例如 COM11），直接回车=重新扫描:
if not defined PORT goto detect
goto compile

:giveup
echo.
echo 连续 3 次没拿到端口，退出。先跑 0-查串口.cmd 看 Windows 认到了什么。
pause
exit /b 1

:compile
echo.
echo 选定端口: %PORT%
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
echo  烧录完成。判定标准只有一个：上方出现 SUCCESS。
echo  下面按任意键只是关掉这个黑窗口，不会撤销烧录，
echo  也不影响板子里已经写好的程序。
echo =====================================================
pause
endlocal & exit /b 0
