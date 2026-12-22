@echo off
setlocal
if exist "%~dp0runtime\pythonw.exe" (
    start "ATOM Translate" "%~dp0runtime\pythonw.exe" -B -m desktop %*
    exit /b
)
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "ATOM Translate" ".venv\Scripts\pythonw.exe" -m desktop %*
    exit /b
)
echo Python runtime missing. Extract the complete Windows portable ZIP and try again.
echo For a source checkout, follow the setup steps in README.md.
pause
exit /b 1
