@echo off
cd /d "%~dp0"
set "PY_EXE=C:\Users\User\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if exist "%PY_EXE%" (
  "%PY_EXE%" -m uvicorn app.main:app --reload --reload-dir app --host 0.0.0.0 --port 8000 --ws-ping-interval 20 --ws-ping-timeout 20
) else (
  python -m uvicorn app.main:app --reload --reload-dir app --host 0.0.0.0 --port 8000 --ws-ping-interval 20 --ws-ping-timeout 20
)
