# -*- coding: utf-8 -*-
"""YT 影音下載器的命令列介面（給 Claude skill 使用，也可以直接在終端機執行）。

與圖形介面共用同一份程式碼（app.py）、同一個設定檔與 tools/ 元件資料夾。

用法：
  python ytg.py setup
  python ytg.py search "晴天" --channel "周杰倫" [--strict] [--page 2] [--n 10] [--json]
  python ytg.py download URL [URL ...] [--format mp3|mp4|mkv] [--out 資料夾] [--concurrency 3]
  python ytg.py batch 歌單.xlsx|歌單.docx|歌單.csv|歌單.txt [--n 3] [--strict] [--json]
  python ytg.py batch --lines "晴天, 周杰倫" "小幸運, 田馥甄" [--json]
  python ytg.py playlist URL [--json]
  python ytg.py ocr 圖片路徑 [--engine gemini|claude] [--json]
  python ytg.py settings [--set key=value ...]
  python ytg.py gui
"""
import argparse
import base64
import json
import mimetypes
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor


def _find_app_dir():
    """找出 app.py 所在的專案資料夾：先看環境變數 YTG_HOME，再從本檔案往上層找。"""
    env = os.environ.get("YTG_HOME")
    if env and os.path.isfile(os.path.join(env, "app.py")):
        return env
    d = os.path.dirname(os.path.abspath(__file__))
    for _ in range(8):
        cand = os.path.join(d, "app.py")
        if os.path.isfile(cand):
            with open(cand, encoding="utf-8") as f:
                if "YT 影音下載器" in f.read(4000):
                    return d
        d = os.path.dirname(d)
    sys.exit("找不到 YT 影音下載器的 app.py。請設定環境變數 YTG_HOME 指向專案資料夾"
             "（git clone https://github.com/jie0710Git/yt-grabber）。")


sys.path.insert(0, _find_app_dir())
import app  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


def out(obj, as_json):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
        return True
    return False


def ensure_tools_sync(quiet=False):
    """同步安裝缺少的元件（yt-dlp、ffmpeg、deno）。"""
    for name, label in app.TOOLS.items():
        if app.tool_path(name):
            app.TOOL_STATE[name].update(status="ready", progress=100)
            continue
        if not quiet:
            print("安裝缺少的元件：%s …" % label, file=sys.stderr)
        app.INSTALLERS[name]()
        app.TOOL_STATE[name].update(status="ready", progress=100)


def _dur(sec):
    if not sec:
        return ""
    sec = int(sec)
    return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60) if sec >= 3600 else "%d:%02d" % (sec // 60, sec % 60)


# ------------------------------------------------------------------ 指令 ------
def cmd_setup(a):
    ensure_tools_sync()
    res = {n: app.tool_path(n) for n in app.TOOLS}
    if not out({"tools": res, "data_dir": app.DATA_DIR}, a.json):
        for n, p in res.items():
            print("✅ %-7s %s" % (n, p))
        print("資料夾：%s" % app.DATA_DIR)


def cmd_search(a):
    ensure_tools_sync(quiet=True)
    r = app.search(a.query or "", a.page, max(1, min(50, a.n)), a.channel or "", a.strict)
    if out(r, a.json):
        return
    if not r["items"]:
        print("找不到結果。" + ("可以拿掉 --strict 再試。" if a.strict else ""))
        return
    start = (a.page - 1) * a.n
    for i, it in enumerate(r["items"], start + 1):
        badge = " ✓頻道相符" if it.get("channel_match", 0) >= 2 else ""
        print("%2d. %s\n    頻道：%s%s｜長度：%s｜%s" % (i, it["title"], it["channel"], badge,
                                                   _dur(it["duration"]) or "—", it["url"]))
    if r["has_next"]:
        print("（還有下一頁：加上 --page %d）" % (a.page + 1))


def cmd_batch(a):
    """批次搜尋：檔案（Word / Excel / CSV / TXT）或多行文字，每行「歌名, 頻道」，最多 50 首。"""
    ensure_tools_sync(quiet=True)
    if a.lines:
        parsed = app.parse_song_list("list.txt", "\n".join(a.lines).encode("utf-8"))
    elif a.file:
        path = os.path.abspath(os.path.expanduser(a.file))
        with open(path, "rb") as f:
            parsed = app.parse_song_list(path, f.read())
    else:
        sys.exit("請提供檔案路徑，或用 --lines 直接給歌曲清單")
    songs = parsed["songs"]
    if not songs:
        sys.exit("清單裡沒有找到歌名")
    if parsed["truncated"]:
        print("清單共 %d 首，只搜尋前 %d 首" % (parsed["total"], app.MAX_BATCH_SEARCH), file=sys.stderr)

    def one(song):
        try:
            r = app.search(song["q"], 1, max(1, min(10, a.n)), song["ch"], a.strict)
            return dict(song, items=r["items"], error="")
        except RuntimeError as e:
            return dict(song, items=[], error=str(e))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, songs))
    if out(results, a.json):
        return
    for i, r in enumerate(results, 1):
        head = "%2d. %s%s" % (i, r["q"], "（頻道：%s）" % r["ch"] if r["ch"] else "")
        if not r["items"]:
            print(head + "\n    ❌ " + (r["error"] or "找不到結果"))
            continue
        top = r["items"][0]
        badge = " ✓頻道相符" if top.get("channel_match", 0) >= 2 else ""
        print("%s\n    → %s｜%s%s｜%s" % (head, top["title"], top["channel"], badge, top["url"]))


