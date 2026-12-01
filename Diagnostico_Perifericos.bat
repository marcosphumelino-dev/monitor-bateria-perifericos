@echo off
if exist "%~dp0MonitorBateria.exe" (
    "%~dp0MonitorBateria.exe" --diagnostico
) else (
    "%~dp0.venv\Scripts\python.exe" "%~dp0main.py" --diagnostico
)
if exist "%~dp0diagnostico_hid.txt" (
    notepad "%~dp0diagnostico_hid.txt"
)
