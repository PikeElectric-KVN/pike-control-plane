@echo off
rem Pike Runtime supervisor: keeps main.py running, restarting it 10 s after it
rem exits for any reason. Started at boot by the "PikeRuntime" scheduled task
rem that install.ps1 registers. Output goes to logs\runtime.log.
cd /d "%~dp0"
if not exist logs mkdir logs
:loop
echo [%date% %time%] starting runtime>> logs\runtime.log
"%~dp0.venv\Scripts\python.exe" "%~dp0main.py" >> logs\runtime.log 2>&1
echo [%date% %time%] runtime exited with code %errorlevel%; restarting in 10 s>> logs\runtime.log
timeout /t 10 /nobreak > nul
goto loop
