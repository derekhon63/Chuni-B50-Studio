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
- **換模板自動重畫**：在「視頻樣式編輯器」套用／切換預設模板時，若該存檔已經生成過成績板，會用新模板把 `images/background/` 全部重畫，並重烘評論文字圖（沿用上次 Step 2 選的三服版本組合），進度以 `N/M` 顯示；沒生成過就什麼都不動，留給 Step 2 或生成配置時再畫。
- **版本歸屬以 `chunirec` 為準**：避免國服跳版造成版本 Logo 錯配，並自動裁切透明留白、依統一容納框置中對齊（有 FC/AJ 標時自動上移避讓）。
- **曲繪自動補全**：`mmj` 模板在落雪 CDN 缺圖（如 `Mate` 新曲）時，自動兜底日／國際服官方 CHUNITHM-NET 圖床轉存 PNG。
- **FC / AJ / AJ CRITICAL 方標**：依 `full_combo` 與滿分 `1010000` 自動繪製 `FULL COMBO`、`ALL JUSTICE`、`AJ CRITICAL` 圓角標記。
- **全字重思源黑體 + 缺字兜底**：`assets/fonts/` 配備思源黑體全字重，遇極少數缺字（如 `χρόνος` 的 `ό`、`✪`）自動逐字切補字型並對齊基線。

### 3. 並行搜片、下載、來源可視化與本地手元適配
- **三方案拆分解耦**：支援 `bilibili`、`youtube (pytubefix)`、`youtube (yt-dlp)`，設定欄位依方案分開顯示。
- **來源與快取狀態一目了然**：編輯單曲時於頂欄與手動替換區即時標示目前修改對象、下載源平台（`YouTube` / `Bilibili` / `本地手元影片`）、目標檔名與本地快取狀態，下載紀錄同步標記來源。
- **本地手元影片選項**：Step 2 支援直接上傳或指定本機手元錄影（`.mp4` 直接寫入；`.mov` / `.mkv` / `.webm` 自動經 FFmpeg 封裝／轉碼為 `videos/downloads/{曲ID}-{難度}.mp4`）。
- **搜尋精準度強化**：頻道搜尋自動剔除高頻冗詞（如 `CHUNITHM`／`譜面確認`），並修復短英文帶空格曲名（如 `Ai Nov`）匹配，失敗自動退回全站搜尋。
- **並行搜尋與下載**：Step 3 支援多執行緒並行搜片（邊搜邊落盤）與按檔案去重的多執行緒並行下載（具快取索引執行緒鎖）。
- **自動認定只看曲名＋難度標籤**：標題出現曲名與 `BASIC`／`ADVANCED`／`EXPERT`／`MASTER`／`ULTIMA` 即視為同一譜面；標題裡的數值定數只加分、不再攔阻——定數改版後影片標題沒跟著改（例：實際 14.5、標題仍寫 14）也不會被誤判成「待確認」。
- **快速跳轉**：Step 3 頂端曲目選單選了就直接切換（不必再按「跳转」），按「上一个／下一个」時選單文字也同步，不會出現「選單是新曲目、下面還在編輯舊曲目」。

### 4. 仿 PR 三區剪輯工作台、PS 貼圖圖層與富文本樣式編輯器
- **4K／1080P 響應式等高工作室介面**（`st_pages/4_Edit_Video_Content.py`、`utils/NleTimelineComponent.py`、`utils/ProgramMonitorComponent.py`）：
  - **程式監視器（`Program: 合成預覽` / `Source: 原素材`）**：預設即時合成譜面實幀＋成績底圖＋富文本文字（依 `customization.json` 座標），監視器採自適應尺寸上限且與右側檢查器等高對齊，並可切換檢視原素材影片／底圖與使用無框走帶裁剪列（入點 In ～ 出點 Out）。
  - **PS 式前景圖片圖層**：可插入 PNG/JPG/WEBP 圖片（圖層位於文本前方），於 `Program` 視窗直接拖曳移動位置與縮放大小，並於 Step 5/6 自動烘焙進背景圖。
  - **水平多軌時間軸**：支援時間標尺跳轉與指定切點、**`✂️ 剪開片段`**（將 V1 畫面、V2 評論與 A1 音訊一起剪開為連續子片段）、V1 拖放排序／拖拉右緣調時長與 `4–32 px/s` 縮放。
  - **`N20 → N1 → B30 → B1` 倒序排列**：新建配置預設採倒序，時間軸工具列亦提供一鍵 `↕️ N20→B1` 重排（自動保持已拆開子片段緊鄰順序）。
  - **插入過渡影片與 B30 模版卡（`OTHER` 徽章）**：`➕ 素材库` 支援匯入過渡影片（CPU/GPU 全螢幕渲染）與新增 B30 模版卡——自動重用存檔內 `all_records_raw.json`／`b30_raw.json`、支援歌名關鍵字搜尋彈窗（`@st.dialog`）、自動補全三服定數／難度／FC／AJ，產出 `OTHER` 徽章底圖並於背景自動搜片下載（失敗時顯示重試／錯誤提示與日誌）。
