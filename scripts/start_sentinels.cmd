@echo off
rem EEL 哨兵：三个节点各自探测，Redis 投票仲裁，只有 leader 执行重启。
rem 连接串走 Redis Sentinel 发现主——主从切换后自动跟到新主。
cd /d "%~dp0"
set PY=C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
set SENT=127.0.0.1:26379,127.0.0.1:26380

start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s1 --interval 10 --sentinel-addrs %SENT%
timeout /t 1 /nobreak >nul
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s2 --interval 10 --sentinel-addrs %SENT%
timeout /t 1 /nobreak >nul
start "" /min "%PY%" -u "scripts\run_sentinel.py" --id s3 --interval 10 --sentinel-addrs %SENT%
