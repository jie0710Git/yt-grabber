# -*- coding: utf-8 -*-
"""YT 影音下載器 — 可攜式、跨平台 (Windows / macOS / Linux)

架構：
  * 本程式啟動一個只聽 127.0.0.1 的小型網頁伺服器，並自動以瀏覽器開啟操作介面。
  * 下載核心使用 yt-dlp 官方執行檔；轉檔使用 ffmpeg；YouTube 解碼需要 deno。
    三者第一次啟動時自動下載到程式旁的 tools/ 資料夾（可攜、免安裝）。
  * 照片 OCR：AI 精準模式使用 Claude 視覺模型（支援手寫）；離線模式由瀏覽器端 Tesseract.js 處理。
"""
import base64
import io
import json
import os
import platform
import queue
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "YT 影音下載器"
APP_VERSION = "1.0.0"
DEFAULT_PORT = 17860
OCR_MODEL = "claude-opus-5-5"
MAX_BATCH = 10            # 同時下載數上限（1～10）
MAX_PER_REQUEST = 500     # 一次加入下載清單的數量不限 10 首，只設安全上限

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
FROZEN = getattr(sys, "frozen", False)
NO_WINDOW = 0x08000000 if IS_WIN else 0


# ---------------------------------------------------------------- 路徑 --------
def _resource_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        test = os.path.join(path, ".write_test")
        with open(test, "w") as f:
            f.write("ok")
        os.remove(test)
        return True
    except OSError:
        return False


def _data_dir():
    """可攜式：設定與工具放在執行檔旁；不可寫入時改用家目錄。"""
    base = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
    if IS_MAC and ".app/Contents" in base:
        base = os.path.dirname(base[: base.index(".app/Contents") + 4])
    if FROZEN and IS_MAC and "/AppTranslocation/" in base:
        base = ""
    if base and _writable(os.path.join(base, "YTGrabber_data")):
        return os.path.join(base, "YTGrabber_data")
    home = os.path.join(os.path.expanduser("~"), ".ytgrabber")
    os.makedirs(home, exist_ok=True)
    return home


RES_DIR = _resource_dir()
DATA_DIR = _data_dir()
TOOLS_DIR = os.path.join(DATA_DIR, "tools")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
os.makedirs(TOOLS_DIR, exist_ok=True)


def _ssl_context():
    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context()
    try:
        import certifi  # 打包後 macOS 沒有系統憑證，使用 certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


SSL_CTX = _ssl_context()


# ---------------------------------------------------------------- 設定 --------
DEFAULT_SETTINGS = {
    "download_dir": os.path.join(os.path.expanduser("~"), "Downloads", "YT下載"),
    "format": "mp3",            # mp3 / mp4 / mkv
    "video_quality": "1080",    # best / 2160 / 1440 / 1080 / 720 / 480 / 360
    "audio_quality": "320",     # 320 / 256 / 192 / 128 / best
    "concurrency": 3,           # 1~10
    "embed_thumbnail": True,
    "filename_style": "artist_title",  # artist_title（歌手 - 歌名）/ title（YouTube 原始標題）
    "notify": True,
    "sound": True,
    "api_key": "",
    "gemini_key": "",
    "ocr_engine": "auto",       # auto / claude / local
}
_settings_lock = threading.Lock()


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    return s


SETTINGS = load_settings()


def save_settings(new):
    with _settings_lock:
        for k, v in new.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "concurrency":
                v = max(1, min(MAX_BATCH, int(v)))
            SETTINGS[k] = v
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(SETTINGS, f, ensure_ascii=False, indent=2)


def public_settings():
    s = dict(SETTINGS)
    key = s.pop("api_key", "") or os.environ.get("ANTHROPIC_API_KEY", "")
    s["has_api_key"] = bool(key)
    s["api_key_hint"] = (key[:7] + "…" + key[-4:]) if len(key) > 12 else ""
    g = s.pop("gemini_key", "") or os.environ.get("GEMINI_API_KEY", "")
    s["has_gemini_key"] = bool(g)
    s["gemini_key_hint"] = (g[:6] + "…" + g[-4:]) if len(g) > 12 else ""
    return s


# ---------------------------------------------------------------- 工具管理 ----
def _arch():
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "x64"


def _exe(name):
    return name + (".exe" if IS_WIN else "")


TOOLS = {
    "yt-dlp": "下載核心 yt-dlp",
    "ffmpeg": "轉檔工具 ffmpeg",
    "deno": "YouTube 解碼器 deno",
}
TOOL_STATE = {k: {"status": "checking", "progress": 0, "error": "", "label": v}
              for k, v in TOOLS.items()}
_tool_lock = threading.Lock()


def tool_path(name):
    p = os.path.join(TOOLS_DIR, _exe(name))
    if os.path.isfile(p):
        return p
    return shutil.which(name)