- **富文本工具列、樣式編輯器與自動即時預覽**（`utils/TextRenderer.py`、`utils/CommentEditorUI.py`）：支援靠左緊湊格式工具列、單片段字體／字號／顏色／描邊／行距／對齊覆寫（含 5 組預設與「套用到全部曲目」）、多語言分詞換行與輸入即重繪。

### 5. CPU / GPU 雙路同步渲染
- **CPU 路徑**（`utils/SegmentUtils.py`）與 **GPU 路徑**（`utils/Quadrants/QuadAccel.py`、`QuadRenderer.py`，支援 Vulkan / CUDA / CPU 回退）層序完全同步：當底圖帶透明視窗（如 `mmj`）時自動啟用 `board_above`，將卡片裝飾壓在譜面影片上方，且雙路皆支援 `text_segments` 依時間區間動態切換評論底圖。
- 相容新舊版 FFmpeg（`-fps_mode` 取代已移除的 `-vsync`），支援響度均衡與 `xfade` 島式分段拼接。

### 6. 遠端預覽支援（Antigravity MCP App）
- 搭配獨立插件 `chugen-preview`，可直接透過 Antigravity MCP 遠端中繼預覽存檔狀態、成績圖、實測幀，並提供富文本工具列、單片段樣式編輯器與 350ms 防抖自動即時預覽（無需額外開放本機端口）。

### 7. 剪輯工作台（Step 4-1）互動升級
- **一行式富文本工具欄**（`utils/RichTextEditorComponent.py`）：字體下拉、字重菜單（正文 / 粗體 / 標題1-3 + 字號）、顏色菜單（主文字色＋描邊開關／顏色／寬度／行距），外加 B／I／U／S、引用／列表、整段左／中／右對齊。所有控制項固定一行；下拉菜單層級已修正，不會被左側監視器遮住。
- **可播放的 Program 監視器**（`utils/NlePlayerComponent.py`）：靜止時顯示當前片段合成畫面（譜面影片＋成績底圖＋文字＋貼圖）；畫面中央 ▶ 只播本段（入點→出點）；工具列的播放鍵沿整條序列跨片段連續播放（PR 式），跨段時右側檢視器與下方多軌時間軸的播放頭同步跟隨。
- **片段播放條**：監視器下方是「當前片段」的播放條，含播放頭與綠色入點、橙色出點標記；點擊或拖動只跳轉當前片段，不會改動入出點。
- **走帶按鈕**：上一段／播放整條序列／下一段／設入點／設出點；快捷鍵空白＝播放暫停、←／→＝上／下一個片段、I／O＝設入點／出點（在輸入框打字時不攔截）。
- **媒體供應**（`utils/PreviewMedia.py`）：播放器用的影片／底圖由程式內只綁 `127.0.0.1`、帶一次性 token 的只讀媒體服務提供（支援 Range），不佔用 Streamlit 的 `static` 目錄（超過 1GB 會讓整個靜態服務失效）；不複製大檔、不改系統設定。
- **樣式分頁**：預設樣式 chips（白字／粉紫／金色／冰藍／無邊／重設）＋「將此樣式套用到全部曲目」；片頭／片尾的預設樣式也一併在 4-1 提供（4-2 已併入）。

