@echo off
rem Desktop operations entry: always use the DSH runtime python
rem (it has Pillow / redis installed). Calling plain "python" may hit
rem another interpreter - observed as "missing Pillow".
setlocal
set PY=C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
cd /d "%~dp0.."
"%PY%" -m eel.desktop %*
