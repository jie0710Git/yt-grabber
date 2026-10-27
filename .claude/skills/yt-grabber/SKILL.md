---
name: yt-grabber
description: 搜尋並下載 YouTube 音樂或影片（MP3 / MP4 / MKV），支援用「頻道名稱或作者」提高搜尋精準度、一次下載不限數量（同時下載 1–10 首、其餘排隊）、播放清單、以及從照片（含手寫歌單）辨識歌名。當使用者想找 YouTube 上的歌曲或影片、要把 YouTube 網址存成 MP3 或 MP4、要下載某位歌手或某個頻道的影片、拍了歌單照片想全部下載，或提到「YT 影音下載器」時使用。Search and download YouTube audio/video with channel-aware search, batch downloads, playlists and photo-based song-list OCR.
---

# YT 影音下載器 skill

透過 `scripts/ytg.py` 操作「YT 影音下載器」的搜尋、下載、播放清單與照片辨識功能。它和圖形介面共用同一份程式（專案根目錄的 `app.py`）、同一份設定檔與元件資料夾。

以下用 `YTG` 代表 `python .claude/skills/yt-grabber/scripts/ytg.py`（從專案根目錄執行）。若 skill 被複製到別處而找不到 `app.py`，請設定環境變數 `YTG_HOME` 指向專案資料夾。

## 先決條件

- Python 3.10 以上。照片辨識需要 `pip install -r requirements.txt`；搜尋和下載只用標準函式庫。
- 第一次使用先執行 `YTG setup`。它會自動下載 yt-dlp、ffmpeg、deno 到 `YTGrabber_data/tools/`，約 1–2 分鐘。其他指令遇到缺少的元件也會自動安裝。
- 環境必須能連到 youtube.com。如果搜尋失敗且錯誤訊息是連線被拒絕，請告訴使用者目前的網路環境無法連到 YouTube，不要重複嘗試。

## 標準流程：搜尋 → 讓使用者確認 → 下載

使用者通常只說歌名和歌手。**不要直接下載第一筆結果**：同名歌曲、翻唱、現場版很多，先給使用者看結果再下載。

1. **搜尋時把歌手或頻道放進 `--channel`，不要混在關鍵字裡。** 這樣相符頻道的影片會排在前面，並標示 `✓頻道相符`：
   ```bash
   YTG search "晴天" --channel "周杰倫" --json
   ```
   - 使用者明確說「只要官方頻道」「只要某某頻道的」時，加上 `--strict`，只保留頻道相符的影片。
   - 只知道頻道、不知道歌名時，關鍵字可以留空：`YTG search --channel "某頻道" --strict`。
   - 換頁用 `--page 2`。每頁筆數用 `--n`，預設 10。
2. **整理結果給使用者確認。** 列出編號、標題、頻道、長度，並註明哪些有 `channel_match >= 2`（頻道相符）。請使用者選擇，或確認你建議的那一筆。
3. **下載使用者選定的網址。** 一次可以給任意數量，會依 `--concurrency` 同時下載、其餘排隊：
   ```bash
   YTG download URL1 URL2 --format mp3 --json
   ```
   - `--format`：`mp3`（音樂，預設依設定檔）、`mp4`（影片，相容性最好）、`mkv`。
   - `--out ~/Music`：指定這次的下載資料夾，預設用程式設定的位置。
   - `--quality 1080`：影片畫質。`--audio-quality 320`：MP3 位元率。
   - `--concurrency 3`：同時下載數，1–10。
   - 下載可能要幾分鐘，請給指令足夠的逾時時間（例如 10 分鐘）。進度會印在 stderr。
4. **回報結果。** 列出每個檔案的完整路徑（JSON 的 `file`）。失敗的項目附上 `error`，例如「Sign in to confirm」通常是 yt-dlp 太舊，可以用 `yt-dlp -U` 更新：`YTGrabber_data/tools/yt-dlp -U`。

## 批次搜尋（多首歌、Word / Excel 歌單）

使用者給一份歌單時（貼上多行文字，或提供 .docx / .xlsx / .csv / .txt 檔），用 `batch` 一次搜尋，最多 50 首：

```bash
YTG batch 路徑/歌單.xlsx --json                       # Excel：A 欄歌名、B 欄頻道；或同一格「歌名, 頻道」
YTG batch 路徑/歌單.docx --json                       # Word：每段一首，或表格每列一首
YTG batch --lines "晴天, 周杰倫" "小幸運，田馥甄" --json
```

- 每行的格式是「歌名, 頻道」，「,」或「，」都可以，頻道可以省略。標題列（歌名、頻道）會自動略過。
- 舊版 .xls / .doc 不支援，請使用者另存為 .xlsx / .docx。
- 每首預設回傳 3 筆候選結果（`--n` 可調），`items[0]` 是建議的那一筆。請把清單整理給使用者確認：特別標出找不到結果的、以及第一筆不是頻道相符的項目。確認後把選定的網址一次交給 `download`。

## 照片歌單辨識

使用者給一張歌單照片（印刷或手寫）時：

```bash
YTG ocr 路徑/歌單.jpg --json
```

- 使用 Gemini（免費，需設定金鑰）或 Claude（付費），預設 `auto`：有 Gemini 金鑰就用 Gemini。
- 沒有任何金鑰時會報錯。請告訴使用者到 aistudio.google.com/apikey 免費申請，並用 `YTG settings --set gemini_key=金鑰` 設定。不要要求使用者把金鑰貼在對話裡；請他們自己在終端機執行這行指令，或在圖形介面的「⚙ 設定」填入。
- 結果中每首歌有 `title`、`artist`、`confidence`。對每一首執行 `YTG search "<title>" --channel "<artist>" --n 5 --json`，再把建議結果和 `confidence < 0.7` 的項目整理給使用者確認，確認後一次下載。

## 播放清單

```bash
YTG playlist "https://www.youtube.com/playlist?list=..." --json   # 先看有幾部
```

確認數量後，把 `items[].url` 一次交給 `download`。

## 其他

- `YTG settings`：查看設定。`YTG settings --set format=mp4 concurrency=5 download_dir=/路徑`：修改設定。
- `YTG gui`：開啟圖形介面（瀏覽器版）。
- 檔名預設是「歌手 - 歌名」（有歌曲資訊時），可用 `--filename title` 改回 YouTube 原始標題。

## 注意

- 只協助下載使用者有權使用的內容。如果使用者明顯要大量下載受著作權保護的內容來散布或販售，請提醒他著作權法與 YouTube 服務條款。
- 不要在回覆中重現歌詞全文。
