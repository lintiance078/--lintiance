@echo off
cd /d "%~dp0"
if exist "D:\python\pythonw.exe" (
  start "" "D:\python\pythonw.exe" "%~dp0screen_leak_marker.py"
) else (
  start "" pythonw "%~dp0screen_leak_marker.py"
)