### 8. 背景素材（底圖）統一上傳
- **底圖與 `bg.mp4` 是同一層**：出片時都鋪在成績板下方，差別只在優先序——模板有自己的背景就用它，沒有才退回全片共用的 `assets/BgClips/bg.mp4`。
- **一個上傳框收圖片與影片**（「視頻樣式編輯器 → 背景素材 → 背景视频」）：`.png`／`.jpg` 存成 `assets/images/Base/intro/<模板>/Background.png`（出片時自動快取成可 loop 的 `bg_intro_<模板>.mp4`），`.mp4` 存成同目錄 `Background.mp4`（不轉檔、可以動）。
- **一個模板只保留一種**：換素材時舊的先備份成 `Background_bak.*`，另一種自動讓位；上傳影片會先用 `ffprobe` 驗證，壞檔當場拒收並把原檔放回。「还原背景素材」＝回到上傳前，優先還原模板原圖。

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
| **Step 1** | `1_Setup_Achivments.py` | 先選區服（CN / INT / JP / 其他）：國服走水魚／落雪 OAuth；日／國際服使用油猴 v5.3 匯出 JSON 上傳建檔（同步保留 `all_records_raw.json`）；「其他」沒有查分器，上傳 CSV 或直接貼成績（`曲名或曲ID, 難度, 分數`）建檔。存檔下拉會顯示每份存檔的來源（例：`20261207_144740 (2026 年 12 月 07 日 · CN[水鱼])`）。建檔後若發現有曲目在本地曲庫查不到，會彈窗列出並提供「一鍵修復」。 |
| **Step 2** | `Generate_Pic_Resources.py` | 預覽與生成成績圖，支援三服定數切換與基準服同步。也是新存檔第一次生成成績板、以及選三服對比版本的入口；之後在「視頻樣式編輯器」切換預設模板，會沿用這裡選的版本組合自動重畫已生成的板。 |
| **Step 3** | `3_Confirm_Videos.py` | 並行搜尋與人工校對下載源（YouTube / Bilibili / 本地手元影片），查看快取狀態後一鍵下載。頂端曲目選單選了即切換（免按「跳转」）；自動認定只看曲名＋難度標籤，標題定數過期不會被判成待確認。 |
| **Step 4-1** | `4_Edit_Video_Content.py` | 仿 PR 剪輯工作台：一行式富文本工具欄（字重／標題、顏色＋最近用過、框線、引用、左中右可疊加）、可播放監視器＋走帶＋片段播放條、PS 前景貼圖、`✂️ 剪開片段`、歌名搜尋插 `OTHER` 卡＋背景下載。**片頭／片尾也在這頁編輯**（點時間軸上的片頭／片尾片段，4-2 已併入）。另備「B50 版本」切換（新版／重建前舊版）與素材庫「插入旧卡」。預覽底層會鋪底圖，與出片一致。 |
| **Step 4-2（已停用）** | `5_Edit_OpEd_Content.py` | 已併入 Step 4-1，不再出現在左側導覽；檔案保留備查。 |
| **Step 5 / 6** | `6_Compostie_Videos.py` | 一鍵烘焙含評論的完整底圖、選擇 CPU 或 GPU 加速逐段渲染，並最終拼接成片。 |

---

## 評論與片頭尾排版語法

在 Step 4-1 曲目評論與片頭／片尾文字框內可使用以下語法（未包含語法時自動走原版純文字路徑）：

