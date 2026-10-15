@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo 找不到 Python，請到 https://www.python.org/downloads/ 安裝 3.10 以上版本（勾選 Add to PATH）& pause & exit /b)
python -m pip install -q -r requirements-window.txt
start "" pythonw app_window.py
