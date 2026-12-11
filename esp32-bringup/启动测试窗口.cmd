@echo off
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
set "PYTHON=C:\Users\bluem\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
"%PYTHON%" "%~dp0tool.py" gui
if errorlevel 1 pause
