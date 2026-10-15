# -*- coding: utf-8 -*-
"""YT 影音下載器 — 獨立視窗版（不需開瀏覽器）。
使用系統內建的網頁引擎顯示介面：Windows 為 Edge WebView2（Win10/11 內建），macOS 為 WebKit。"""
import sys
import threading

import webview

import app


def main():
    httpd, url = app.start_server(watchdog=False)
    window = webview.create_window(
        app.APP_NAME, url, width=1280, height=900, min_size=(860, 600),
        background_color="#040914", text_select=True)

    quitting = []

    def on_closing():
        # 此函式在介面執行緒上執行，不能在這裡開對話框；有下載中時先取消關閉，改由網頁詢問
        if quitting or not app.has_active_tasks():
            return True
        threading.Thread(target=lambda: window.evaluate_js(
            "if (confirm('還有下載工作在進行或排隊中，確定要關閉？')) "
            "fetch('/api/quit', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'})"
        ), daemon=True).start()
        return False

    def destroy():
        quitting.append(True)
        window.destroy()

    window.events.closing += on_closing
    app.ON_QUIT.append(destroy)   # 介面上的「結束程式」也會關閉視窗

    if httpd is not None:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    webview.start(private_mode=False)
    # 視窗關閉後結束所有下載與伺服器
    for t in list(app.TASKS.values()):
        app._kill(t.get("_proc"))
    if httpd is not None:
        httpd.shutdown()


if __name__ == "__main__":
    if app.IS_WIN:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
