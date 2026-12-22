@echo off
rem Runs ApplyPilot with its own virtual environment, from any folder:  applypilot run
setlocal
set "HERE=%~dp0"
if not exist "%HERE%.venv\Scripts\python.exe" (
  echo ApplyPilot is not set up yet. Run once:
  echo   powershell -ExecutionPolicy Bypass -File "%HERE%setup.ps1"
  exit /b 1
)
set "PYTHONPATH=%HERE%;%PYTHONPATH%"
"%HERE%.venv\Scripts\python.exe" -m applypilot %*
