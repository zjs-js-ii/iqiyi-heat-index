@echo off
cd /d "%~dp0"
if not exist "output" mkdir "output"
"D:\0258220145anaconda\python.exe" iqiyi_home.py >> "output\run.log" 2>&1
