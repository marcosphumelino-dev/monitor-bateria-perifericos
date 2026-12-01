@echo off
if exist "%~dp0MonitorBateria.exe" (
    start "" "%~dp0MonitorBateria.exe"
) else (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
)
