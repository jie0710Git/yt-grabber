# YT 影音下載器

可攜式、免安裝的 YouTube 音樂／影片下載工具，支援 Windows 與 macOS，介面為繁體中文。

## 功能

| 輸入方式 | 說明 |
|---|---|
| 🔗 貼上網址 | 每行一個網址，數量不限（依「同時下載數」排隊），支援 youtube.com、youtu.be、Shorts、YouTube Music |
| 📷 拍照辨識 | 拍照、上傳、拖曳或 Ctrl/⌘+V 貼上截圖 → 辨識出多首歌 → 可修改文字 → 每首自動搜尋前 5 筆 → 確認或改選 → 一次下載 |
| 🔍 關鍵字搜尋（單首） | 可另外填「頻道名稱或作者」，該頻道的影片會排在前面並標示 ✓ 頻道相符；也可勾選「只顯示這個頻道的影片」。每頁 10 筆，可直接點選第 1、2、3…頁；點縮圖可直接觀看；勾選想要的歌（數量不限，可跨頁勾選）後下載 |
| 📋 關鍵字搜尋（批次） | 一次搜尋最多 50 首：直接貼上清單（一行一首，格式「歌名, 頻道」，「,」或「，」都可以），或匯入 Word（.docx）、Excel（.xlsx）、CSV、TXT。每首列出最佳結果和其他候選，可預覽、改選；結果每頁 10 首，可切換頁碼；確認後一次全部加入下載清單 |

- 輸出格式：**MP3**（128–320 kbps）、**MP4**（優先 H.264，相容性最好）、**MKV**；畫質可選 360p 到 4K
- 一次加入下載清單的數量不限；同時下載數可設定 1–10 首，其餘自動排隊；可以取消、重試、顯示檔案位置
- 下載位置可自訂（「📁 選擇」會開啟系統的資料夾視窗，也可以直接輸入路徑）
- 下載完成會播放提示音、跳出系統通知（Windows 右下角／macOS 通知中心），也會在瀏覽器顯示通知
- 自動嵌入封面圖片與歌曲資訊（可在設定中關閉）

## 兩種版本

| 版本 | 檔名 | 介面 | 特色 |
|---|---|---|---|
| **獨立視窗版** | `YT影音下載器-視窗版.exe`／`YT影音下載器-視窗版.app` | 程式自己的視窗 | 像一般軟體，不用開瀏覽器 |
| **瀏覽器版** | `YT影音下載器.exe`／`YT影音下載器` | 在預設瀏覽器開啟 | 檔案最小，相容性最高 |

兩個版本功能相同，可以共用同一個 `YTGrabber_data` 資料夾（設定和元件）。
- 視窗版在 Windows 使用系統內建的 Edge WebView2。Windows 10/11 通常已內建，若缺少，請到微軟官網安裝「WebView2 Runtime」。
- 視窗版在 Mac 使用系統內建的 WebKit。

## 使用方式

### 方法 A：可攜執行檔（建議）
1. 到 GitHub 專案的 **Releases（最新版）** 頁面，下載符合您電腦的 zip 檔並解壓縮：

   | 您的電腦 | 獨立視窗版 | 瀏覽器版 |
   |---|---|---|
   | Windows 10/11 | `YTGrabber-Window-Windows.zip` | `YTGrabber-Browser-Windows.zip` |
   | Mac（M1 以後的 Apple 晶片） | `YTGrabber-Window-macOS-AppleSilicon.zip` | `YTGrabber-Browser-macOS-AppleSilicon.zip` |
   | Mac（Intel 晶片） | `YTGrabber-Window-macOS-Intel.zip` | `YTGrabber-Browser-macOS-Intel.zip` |

   不確定 Mac 是哪一種？點左上角  →「關於這台 Mac」，「晶片」寫 Apple M 開頭就是 Apple 晶片。
2. 放到任何資料夾（包含隨身碟），按兩下執行。
3. **第一次啟動**時，程式會自動下載三個需要的元件，放在旁邊的 `YTGrabber_data/tools/` 資料夾，約 1–2 分鐘，只需一次：
   - yt-dlp（下載核心）
   - ffmpeg（MP3 轉檔、影片合併）
   - deno（YouTube 解碼器，現在 YouTube 必須要有它）

