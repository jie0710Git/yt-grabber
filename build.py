"""打包成可攜執行檔（請在目標作業系統上執行；也可用 GitHub Actions 自動建置）。

  python build.py            瀏覽器版：Windows → dist/YT影音下載器.exe；Mac → dist/YT影音下載器
  python build.py --window   獨立視窗版：Windows → dist/YT影音下載器-視窗版.exe；Mac → dist/YT影音下載器-視窗版.app
"""
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
WINDOW = "--window" in sys.argv
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
sep = ";" if IS_WIN else ":"

name = "YT影音下載器-視窗版" if WINDOW else "YT影音下載器"
args = [
    sys.executable, "-m", "PyInstaller", "app_window.py" if WINDOW else "app.py",
    "--clean", "--noconfirm", "--name", name,
    "--add-data", "web%sweb" % sep,
    # 排除用不到的大型模組，縮小檔案
    "--exclude-module", "tkinter", "--exclude-module", "unittest",
    "--exclude-module", "pydoc", "--exclude-module", "test",
    "--exclude-module", "numpy", "--exclude-module", "cryptography",
    "--exclude-module", "PIL", "--exclude-module", "matplotlib",
]
if WINDOW and IS_MAC:
    # macOS 視窗版做成 .app（onedir 啟動較快，也是 Apple 建議的格式）
    args += ["--windowed", "--osx-bundle-identifier", "app.ytgrabber.window"]
else:
    args.append("--onefile")
    if IS_WIN:
        args.append("--noconsole")
if WINDOW:
    # 只保留各平台實際用到的網頁引擎
    for mod in ("webview.platforms.gtk", "webview.platforms.qt", "webview.platforms.android",
                "PyQt5", "PyQt6", "PySide2", "PySide6", "gi"):
        args += ["--exclude-module", mod]
subprocess.check_call(args)
print("\n完成！執行檔位於 dist/ 資料夾")
