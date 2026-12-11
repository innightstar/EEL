@echo off
rem EEL 哨兵：三个节点各自探测，Redis 投票仲裁，只有 leader 执行重启。
rem 单点 daemon 已停用——守护者自己也是单点。
cd /d "%~dp0"
set PY=C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe

start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s1 --interval 10
timeout /t 1 /nobreak >nul
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s2 --interval 10
timeout /t 1 /nobreak >nul
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s3 --interval 10
