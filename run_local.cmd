@echo off
setlocal
cd /d "%~dp0"
python "%~dp0server.py" --host 127.0.0.1 --port 8765
endlocal
