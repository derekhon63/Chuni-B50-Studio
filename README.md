# chu-gen-videob30

自動從串流平台搜尋譜面確認影片、生成高自訂成績圖並合成你的 **CHUNITHM（中二節奏）Best 30 + New 20** 展示影片。

---

## 架構總覽

本專案以純 Python 核心引擎搭配**檔案即狀態（File-as-State）**運作，提供本機 Streamlit 與 Antigravity 原生 MCP App 雙入口共用同一份存檔：

```mermaid
flowchart LR
  subgraph UI["雙入口前端層"]
    ST["Streamlit 網頁 (st_pages/)"]
    MCP["Antigravity MCP App (chugen-preview)"]
  end

  subgraph PIPE["核心資料與出片管線"]
    S1["1. 選服與建檔<br/>CN / INT / JP"]
    S2["2. 成績圖生成<br/>mmj / ra16 / default"]
    S3["3. 並行搜片與下載<br/>YouTube / Bilibili"]
    S4["4. 時間軸與評論<br/>Markdown + 片頭尾"]
    S5["5. 雙路渲染拼接<br/>FFmpeg / Quadrants GPU"]
    S1 --> S2 --> S3 --> S4 --> S5
  end

  subgraph STORE["共享狀態層"]
    DB["music_datasets/ (三服曲庫・定數歷史・別名)"]
    SAVE["b30_datas/&lt;user&gt;/&lt;save&gt;/ (b30・video_configs)"]
    MEDIA["videos/downloads/ &amp; assets/"]
  end

  ST -.-> PIPE
  MCP -.-> S4
  PIPE <--> STORE
```

---

## 核心特色

### 1. 三服分流建檔與自動定數同步
- **先選服再建檔**：支援 **國服（CN）**、**國際服（INT）**、**日服（JP）**，將區服基準寫入 `save_meta.json` 並按服別優先序計算單曲 Rating 與 New 20。
- **官網版本 + `chunirec` + Google 定數表直連**（`utils/SheetConstantSync.py`）：
  - 自動偵測日服／國際服官網當前版本，抓取 `chunirec` 日服全曲庫與 Google 定數表 13 個分頁，自動補齊新曲與外服定數。
  - 抓取「定数変動まとめ」分頁與前後版差異產生 `music_datasets/const_history.json`。
  - 內建 `song_aliases.json`（含 NFKC／引號／波浪號／空白歸一化），避免跨來源長曲名重複或漏配。
- **油猴腳本匯出 v5.3**（`external_scripts/chugen_intl_export_v5.user.js`）：支援 CHUNITHM-NET 匯出純原始 JSON（含 **ULTIMA** 詳情與全部曲目遊玩次數抓取、進度預估與中途停止下載）。

### 2. 成績圖排版與視覺修復
- **多主題模板**：內建 `mmj`、`ra16`、`default`、`init` 並支援自訂座標與版面（`st_pages/Custom_Video_Style.py`）。
- **版本歸屬以 `chunirec` 為準**：避免國服跳版造成版本 Logo 錯配，並自動裁切透明留白、依統一容納框置中對齊（有 FC/AJ 標時自動上移避讓）。
- **曲繪自動補全**：`mmj` 模板在落雪 CDN 缺圖（如 `Mate` 新曲）時，自動兜底日／國際服官方 CHUNITHM-NET 圖床轉存 PNG。
- **FC / AJ / AJ CRITICAL 方標**：依 `full_combo` 與滿分 `1010000` 自動繪製 `FULL COMBO`、`ALL JUSTICE`、`AJ CRITICAL` 圓角標記。
- **全字重思源黑體 + 缺字兜底**：`assets/fonts/` 配備思源黑體全字重，遇極少數缺字（如 `χρόνος` 的 `ό`、`✪`）自動逐字切補字型並對齊基線。