def _download(url, dest, name, span=(0, 100)):
    req = urllib.request.Request(url, headers={"User-Agent": "YTGrabber/" + APP_VERSION})
    with urllib.request.urlopen(req, context=SSL_CTX, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        with open(dest, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    TOOL_STATE[name]["progress"] = int(span[0] + (span[1] - span[0]) * done / total)


def _chmod_x(path):
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _install_ytdlp():
    base = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
    if IS_WIN:
        fn = "yt-dlp.exe"
    elif IS_MAC:
        fn = "yt-dlp_macos"
    else:
        fn = "yt-dlp_linux_aarch64" if _arch() == "arm64" else "yt-dlp_linux"
    dest = os.path.join(TOOLS_DIR, _exe("yt-dlp"))
    _download(base + fn, dest + ".part", "yt-dlp")
    os.replace(dest + ".part", dest)
    _chmod_x(dest)


def _install_deno():
    a = "aarch64" if _arch() == "arm64" else "x86_64"
    if IS_WIN:
        target = "x86_64-pc-windows-msvc"
    elif IS_MAC:
        target = a + "-apple-darwin"
    else:
        target = a + "-unknown-linux-gnu"
    url = "https://github.com/denoland/deno/releases/latest/download/deno-%s.zip" % target
    tmp = os.path.join(TOOLS_DIR, "deno.zip")
    _download(url, tmp, "deno")
    dest = os.path.join(TOOLS_DIR, _exe("deno"))
    with zipfile.ZipFile(tmp) as z, open(dest, "wb") as out:
        out.write(z.read(_exe("deno")))
    os.remove(tmp)
    _chmod_x(dest)


def _install_ffmpeg():
    """從 PyPI 的 imageio-ffmpeg wheel 取出靜態 ffmpeg（各平台皆有、體積小、來源穩定）。"""
    req = urllib.request.Request("https://pypi.org/pypi/imageio-ffmpeg/json",
                                 headers={"User-Agent": "YTGrabber"})
    with urllib.request.urlopen(req, context=SSL_CTX, timeout=30) as r:
        meta = json.load(r)
    if IS_WIN:
        want = ["win_amd64"]
    elif IS_MAC:
        want = ["macosx", "arm64" if _arch() == "arm64" else "x86_64"]
    else:
        want = ["manylinux", "aarch64" if _arch() == "arm64" else "x86_64"]
    wheel = next((u for u in meta["urls"]
                  if u["filename"].endswith(".whl") and all(w in u["filename"] for w in want)), None)
    if not wheel:
        raise RuntimeError("找不到適用此平台的 ffmpeg")
    tmp = os.path.join(TOOLS_DIR, "ffmpeg.whl")
    _download(wheel["url"], tmp, "ffmpeg")
    dest = os.path.join(TOOLS_DIR, _exe("ffmpeg"))
    with zipfile.ZipFile(tmp) as z:
        member = next(n for n in z.namelist()
                      if "/binaries/" in n and os.path.basename(n).startswith("ffmpeg"))
        with open(dest, "wb") as out:
            out.write(z.read(member))
    os.remove(tmp)
    _chmod_x(dest)


INSTALLERS = {"yt-dlp": _install_ytdlp, "ffmpeg": _install_ffmpeg, "deno": _install_deno}


def ensure_tools(force=()):
    def run():
        for name in TOOLS:
            st = TOOL_STATE[name]
            if tool_path(name) and name not in force:
                st.update(status="ready", progress=100, error="")
                continue
            st.update(status="installing", progress=0, error="")
            try:
                INSTALLERS[name]()
                st.update(status="ready", progress=100)
            except Exception as e:  # noqa: BLE001 — 顯示給使用者
                st.update(status="error", error=str(e))
    if _tool_lock.locked():
        return
    def guarded():
        with _tool_lock:
            run()
    threading.Thread(target=guarded, daemon=True).start()


def tools_ready():
    return all(TOOL_STATE[n]["status"] == "ready" for n in TOOLS)


def _sub_env():
    env = dict(os.environ)
    env["PATH"] = TOOLS_DIR + os.pathsep + env.get("PATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _popen_kwargs():
    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL,
          "env": _sub_env(), "cwd": TOOLS_DIR}
    if IS_WIN:
        kw["creationflags"] = NO_WINDOW
    else:
        kw["start_new_session"] = True
    return kw


def run_ytdlp(args, timeout=90):
    exe = tool_path("yt-dlp")
    if not exe:
        raise RuntimeError("下載核心尚未安裝完成，請稍候")
    p = subprocess.run([exe, "--encoding", "utf-8", *args], timeout=timeout,
                       **{k: v for k, v in _popen_kwargs().items() if k not in ("stdout", "stderr")},
                       capture_output=True)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def update_ytdlp():
    code, out, err = run_ytdlp(["-U"], timeout=180)
    return (out + err).strip()[-400:]


# ---------------------------------------------------------------- 搜尋 --------
_search_cache = {}
_search_lock = threading.Lock()
PAGE = 10


def _fmt_entry(e):
    vid = e.get("id") or ""
    return {
        "id": vid,
        "title": e.get("title") or "(無標題)",
        "url": "https://www.youtube.com/watch?v=" + vid,
        "channel": e.get("channel") or e.get("uploader") or "",
        "duration": e.get("duration"),
        "views": e.get("view_count"),
        "thumb": "https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid,
    }


# 頻道名稱常見的附加字，比對時忽略（例如「周興哲 - Topic」「JayChouVEVO」「XXX 官方頻道」）
_CH_NOISE = re.compile(r"(-\s*topic|vevo|official|官方頻道|官方|頻道|channel|music|音樂)", re.I)


def _norm(text):
    text = _CH_NOISE.sub("", (text or "").lower())
    return re.sub(r"[\s\W_]+", "", text)


def channel_score(item, channel):
    """頻道相符程度：3 完全相符、2 部分相符、1 只出現在標題、0 不相符。"""
    want = _norm(channel)
    if not want:
        return 0
    have = _norm(item.get("channel"))
    if have and have == want:
        return 3
    if have and len(want) >= 2 and (want in have or (len(have) >= 2 and have in want)):
        return 2
    return 1 if want in _norm(item.get("title")) else 0


def search(q, page=1, n=PAGE, channel="", strict=False):
    """關鍵字搜尋；channel（頻道名稱或作者）會一併送給 YouTube 搜尋，並把該頻道的影片排在最前面。
    strict=True 時只保留頻道相符的影片。"""
    q, channel = q.strip(), (channel or "").strip()
    if not q and not channel:
        raise RuntimeError("請輸入關鍵字或頻道名稱")
    key = (q, channel.lower(), bool(strict))
    need = page * n + 1
    with _search_lock:
        cached = _search_cache.get(key, {"items": [], "end": False})
    if len(cached["items"]) < need and not cached["end"]:
        # 指定頻道時多抓一些結果，篩選後才夠排滿頁面
        base = 50   # 第一次就抓 5 頁，頁碼可以直接跳到第 2～5 頁
        want = max(need * (3 if strict else 1), base) if page == 1 else need * (3 if strict else 1) + 20
        terms = q if (not channel or channel.lower() in q.lower()) else (q + " " + channel).strip()
        code, out, err = run_ytdlp(["--flat-playlist", "-J", "--no-warnings",
                                    "ytsearch%d:%s" % (want, terms)])
        if code != 0:
            raise RuntimeError(_clean_err(err) or "搜尋失敗")
        entries = [e for e in (json.loads(out).get("entries") or []) if e and e.get("id")]
        items = [_fmt_entry(e) for e in entries]
        if channel:
            for it in items:
                it["channel_match"] = channel_score(it, channel)
            if strict:
                items = [it for it in items if it["channel_match"] >= 2]
            items.sort(key=lambda it: -min(it["channel_match"], 2))   # 穩定排序：保留 YouTube 原本的相關性順序
        cached = {"items": items, "end": len(entries) < want}
        with _search_lock:
            _search_cache[key] = cached
    start = (page - 1) * n
    items = cached["items"][start:start + n]
    total = len(cached["items"])
    return {"items": items, "page": page, "has_next": total > start + n,
            "pages_known": max(page, -(-total // n)), "more": not cached["end"]}


# ---------------------------------------------------------------- 批次名單 ----
MAX_BATCH_SEARCH = 50
_HEADER_WORDS = {"歌名", "歌曲", "曲名", "名稱", "關鍵字", "song", "title", "name", "keyword",
                 "頻道", "歌手", "作者", "演唱", "channel", "artist", "singer"}
_SPLIT = re.compile(r"\s*[,，、\t]\s*")


def _rows_to_songs(rows):
    """每一列（list of cells）轉成 {q: 歌名, ch: 頻道}；單一格內用「,」「，」分隔歌名與頻道。"""
    songs = []
    for cells in rows:
        cells = [str(c).strip() for c in cells if c is not None and str(c).strip()]
        if not cells:
            continue
        if len(cells) == 1:
            cells = [c for c in _SPLIT.split(cells[0]) if c]
        if not cells:
            continue
        if all(c.lower() in _HEADER_WORDS for c in cells[:2]):
            continue   # 標題列（歌名、頻道…）略過
        songs.append({"q": cells[0], "ch": cells[1] if len(cells) > 1 else ""})
    return songs


def _decode_text(data):
    """Excel 在繁中 Windows 存的 CSV 常是 Big5（cp950）；有 BOM 才當成 UTF-16。"""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "cp950", "big5hkscs", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _xml_text(node, ns):
    return "".join(t.text or "" for t in node.iter(ns + "t"))


def _parse_docx(data):
    import xml.etree.ElementTree as ET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    rows = []
    for el in root.find(W + "body"):           # 依文件順序讀取
        if el.tag == W + "p":                  # 一般段落：每一段 = 一首歌
            rows.append([_xml_text(el, W)])
        elif el.tag == W + "tbl":              # 表格：每一列 = 一首歌，第一格歌名、第二格頻道
            for tr in el.iter(W + "tr"):
                rows.append([" ".join(_xml_text(p, W) for p in tc.iter(W + "p")).strip()
                             for tc in tr.iter(W + "tc")])
    return rows


def _parse_xlsx(data):
    import xml.etree.ElementTree as ET
    S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(S + "si"):
                shared.append(_xml_text(si, S))
        sheets = sorted((n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                        key=lambda n: int(re.findall(r"\d+", n)[-1]))
        rows = []
        for sheet in sheets:
            for row in ET.fromstring(z.read(sheet)).iter(S + "row"):
                cells = {}
                for c in row.iter(S + "c"):
                    col = re.match(r"[A-Z]+", c.get("r", "A")).group(0)
                    t, v = c.get("t"), c.find(S + "v")
                    if t == "s" and v is not None:
                        val = shared[int(v.text)]
                    elif t == "inlineStr":
                        val = _xml_text(c, S)
                    else:
                        val = v.text if v is not None else ""
                    cells[col] = val
                order = sorted(cells, key=lambda k: (len(k), k))
                rows.append([cells[k] for k in order])
    return rows


def parse_song_list(filename, data):
    """解析使用者上傳的 Word / Excel / CSV / 文字檔，回傳最多 50 首 {q, ch}。"""
    ext = os.path.splitext(filename.lower())[1]
    if ext in (".xls", ".doc"):
        raise RuntimeError("不支援舊版 %s 格式，請在 Office 中「另存新檔」為 %s 後再上傳"
                           % (ext, ".xlsx" if ext == ".xls" else ".docx"))
    try:
        if ext == ".docx":
            rows = _parse_docx(data)
        elif ext in (".xlsx", ".xlsm"):
            rows = _parse_xlsx(data)
        elif ext in (".csv", ".tsv"):
            import csv
            text = _decode_text(data)
            rows = list(csv.reader(io.StringIO(text), delimiter="\t" if ext == ".tsv" else ","))
        elif ext in (".txt", ""):
            rows = [[line] for line in _decode_text(data).splitlines()]
        else:
            raise RuntimeError("支援的檔案：Word (.docx)、Excel (.xlsx)、CSV、TXT")
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise RuntimeError("檔案無法讀取，可能已損壞或不是正確的格式（%s）" % e)
    songs = _rows_to_songs(rows)
    return {"songs": songs[:MAX_BATCH_SEARCH], "total": len(songs),
            "truncated": len(songs) > MAX_BATCH_SEARCH}


def _clean_err(text):
    lines = [l for l in text.splitlines() if "ERROR" in l]
    return (lines[-1] if lines else text.strip().splitlines()[-1] if text.strip() else "")[:300]


# ---------------------------------------------------------------- 下載佇列 ----
TASKS = {}
TASK_ORDER = []
_task_lock = threading.Lock()
_wake = threading.Event()
YT_RE = re.compile(r"^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/", re.I)
EVENTS = queue.Queue()


def add_task(url, title="", thumb="", fmt=None):
    tid = uuid.uuid4().hex[:10]
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", url)
    t = {
        "id": tid, "url": url, "title": title or url, "thumb": thumb or (
            "https://i.ytimg.com/vi/%s/mqdefault.jpg" % m.group(1) if m else ""),
        "format": fmt or SETTINGS["format"], "status": "queued", "progress": 0.0,
        "speed": "", "eta": "", "file": "", "error": "", "phase": "", "created": time.time(),
        "_proc": None, "_cancel": False,
    }
    with _task_lock:
        TASKS[tid] = t
        TASK_ORDER.append(tid)
    _wake.set()
    return tid


def public_tasks():
    with _task_lock:
        return [{k: v for k, v in TASKS[i].items() if not k.startswith("_")} for i in TASK_ORDER]


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return "%.1f %s" % (n, unit)
        n /= 1024
    return "%.1f TB" % n


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


# 有歌曲資訊（YouTube Music / 官方音樂影片）時存成「歌手 - 歌名」，否則用原始標題
FILENAME_TEMPLATES = {
    "artist_title": "%(artist&{} - |)s%(track,title).160B.%(ext)s",
    "title": "%(title).180B.%(ext)s",
}
MAX_PLAYLIST = 300


def expand_playlist(url):
    code, out, err = run_ytdlp(["--flat-playlist", "-J", "--no-warnings", "--yes-playlist",
                                "--playlist-items", "1:%d" % MAX_PLAYLIST, url], timeout=180)
    if code != 0:
        raise RuntimeError(_clean_err(err) or "讀取播放清單失敗")
    data = json.loads(out)
    entries = [e for e in (data.get("entries") or []) if e and e.get("id")
               and e.get("title") not in ("[Private video]", "[Deleted video]")]
    if not entries:
        raise RuntimeError("播放清單是空的，或無法讀取（可能是私人清單）")
    return data.get("title") or "播放清單", [_fmt_entry(e) for e in entries]


def build_cmd(t):
    s = SETTINGS
    out_dir = s["download_dir"]
    os.makedirs(out_dir, exist_ok=True)
    cmd = [tool_path("yt-dlp"), "--encoding", "utf-8", "--newline", "--no-playlist",
           "--progress", "--no-mtime", "--embed-metadata", "--no-colors",
           "--ffmpeg-location", tool_path("ffmpeg") or "ffmpeg",
           "--progress-template",
           "download:@@P %(progress.downloaded_bytes)s %(progress.total_bytes)s "
           "%(progress.total_bytes_estimate)s %(progress.speed)s %(progress.eta)s",
           "--print", "before_dl:@@T %(title)s",
           "--print", "after_move:@@F %(filepath)s",
           "-P", out_dir, "-o", FILENAME_TEMPLATES.get(s.get("filename_style"), FILENAME_TEMPLATES["title"])]
    fmt = t["format"]
    if fmt == "mp3":
        aq = s["audio_quality"]
        cmd += ["-f", "bestaudio/best", "-x", "--audio-format", "mp3",
                "--audio-quality", "0" if aq == "best" else aq + "K"]
        if s["embed_thumbnail"]:
            cmd += ["--embed-thumbnail", "--convert-thumbnails", "jpg"]
    else:
        vq = s["video_quality"]
        res = "" if vq == "best" else "res:%s," % vq
        if fmt == "mp4":
            cmd += ["-f", "bv*+ba/b", "-S", res + "vcodec:h264,acodec:m4a",
                    "--merge-output-format", "mp4", "--remux-video", "mp4"]
        else:
            cmd += ["-f", "bv*+ba/b", "-S", res.rstrip(",") or "res",
                    "--merge-output-format", "mkv", "--remux-video", "mkv"]
        if s["embed_thumbnail"]:
            cmd += ["--embed-thumbnail"]
    cmd += ["--", t["url"]]
    return cmd


def _kill(proc):
    if not proc or proc.poll() is not None:
        return
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           creationflags=NO_WINDOW, capture_output=True)
        else:
            os.killpg(proc.pid, 15)
    except Exception:
        proc.kill()


def run_task(t):
    t.update(status="downloading", progress=0, error="", phase="準備中")
    log_tail = []
    try:
        proc = subprocess.Popen(build_cmd(t), **_popen_kwargs())
        t["_proc"] = proc
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            if line.startswith("@@P "):
                parts = line[4:].split()
                done, total, est, speed, eta = (_num(x) for x in (parts + [None] * 5)[:5])
                tot = total or est
                if done is not None and tot:
                    t["progress"] = min(99.0, round(done / tot * 100, 1))
                t["speed"] = _human(speed) + "/s" if speed else ""
                t["eta"] = time.strftime("%M:%S", time.gmtime(eta)) if eta else ""
                t["phase"] = "下載中"
            elif line.startswith("@@T "):
                t["title"] = line[4:]
            elif line.startswith("@@F "):
                t["file"] = line[4:]
            elif re.match(r"\[(ExtractAudio|Merger|EmbedThumbnail|Metadata|VideoConvertor|"
                          r"ThumbnailsConvertor|VideoRemuxer|FixupM3u8|FixupM4a)\]", line):
                t["status"] = "processing"
                t["phase"] = "轉檔中"
            else:
                log_tail = (log_tail + [line])[-15:]
        proc.wait()
        if t["_cancel"]:
            t.update(status="canceled", phase="已取消")
        elif proc.returncode == 0:
            t.update(status="done", progress=100, phase="完成", speed="", eta="")
            EVENTS.put(t["id"])
            notify_native(t["title"])
        else:
            t.update(status="error", phase="失敗",
                     error=_clean_err("\n".join(log_tail)) or "下載失敗 (代碼 %s)" % proc.returncode)
    except Exception as e:  # noqa: BLE001
        t.update(status="error", phase="失敗", error=str(e))
    finally:
        t["_proc"] = None
        _wake.set()


def scheduler():
    while True:
        _wake.wait(1.0)
        _wake.clear()
        if not tools_ready():
            continue
        with _task_lock:
            active = sum(1 for i in TASK_ORDER if TASKS[i]["status"] in ("downloading", "processing"))
            waiting = [TASKS[i] for i in TASK_ORDER if TASKS[i]["status"] == "queued"]
            slots = int(SETTINGS["concurrency"]) - active
            start = waiting[:max(0, slots)]
            for t in start:
                t["status"] = "downloading"
        for t in start:
            threading.Thread(target=run_task, args=(t,), daemon=True).start()


def cancel_task(tid):
    t = TASKS.get(tid)
    if not t:
        return
    if t["status"] == "queued":
        t.update(status="canceled", phase="已取消")
    elif t["status"] in ("downloading", "processing"):
        t["_cancel"] = True
        _kill(t["_proc"])


def retry_task(tid):
    t = TASKS.get(tid)
    if t and t["status"] in ("error", "canceled"):
        t.update(status="queued", progress=0, error="", phase="", _cancel=False)
        _wake.set()


def clear_finished():
    with _task_lock:
        keep = [i for i in TASK_ORDER if TASKS[i]["status"] in ("queued", "downloading", "processing")]
        for i in list(TASKS):
            if i not in keep:
                del TASKS[i]
        TASK_ORDER[:] = keep


# ---------------------------------------------------------------- 系統整合 ----
def notify_native(title):
    if not SETTINGS.get("notify"):
        return
    msg = ("已下載完成：" + title)[:200]
    try:
        if IS_MAC:
            esc = msg.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(["osascript", "-e",
                              'display notification "%s" with title "%s" sound name "Glass"'
                              % (esc, APP_NAME)])
        elif IS_WIN:
            esc = msg.replace("'", "''")
            ps = ("Add-Type -AssemblyName System.Windows.Forms;"
                  "$n=New-Object System.Windows.Forms.NotifyIcon;"
                  "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
                  "$n.ShowBalloonTip(5000,'%s','%s','Info');Start-Sleep 6;$n.Dispose()"
                  % (APP_NAME, esc))
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                             creationflags=NO_WINDOW)
        elif shutil.which("notify-send"):
            subprocess.Popen(["notify-send", APP_NAME, msg])
    except Exception:
        pass


def pick_folder(initial):
    try:
        if IS_MAC:
            p = subprocess.run(["osascript", "-e",
                                'POSIX path of (choose folder with prompt "選擇下載位置")'],
                               capture_output=True, text=True, timeout=600)
            return p.stdout.strip() or None
        if IS_WIN:
            ps = ("Add-Type -AssemblyName System.Windows.Forms;"
                  "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                  "$d.Description='選擇下載位置';$d.SelectedPath='%s';"
                  "$f=New-Object System.Windows.Forms.Form;$f.TopMost=$true;"
                  "if($d.ShowDialog($f) -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  "Write-Output $d.SelectedPath}" % initial.replace("'", "''"))
            p = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                               capture_output=True, timeout=600, creationflags=NO_WINDOW)
            return p.stdout.decode("utf-8", "replace").strip() or None
        if shutil.which("zenity"):
            p = subprocess.run(["zenity", "--file-selection", "--directory",
                                "--filename=" + initial + "/"], capture_output=True, text=True)
            return p.stdout.strip() or None
    except Exception:
        pass
    return None


def open_path(path, reveal=False):
    if reveal and os.path.isfile(path):
        if IS_WIN:
            subprocess.Popen(["explorer", "/select,", path])
            return
        if IS_MAC:
            subprocess.Popen(["open", "-R", path])
            return
        path = os.path.dirname(path)
    if not os.path.exists(path):
        os.makedirs(path, exist_ok=True)
    if IS_WIN:
        os.startfile(path)  # noqa
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------------------------------------------------------------- OCR (Claude) -
OCR_PROMPT = """這是一張使用者拍攝或上傳的圖片，內容通常是歌曲清單、歌單、筆記或螢幕截圖，可能是印刷字或手寫字（含繁體中文、簡體中文、英文、日文、韓文）。

請仔細辨識圖片中的每一首歌曲（或影片名稱），手寫字請依筆畫、上下文與常見歌名／歌手名推斷最可能的正確文字。
- 每首歌輸出一筆：title（歌名）、artist（歌手，看不出來就留空字串）、query（最適合在 YouTube 搜尋的關鍵字，通常是「歌手 歌名」）。
- 忽略與歌曲無關的文字（日期、標題「歌單」、編號、勾選符號等）。
- confidence 為 0~1 的把握度；字跡模糊時降低數值。
- raw_text 放入圖片中你讀到的原始文字（保留換行）。"""

OCR_SCHEMA = {
    "type": "object",
    "properties": {
        "songs": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "artist": {"type": "string"},
                "query": {"type": "string"},
                "confidence": {"type": "number"},
            },
            "required": ["title", "artist", "query", "confidence"],
            "additionalProperties": False,
        }},
        "raw_text": {"type": "string"},
    },
    "required": ["songs", "raw_text"],
    "additionalProperties": False,
}