def cmd_playlist(a):
    ensure_tools_sync(quiet=True)
    title, items = app.expand_playlist(a.url)
    if out({"title": title, "count": len(items), "items": items}, a.json):
        return
    print("播放清單「%s」共 %d 部：" % (title, len(items)))
    for i, it in enumerate(items, 1):
        print("%3d. %s｜%s" % (i, it["title"], it["url"]))


def cmd_download(a):
    ensure_tools_sync(quiet=True)
    # 本次執行的選項（不寫回設定檔）
    if a.out:
        app.SETTINGS["download_dir"] = os.path.abspath(os.path.expanduser(a.out))
    if a.quality:
        app.SETTINGS["video_quality"] = a.quality
    if a.audio_quality:
        app.SETTINGS["audio_quality"] = a.audio_quality
    if a.filename:
        app.SETTINGS["filename_style"] = a.filename
    if a.no_thumbnail:
        app.SETTINGS["embed_thumbnail"] = False
    fmt = a.format or app.SETTINGS["format"]
    bad = [u for u in a.urls if not app.YT_RE.match(u)]
    if bad:
        sys.exit("不是有效的 YouTube 網址：%s" % bad[0])
    tasks = [{"id": str(i), "url": u, "title": u, "format": fmt, "status": "queued", "progress": 0.0,
              "speed": "", "eta": "", "file": "", "error": "", "phase": "", "_proc": None, "_cancel": False}
             for i, u in enumerate(a.urls)]
    print("下載 %d 個項目（%s）到：%s" % (len(tasks), fmt.upper(), app.SETTINGS["download_dir"]),
          file=sys.stderr)

    stop = threading.Event()

    def reporter():
        last = ""
        while not stop.wait(3):
            line = "｜".join("%s %s%%" % (t["title"][:18], t["progress"]) for t in tasks
                             if t["status"] in ("downloading", "processing"))
            if line and line != last:
                print("進度：" + line, file=sys.stderr)
                last = line
    threading.Thread(target=reporter, daemon=True).start()
    with ThreadPoolExecutor(max_workers=max(1, min(10, a.concurrency))) as pool:
        list(pool.map(app.run_task, tasks))
    stop.set()

    results = [{"url": t["url"], "title": t["title"], "status": t["status"], "file": t["file"],
                "error": t["error"]} for t in tasks]
    if not out(results, a.json):
        for r in results:
            if r["status"] == "done":
                print("✅ %s\n   → %s" % (r["title"], r["file"]))
            else:
                print("❌ %s\n   原因：%s" % (r["title"], r["error"]))
    if any(r["status"] != "done" for r in results):
        sys.exit(1)