### 3. 並行搜片、下載與多方案適配
- **三方案拆分解耦**：支援 `bilibili`、`youtube (pytubefix)`、`youtube (yt-dlp)`，設定欄位依方案分開顯示。
- **搜尋精準度強化**：頻道搜尋自動剔除高頻冗詞（如 `CHUNITHM`／`譜面確認`），並修復短英文帶空格曲名（如 `Ai Nov`）匹配，失敗自動退回全站搜尋。
- **並行搜尋與下載**：Step 3 支援多執行緒並行搜片（邊搜邊落盤）與按檔案去重的多執行緒並行下載（具快取索引執行緒鎖）。

### 4. 時間軸剪輯介面與 Markdown 評論
- **剪輯軟體式時間軸**（`st_pages/4_Edit_Video_Content.py`、`utils/TimelineUtils.py`）：同頁管理 **片頭（Intro）／曲目軌道（Main）／片尾（Ending）**，支援總時長統計、曲目增刪／上下移、插入存檔曲目或自訂曲目。
- **Markdown + 顏色標籤渲染**（`utils/TextRenderer.py`）：支援富文本評論、自動中英日分詞換行、描邊與 Emoji，並可在編輯頁即時渲染預覽。

### 5. CPU / GPU 雙路同步渲染
- **CPU 路徑**（`utils/SegmentUtils.py`）與 **GPU 路徑**（`utils/Quadrants/QuadAccel.py`、`QuadRenderer.py`，支援 Vulkan / CUDA / CPU 回退）層序完全同步：當底圖帶透明視窗（如 `mmj`）時自動啟用 `board_above`，將卡片裝飾壓在譜面影片上方。
- 相容新舊版 FFmpeg（`-fps_mode` 取代已移除的 `-vsync`），支援響度均衡與 `xfade` 島式分段拼接。

### 6. 遠端預覽支援（Antigravity MCP App）
- 搭配獨立插件 `chugen-preview`，可直接透過 Antigravity MCP 遠端中繼預覽存檔狀態、成績圖、實測幀，並編輯時間軸與即時預覽 Markdown 評論渲染效果（無需額外開放本機端口）。

---

## 快速開始

### 環境需求
- **作業系統**：Windows 10 / 11（推薦）
- **Python**：3.10 以上（建議使用獨立 `venv`）
- **FFmpeg / FFprobe**：需已加入 `PATH` 或置於專案目錄
- **Node.js**：僅於打包 MCP App 插件時需要

### 啟動方式
1. **一鍵啟動（Windows）**
   雙擊專案根目錄的 `start.bat`（預設啟動於 `http://localhost:8501`）。
2. **手動從原始碼啟動**
   ```bash
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   streamlit run st_app.py --server.headless=true --server.port=8501
   ```

> **提示**：Streamlit 僅熱載入 `st_pages/`，若修改了 `utils/*.py`，請關閉視窗後重新啟動 `start.bat` 或執行對應服務重啟。

---

## 操作流程

| 步驟 | 頁面 | 說明 |
| :--- | :--- | :--- |
| **Step 0** | `0_homepage.py` | 檢查曲庫同步狀態，可一鍵更新全部或僅更新日／國際服（`chunirec` + 定數表）。 |
| **Step 1** | `1_Setup_Achivments.py` | 先選區服（CN / INT / JP）：國服走水魚／落雪 OAuth；日／國際服使用油猴 v5.3 匯出 JSON 上傳建檔。 |
| **Step 2** | `Generate_Pic_Resources.py` | 預覽與生成成績圖，支援三服定數切換與基準服同步。 |
| **Step 3** | `3_Confirm_Videos.py` | 並行搜尋與人工校對每首曲目的譜面確認影片，設定並行數後一鍵下載。 |
| **Step 4-1 / 4-2** | `4_Edit_Video_Content.py` / `5_Edit_OpEd_Content.py` | 時間軸增刪排序、調整起訖剪輯秒數、撰寫 Markdown 評論並即時預覽、編輯片頭與片尾介紹頁。 |
| **Step 5 / 6** | `6_Compostie_Videos.py` | 一鍵烘焙含評論的完整底圖、選擇 CPU 或 GPU 加速逐段渲染，並最終拼接成片。 |