def ocr_claude(data_url):
    key = SETTINGS.get("api_key") or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("尚未設定 Claude API 金鑰，請到「設定」填入，或改用離線辨識")
    import anthropic  # 延遲載入，加快啟動

    m = re.match(r"data:(image/[\w.+-]+);base64,(.*)$", data_url, re.S)
    if not m:
        raise RuntimeError("圖片格式不正確")
    media, b64 = m.group(1), m.group(2)
    if media not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
        raise RuntimeError("僅支援 JPG / PNG / GIF / WEBP 圖片")
    client = anthropic.Anthropic(api_key=key, timeout=120)
    try:
        resp = client.beta.messages.create(
            model=OCR_MODEL,
            max_tokens=8000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "medium",
                           "format": {"type": "json_schema", "schema": OCR_SCHEMA}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}},
                {"type": "text", "text": OCR_PROMPT},
            ]}],
        )
    except anthropic.AuthenticationError:
        raise RuntimeError("API 金鑰無效，請到「設定」重新輸入")
    except anthropic.PermissionDeniedError:
        raise RuntimeError("此 API 金鑰沒有使用權限")
    except anthropic.RateLimitError:
        raise RuntimeError("請求太頻繁，請稍後再試")
    except anthropic.BadRequestError as e:
        raise RuntimeError("辨識請求被拒絕：" + str(e.message)[:200])
    except anthropic.APIStatusError as e:
        raise RuntimeError("AI 服務暫時無法使用 (%s)，請稍後再試" % e.status_code)
    except anthropic.APIConnectionError:
        raise RuntimeError("無法連線到 AI 服務，請檢查網路")
    if resp.stop_reason == "refusal":
        raise RuntimeError("AI 無法辨識這張圖片，請改用離線辨識")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    data = json.loads(text)
    songs = [s for s in data.get("songs", []) if (s.get("query") or s.get("title", "")).strip()]
    return {"songs": songs, "raw_text": data.get("raw_text", ""), "engine": "claude"}