def cmd_ocr(a):
    path = os.path.abspath(os.path.expanduser(a.image))
    mime = mimetypes.guess_type(path)[0] or "image/jpeg"
    if mime not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
        sys.exit("僅支援 JPG / PNG / GIF / WEBP 圖片")
    with open(path, "rb") as f:
        data = f.read()
    if len(data) > 15 * 1024 * 1024:
        sys.exit("圖片太大（超過 15 MB），請先縮小")
    url = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())
    engine = a.engine
    if engine == "auto":
        has_g = app.SETTINGS.get("gemini_key") or os.environ.get("GEMINI_API_KEY")
        engine = "gemini" if has_g else "claude"
    r = (app.ocr_gemini if engine == "gemini" else app.ocr_claude)(url)
    if out(r, a.json):
        return
    print("辨識引擎：%s，共 %d 首" % (r["engine"], len(r["songs"])))
    for i, s in enumerate(r["songs"], 1):
        warn = " ⚠把握度低" if s.get("confidence", 1) < 0.7 else ""
        print("%2d. 歌名：%s｜歌手：%s｜搜尋：%s%s" % (i, s.get("title", ""), s.get("artist", "") or "—",
                                                s.get("query", ""), warn))


def cmd_settings(a):
    if a.set:
        new = {}
        for kv in a.set:
            k, _, v = kv.partition("=")
            if k not in app.DEFAULT_SETTINGS:
                sys.exit("沒有這個設定：%s（可用：%s）" % (k, ", ".join(app.DEFAULT_SETTINGS)))
            d = app.DEFAULT_SETTINGS[k]
            new[k] = (v.lower() in ("1", "true", "yes", "on")) if isinstance(d, bool) else \
                int(v) if isinstance(d, int) else v
        app.save_settings(new)
    out(app.public_settings(), True)


def cmd_gui(a):
    app.main()


def main():
    p = argparse.ArgumentParser(description="YT 影音下載器 命令列")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="安裝缺少的元件")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("search", help="關鍵字搜尋（可指定頻道名稱或作者）")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--channel", "-c", default="", help="頻道名稱或作者")
    s.add_argument("--strict", action="store_true", help="只保留頻道相符的影片")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--n", type=int, default=10, help="每頁筆數")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("batch", help="批次搜尋多首歌（檔案或多行文字，最多 50 首）")
    s.add_argument("file", nargs="?", help="Word (.docx)、Excel (.xlsx)、CSV 或 TXT")
    s.add_argument("--lines", nargs="+", help="直接給清單，每項「歌名, 頻道」")
    s.add_argument("--n", type=int, default=3, help="每首保留幾筆候選結果")
    s.add_argument("--strict", action="store_true", help="只保留頻道相符的影片")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_batch)

    s = sub.add_parser("playlist", help="列出播放清單內容")
    s.add_argument("url")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_playlist)

    s = sub.add_parser("download", help="下載一個或多個 YouTube 網址")
    s.add_argument("urls", nargs="+")
    s.add_argument("--format", "-f", choices=["mp3", "mp4", "mkv"])
    s.add_argument("--out", "-o", help="下載資料夾（預設使用程式設定）")
    s.add_argument("--quality", choices=["best", "2160", "1440", "1080", "720", "480", "360"])
    s.add_argument("--audio-quality", choices=["best", "320", "256", "192", "128"])
    s.add_argument("--filename", choices=["artist_title", "title"])
    s.add_argument("--no-thumbnail", action="store_true")
    s.add_argument("--concurrency", type=int, default=3)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_download)

    s = sub.add_parser("ocr", help="從照片辨識歌曲清單")
    s.add_argument("image")
    s.add_argument("--engine", choices=["auto", "gemini", "claude"], default="auto")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_ocr)

    s = sub.add_parser("settings", help="查看或修改設定")
    s.add_argument("--set", nargs="*", metavar="KEY=VALUE")
    s.set_defaults(fn=cmd_settings, json=True)

    s = sub.add_parser("gui", help="開啟圖形介面")
    s.set_defaults(fn=cmd_gui)

    a = p.parse_args()
    try:
        a.fn(a)
    except RuntimeError as e:
        sys.exit("錯誤：%s" % e)


if __name__ == "__main__":
    main()