| 語法 | 效果 |
| :--- | :--- |
| `**粗體**`、`*斜體*`、`<u>底線</u>`、`~~刪除線~~` | 行內文字樣式 |
| `` `高亮標記` `` | 圓角半透明底色高亮膠囊 |
| `# 大標題`、`## 中標題`、`### 小標題` | 依比例放大並加粗的標題行 |
| `- 清單項目`、`> 引用區塊` | 項目符號縮排／左側豎線引用框 |
| `<color:#ff6699>...</color>`、`<bg:#1e293b>...</bg>` | 自訂文字顏色／文字背景底色膠囊 |
| `<size:34>...</size>`、`<stroke:#fde047>...</stroke>`、`<font:字體名>...</font>` | 局部字號（支援 `px` 或 `1.3x`）／局部描邊色／局部字體 |
| `[left]`、`[center]`、`[right]` | 單行段落水平對齊（置於該行開頭） |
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
│   ├── CardLibrary.py             # 舊 B50 小卡庫（card_library.json）與版本快照
│   ├── IntroBackground.py         # 片頭／片尾底圖（Background.png → bg_intro_<theme>.mp4）
│   ├── ImageUtils.py              # 成績圖繪製、官方封繪兜底、文字圖烘焙
│   ├── TextRenderer.py            # 多語言分詞換行、富文本/色標/樣式覆寫與 Emoji 渲染
│   ├── RichTextEditorComponent.py # 一行式所見即所得工具列（字體/字重/顏色/字號/描邊）
│   ├── NlePlayerComponent.py      # Program 監視器播放器（本段／整條序列、播放條、入出點）
│   ├── PreviewMedia.py            # 播放器用的 loopback 媒體服務（支援 Range，不佔 static）
│   ├── TimelineUtils.py           # 時間軸重排/剪開文字/過渡匯入/B30 模版卡建構
│   ├── CommentEditorUI.py         # 富文本快捷工具列、樣式編輯器與快取即時預覽
│   ├── NleTimelineComponent.py    # Streamlit v2 水平多軌時間軸雙向元件
│   ├── ProgramMonitorComponent.py # 16:9 合成程式監視器與 PS 式可拖曳貼圖圖層
│   ├── video_crawler.py           # Bilibili / pytubefix / yt-dlp 搜尋與下載器
│   ├── SegmentUtils.py            # CPU (FFmpeg) 單段生成與濾鏡鏈
│   └── Quadrants/                 # GPU (Quadrants Vulkan/CUDA) 合成核心與 I/O
├── docs/                          # 使用指南與工作交接文件（最新：HANDOFF_20261208_pm.md）
├── external_scripts/              # CHUNITHM-NET 油猴匯出腳本 (v5.3) 與輔助腳本
├── assets/                        # 底圖模板、版本圖標、思源黑體、BGM 與封面快取
├── music_datasets/                # 本機三服曲庫、定數歷史表與曲名別名表
├── b30_datas/                     # 玩家存檔、成績圖與 video_configs.json
└── videos/                        # 下載之譜面確認影片與輸出成片
```

---

## 常見問題

- **畫面上的背景／底圖是哪張？想換怎麼換？**
  每個模板都有一層「底圖」墊在成績板下面，它與全片共用的 `assets/BgClips/bg.mp4` 在出片時是同一層：模板有專屬背景就用它（**mmj** 出廠帶 `assets/images/Base/intro/mmj/Background.png` 舞台圖），沒有才退回 `bg.mp4`。兩種都能在「視頻樣式編輯器」→「背景素材」→「背景视频」替換，同一個上傳框支援圖片（`Background.png`，出片時自動轉成背景影片）與影片（`Background.mp4`，直接播），換過就自動重建快取。
  成績板本身不一定透明：**mmj** 的板中間有透明視頻窗，所以看得到底圖；**default** 等模板的板是不透明整張，底圖只會在「沒有成績板的頁」（片頭／片尾、純背景頁）或板外留白處看到，這是模板設計而非掉圖。每個模板會畫什麼、能改什麼，宣告在各皮膚檔 `assets/themes/<模板>.json` 的 `capabilities`，樣式頁會直接顯示那張表。
- **存檔裡有曲目的曲師／定數是空白？**
  代表建檔當時的曲庫還沒收錄那首歌（或曲名／曲 id 對不上）。建檔成功時會彈窗列出受影響的曲目，按「一鍵修復」會**更新本地曲庫並補充這份存檔缺的曲師、三服定數與算不出來的 rating**。注意：**不會更動 B30／N20 的排序**，原本第幾首還是第幾首（clip_id 與手動加的 PickUp 行也不動）；要按修好的 rating 重新排名，請到 Step 4-1 用「倒序重排」按鈕，或重建一次存檔。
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