# ---------------------------------------------------------------- OCR (Gemini) -
# Google Gemini 有免費額度（每分鐘／每日次數有限）。模型名稱常更新，因此自動挑選可用的 Flash 模型。
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/"
_gemini_model = [None]


def _gemini_req(path, key, body=None, timeout=90):
    req = urllib.request.Request(GEMINI_BASE + path, data=json.dumps(body).encode() if body else None,
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        err = RuntimeError(msg or "HTTP %d" % e.code)
        err.code = e.code
        raise err
    except urllib.error.URLError:
        raise RuntimeError("無法連線到 Google Gemini，請檢查網路")


def _gemini_candidates(key):
    """回傳要嘗試的模型清單：先用 flash-latest 別名，再依版本由新到舊列出 Flash 模型。"""
    if _gemini_model[0]:
        return [_gemini_model[0]]
    names = ["gemini-flash-latest"]
    try:
        models = _gemini_req("models?pageSize=200", key, timeout=20).get("models", [])
        found = []
        for m in models:
            n = m.get("name", "").replace("models/", "")
            if ("generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n
                    and not re.search(r"tts|image|audio|live|embed|exp|thinking", n)):
                ver = [int(x) for x in re.findall(r"gemini-(\d+)(?:\.(\d+))?", n)[0] if x] if \
                    re.search(r"gemini-\d", n) else [0]
                found.append((ver, "lite" not in n, "preview" not in n, n))
        found.sort(reverse=True)
        names += [f[3] for f in found if f[3] not in names]
    except RuntimeError as e:
        if getattr(e, "code", 0) in (400, 401, 403):
            raise RuntimeError("Gemini 金鑰無效，請到「設定」重新輸入")
    names += ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    return list(dict.fromkeys(names))[:6]


def _gemini_schema(js):
    """把 JSON Schema 轉成 Gemini responseSchema 格式。"""
    out = {"type": js["type"].upper()}
    if "properties" in js:
        out["properties"] = {k: _gemini_schema(v) for k, v in js["properties"].items()}
        out["required"] = js.get("required", [])
    if "items" in js:
        out["items"] = _gemini_schema(js["items"])
    return out


def ocr_gemini(data_url):
    key = SETTINGS.get("gemini_key") or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("尚未設定 Gemini API 金鑰，請到「設定」填入")
    m = re.match(r"data:(image/[\w.+-]+);base64,(.*)$", data_url, re.S)
    if not m:
        raise RuntimeError("圖片格式不正確")
    body = {
        "contents": [{"role": "user", "parts": [
            {"inline_data": {"mime_type": m.group(1), "data": m.group(2)}},
            {"text": OCR_PROMPT},
        ]}],
        "generationConfig": {"responseMimeType": "application/json",
                             "responseSchema": _gemini_schema(OCR_SCHEMA), "temperature": 0.1},
    }
    last = None
    for model in _gemini_candidates(key):
        try:
            data = _gemini_req("models/%s:generateContent" % model, key, body)
        except RuntimeError as e:
            code = getattr(e, "code", 0)
            if code in (401, 403) or (code == 400 and "API key" in str(e)):
                raise RuntimeError("Gemini 金鑰無效，請到「設定」重新輸入")
            if code in (404, 429, 500, 503):   # 模型不存在／免費額度用完／暫時忙碌 → 換下一個模型
                last = e
                continue
            raise RuntimeError("Gemini 辨識失敗：" + str(e)[:200])
        cands = data.get("candidates") or []
        text = "".join(p.get("text", "") for p in (cands[0].get("content", {}).get("parts", []) if cands else []))
        if not text:
            raise RuntimeError("Gemini 無法辨識這張圖片，請換張照片或改用其他引擎")
        _gemini_model[0] = model
        text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
        res = json.loads(text)
        songs = [x for x in res.get("songs", []) if (x.get("query") or x.get("title", "")).strip()]
        return {"songs": songs, "raw_text": res.get("raw_text", ""), "engine": "gemini:" + model}
    if last is not None and getattr(last, "code", 0) == 429:
        raise RuntimeError("今天的 Gemini 免費額度已用完或太頻繁，請稍後再試，或改用其他引擎")
    raise RuntimeError("找不到可用的 Gemini 模型：" + str(last)[:150])


# ---------------------------------------------------------------- HTTP --------
LAST_SEEN = [time.time()]
SERVER = [None]


class Handler(BaseHTTPRequestHandler):
    server_version = "YTGrabber"

    def log_message(self, *a):
        pass

    def _origin_ok(self):
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        allowed = {"127.0.0.1:%d" % port, "localhost:%d" % port}
        if host not in allowed:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.split("://", 1)[-1] in allowed

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 25 * 1024 * 1024:
            raise ValueError("檔案太大")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if not self._origin_ok():
            return self._send(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        LAST_SEEN[0] = time.time()
        try:
            if u.path in ("/", "/index.html"):
                with open(os.path.join(RES_DIR, "web", "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/ping":
                return self._send(200, {"app": APP_NAME, "version": APP_VERSION})
            if u.path == "/api/state":
                done = []
                while not EVENTS.empty():
                    done.append(EVENTS.get_nowait())
                return self._send(200, {"tasks": public_tasks(), "tools": TOOL_STATE,
                                        "settings": public_settings(), "finished": done,
                                        "version": APP_VERSION})
            if u.path == "/api/search":
                return self._send(200, search(qs.get("q", ""), int(qs.get("page", 1)),
                                              max(1, min(10, int(qs.get("n", PAGE)))),
                                              qs.get("channel", ""), qs.get("strict") == "1"))
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._origin_ok():
            return self._send(403, {"error": "forbidden"})
        LAST_SEEN[0] = time.time()
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._json()
            if path == "/api/download":
                items = body.get("items") or []
                if not items:
                    return self._send(400, {"error": "沒有要下載的項目"})
                if len(items) > MAX_PER_REQUEST:
                    return self._send(400, {"error": "一次最多加入 %d 首" % MAX_PER_REQUEST})
                bad = [i.get("url", "") for i in items if not YT_RE.match(i.get("url", "").strip())]
                if bad:
                    return self._send(400, {"error": "不是有效的 YouTube 網址：" + bad[0][:80]})
                ids = [add_task(i["url"].strip(), i.get("title", ""), i.get("thumb", ""),
                                body.get("format")) for i in items]
                return self._send(200, {"ids": ids})
            if path == "/api/parse-list":
                data = base64.b64decode(body.get("data", ""))
                return self._send(200, parse_song_list(body.get("name", ""), data))
            if path == "/api/playlist":
                url = (body.get("url") or "").strip()
                if not YT_RE.match(url) or "list=" not in url:
                    return self._send(400, {"error": "這不是播放清單網址"})
                title, items = expand_playlist(url)
                if not body.get("confirm"):
                    return self._send(200, {"title": title, "count": len(items)})
                for it in items:
                    add_task(it["url"], it["title"], it["thumb"], body.get("format"))
                return self._send(200, {"title": title, "count": len(items)})
            if path == "/api/settings":
                save_settings(body)
                return self._send(200, public_settings())
            if path == "/api/cancel":
                cancel_task(body.get("id"))
                return self._send(200, {"ok": True})
            if path == "/api/retry":
                retry_task(body.get("id"))
                return self._send(200, {"ok": True})
            if path == "/api/clear":
                clear_finished()
                return self._send(200, {"ok": True})
            if path == "/api/pick-folder":
                p = pick_folder(SETTINGS["download_dir"])
                if p:
                    save_settings({"download_dir": p.rstrip("/\\") or p})
                return self._send(200, {"path": p, "settings": public_settings()})
            if path == "/api/open":
                open_path(body.get("path") or SETTINGS["download_dir"], bool(body.get("reveal")))
                return self._send(200, {"ok": True})
            if path == "/api/ocr":
                fn = ocr_gemini if body.get("engine") == "gemini" else ocr_claude
                return self._send(200, fn(body.get("image", "")))
            if path == "/api/tools/install":
                ensure_tools(force=tuple(body.get("force", [])))
                return self._send(200, {"ok": True})
            if path == "/api/tools/update":
                return self._send(200, {"message": update_ytdlp()})
            if path == "/api/quit":
                self._send(200, {"ok": True})
                threading.Thread(target=_shutdown, daemon=True).start()
                return
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


ON_QUIT = []   # 視窗版會註冊「關閉視窗」


def _shutdown():
    time.sleep(0.3)
    for t in list(TASKS.values()):
        _kill(t.get("_proc"))
    for cb in ON_QUIT:
        try:
            cb()
        except Exception:
            pass
    if SERVER[0]:
        SERVER[0].shutdown()


def has_active_tasks():
    return any(t["status"] in ("queued", "downloading", "processing") for t in TASKS.values())


def idle_watchdog():
    """瀏覽器分頁關閉超過 10 分鐘且沒有下載工作時，自動結束程式。"""
    while True:
        time.sleep(30)
        busy = any(t["status"] in ("queued", "downloading", "processing") for t in TASKS.values())
        if not busy and time.time() - LAST_SEEN[0] > 600:
            _shutdown()
            return


def _existing_instance(port):
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/api/ping" % port)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=1) as r:
            return json.load(r).get("app") == APP_NAME
    except Exception:
        return False


def start_server(watchdog=True):
    """啟動本機伺服器與背景工作；若已有程式在執行則回傳 (None, 既有網址)。"""
    port = DEFAULT_PORT
    if _existing_instance(port):
        return None, "http://127.0.0.1:%d/" % port
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
    SERVER[0] = httpd
    os.makedirs(SETTINGS["download_dir"], exist_ok=True)
    ensure_tools()
    threading.Thread(target=scheduler, daemon=True).start()
    if watchdog:
        threading.Thread(target=idle_watchdog, daemon=True).start()
    return httpd, "http://127.0.0.1:%d/" % port


def main():
    no_browser = "--no-browser" in sys.argv
    httpd, url = start_server()
    if httpd is None:
        webbrowser.open(url)
        return
    print("%s v%s 已啟動：%s" % (APP_NAME, APP_VERSION, url))
    print("資料夾：%s" % DATA_DIR)
    print("關閉瀏覽器分頁後，可按介面右上角「結束程式」，或直接關閉此視窗。")
    if not no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for t in list(TASKS.values()):
            _kill(t.get("_proc"))


if __name__ == "__main__":
    if IS_WIN:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
