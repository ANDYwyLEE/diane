@echo off
REM Diane launcher:  bin\diane run | status | session start | ...      (bin\diane -h for help)
REM Uses the project venv when there is one; diane.py does the work.
setlocal
set "PY=python"
if exist "%~dp0..\venv\Scripts\python.exe" set "PY=%~dp0..\venv\Scripts\python.exe"
"%PY%" "%~dp0..\diane.py" %*
