@echo off
rem EEL sentinels: start three nodes (manual use; boot_eel.ps1 is idempotent)
cd /d "%~dp0.."
set PY=C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
set SENT=127.0.0.1:26379,127.0.0.1:26380
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s1 --interval 10 --sentinel-addrs %SENT% --qq-watch on --qq-interval 300 --keep-awake on
timeout /t 1 /nobreak >nul
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s2 --interval 10 --sentinel-addrs %SENT% --qq-watch on --qq-interval 300 --keep-awake on
timeout /t 1 /nobreak >nul
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s3 --interval 10 --sentinel-addrs %SENT% --qq-watch on --qq-interval 300 --keep-awake on