---

## 評論與片頭尾排版語法

在 Step 4-1 曲目評論與片頭／片尾文字框內可使用以下語法（未包含語法時自動走原版純文字路徑）：

| 語法 | 效果 |
| :--- | :--- |
| `**粗體**`、`*斜體*`、`~~刪除線~~` | 行內文字樣式 |
| `` `高亮標記` `` | 圓角半透明底色高亮膠囊 |
| `# 大標題`、`## 中標題`、`### 小標題` | 依比例放大並加粗的標題行 |
| `- 清單項目`、`> 引用區塊` | 項目符號縮排／左側豎線引用框 |
| `<color:#ff6699>自訂顏色</color>` | 套用十六進位色碼或標準英文顏色名 |
| `[静音]`、`[无底图]` | **僅用於片頭／片尾頁**：靜音該頁 BGM／不疊底圖（純背景影片） |

---

## 專案目錄結構

```text
.
├── st_app.py                      # Streamlit 多頁應用入口
├── start.bat                      # Windows 啟動腳本
├── global_config.yaml             # 全域下載器、片段預設時長與參數
├── st_pages/                      # Streamlit 操作頁面（Step 0 ~ Step 6 與樣式編輯）
├── utils/
│   ├── DataUtils.py               # 建檔清洗、三服分流算分、版本歸屬查詢
│   ├── PageUtils.py               # N20/B30 切分、遊玩次數解析、內聯標記解析
│   ├── SheetConstantSync.py       # 官網版本檢測、chunirec、定數表、變動歷史與別名
│   ├── ImageUtils.py              # 成績圖繪製、官方封繪兜底、文字圖烘焙
│   ├── TextRenderer.py            # 多語言分詞換行、Markdown/色標與 Emoji 渲染
│   ├── TimelineUtils.py           # 時間軸片頭/曲目/片尾資料操作與統計
│   ├── video_crawler.py           # Bilibili / pytubefix / yt-dlp 搜尋與下載器
│   ├── SegmentUtils.py            # CPU (FFmpeg) 單段生成與濾鏡鏈
│   └── Quadrants/                 # GPU (Quadrants Vulkan/CUDA) 合成核心與 I/O
├── external_scripts/              # CHUNITHM-NET 油猴匯出腳本 (v5.3) 與輔助腳本
├── assets/                        # 底圖模板、版本圖標、思源黑體、BGM 與封面快取
├── music_datasets/                # 本機三服曲庫、定數歷史表與曲名別名表
├── b30_datas/                     # 玩家存檔、成績圖與 video_configs.json
└── videos/                        # 下載之譜面確認影片與輸出成片
```

---

## 常見問題

- **修改程式後頁面沒變化？**
  Streamlit 不會熱重載 `utils/` 底下的模組，請重新啟動 `start.bat`。
- **YouTube 下載出現風控或無法取得高畫質流？**
  請切換 `youtube (yt-dlp)` 下載器，或參考 [UseTokenGuide.md](docs/UseTokenGuide.md) 設定 OAuth / PO Token。
- **GPU 加速不可用或自動回退？**
  `QuadAccel.py` 會依序嘗試 `CUDA → Vulkan → CPU`；若缺少獨立顯卡驅動，系統會自動回退並於終端日誌顯示實際後端。

---

## 鳴謝

- [mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)（原始上游專案）
- [chunirec](https://chunirec.net/)（日服全曲庫與版本／封繪資料）
- [水魚查分器](https://www.diving-fish.com/maimaidx/prober/) & [落雪查分器](https://maimai.lxns.net/docs/api/chunithm)（國服查分介面與公共資源）
- [bilibili-api](https://github.com/Nemo2011/bilibili-api) & [yt-dlp](https://github.com/yt-dlp/yt-dlp)
