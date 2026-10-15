#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null; then echo "找不到 Python 3，請到 https://www.python.org/downloads/ 安裝"; read -r; exit 1; fi
python3 -m pip install -q --user -r requirements-window.txt 2>/dev/null || python3 -m pip install -q -r requirements-window.txt
python3 app_window.py
