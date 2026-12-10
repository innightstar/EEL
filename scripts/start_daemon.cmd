@echo off
rem EEL bot 守护：开机自启。daemon 独立进程，bot 崩了它拉起，
rem 拉不起来会通过 NapCat 给 owner 发 QQ 报警。
cd /d "%~dp0"
set PY=C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
start "" /min "%PY%" -u "scripts\run_daemon.py" --interval 15