> **Mac 第一次開啟**：因為程式沒有經過 Apple 簽章，請在 Finder 對檔案按右鍵 →「打開」→「打開」。
> 如果仍無法開啟，請在「終端機」執行一次（路徑請換成實際位置）：
> `xattr -dr com.apple.quarantine ~/Downloads/YT影音下載器-視窗版.app`

> **Windows 出現 SmartScreen 藍色視窗**：按「其他資訊」→「仍要執行」。

### 方法 B：用原始碼執行（需要 Python 3.10 以上版本）
- Windows：按兩下 `啟動-視窗版-Windows.bat`（視窗版）或 `啟動-Windows.bat`（瀏覽器版）
- Mac：按兩下 `啟動-視窗版-Mac.command`（視窗版）或 `啟動-Mac.command`（瀏覽器版）

腳本會自動安裝缺少的 Python 套件。

## 照片辨識（OCR）

| 引擎 | 準確度 | 需求 |
|---|---|---|
| **AI 辨識（Google Gemini）— 免費** | 手寫字、多語言效果好，會自動拆出歌名和歌手 | 在「⚙ 設定」填入免費的 Gemini 金鑰：用 Google 帳號登入 [aistudio.google.com/apikey](https://aistudio.google.com/apikey) →「Create API key」。免費版每分鐘、每天的次數有限，上傳的照片可能被 Google 用來改進服務 |
| **AI 精準辨識（Claude）— 付費** | 手寫字、潦草字、多語言（中、英、日、韓）效果最好；會自動拆出歌名和歌手，並產生最適合搜尋的關鍵字；字跡模糊的項目會標示 ⚠ | 在「⚙ 設定」填入 Claude API 金鑰（到 console.anthropic.com 申請，依用量計費，每張照片大約幾美分） |
| 離線辨識（Tesseract） | 適合清楚的印刷字，手寫字效果較差；會先做灰階、對比強化、放大等前處理 | 免金鑰；第一次使用會下載語言檔 |

**拍照小技巧**：光線充足、正面拍攝、讓文字佔滿畫面、一行寫一首歌。

## Claude Code skill

專案內附一個 Claude Code skill（`.claude/skills/yt-grabber/`），可以直接請 Claude 幫您搜尋、下載，例如：

> 幫我下載周杰倫頻道的「晴天」MP3
> 這張歌單照片裡的歌全部下載成 MP3

**使用方式**
- **在這個專案裡：** 用 Claude Code 開啟這個專案資料夾，skill 會自動載入。
- **在任何地方都能用：**
  1. 把 `.claude/skills/yt-grabber` 整個資料夾複製到 `~/.claude/skills/`。
  2. 設定環境變數 `YTG_HOME` 指向這個專案資料夾。

Skill 背後是一個命令列工具，也可以自己在終端機使用：

```bash
python .claude/skills/yt-grabber/scripts/ytg.py search "晴天" --channel "周杰倫"
python .claude/skills/yt-grabber/scripts/ytg.py download <網址> --format mp3
python .claude/skills/yt-grabber/scripts/ytg.py batch 歌單.xlsx
python .claude/skills/yt-grabber/scripts/ytg.py ocr 歌單.jpg
```

## 自行打包（開發者）

PyInstaller 只能在目標作業系統上打包：

```bash
pip install -r requirements-window.txt pyinstaller
python build.py             # 瀏覽器版
python build.py --window    # 獨立視窗版
```

或者推送到 GitHub 的 main 分支，GitHub Actions 會自動產生 Windows、Mac（Apple 晶片）、Mac（Intel）的兩種版本，並放到 Releases 的「最新版」頁面。

## 常見問題

- **下載失敗、顯示 "Sign in to confirm" 或格式錯誤** → YouTube 改版了，請到「⚙ 設定」按「⟳ 更新下載核心」。
- **要怎麼關閉程式？** → 按右上角「⏻ 結束程式」。關掉瀏覽器分頁 10 分鐘後，如果沒有下載工作，程式也會自動結束。
- **設定存在哪裡？** → 執行檔旁的 `YTGrabber_data/settings.json`，整個資料夾可以直接複製到別台電腦使用。

## 注意事項

請只下載您擁有權利或已取得授權的內容，並遵守著作權法與 YouTube 服務條款。
