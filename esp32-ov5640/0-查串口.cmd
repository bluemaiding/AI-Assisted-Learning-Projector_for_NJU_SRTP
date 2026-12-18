@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=C:\Users\bluem\AppData\Local\Programs\Python\Python313\python.exe"

echo ============ Windows 认到的串口 ============
"%PY%" port.py list
echo.
echo 判读方法：
echo   VID 303A:1001  = 乐鑫原生 USB-Serial-JTAG（板子上的原生 USB 口）
echo   VID 1A86:7523  = CH340（板子上的 UART 口，经桥接芯片）
echo   VID 10C4:EA60  = CP210x
echo   没有 VID        = 不是 USB 串口设备，可能是别的虚拟口
echo.
echo 如果一个都没有：
echo   1. 换一根确认能传数据的线
echo   2. 换另一个 Type-C 口
echo   3. 设备管理器里看有没有带感叹号的未知设备（驱动未装）
pause
endlocal & exit /b 0
