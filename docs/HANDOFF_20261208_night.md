# chu-gen-videob30 工作交接（2026-12-08 晚）

> 本輪把「前端流程改造報告」落地：進度改由存檔目錄的檔案事實推導，導航從 8 頁收成 5 頁，
> 新增「② 準備」把卡片與抓片合併成一個可續跑的佇列。
> 全程只在頁面層與新增模組動手，渲染／出片核心（SegmentUtils、Quadrants、6 號頁渲染流程）未改。
> 真實存檔未被寫入（所有生成驗證都用存檔副本，跑完刪除；測試前後檔案快照相同）。

---

## 1. 本輪 commits（由舊到新）

| Commit | 摘要 |
| :--- | :--- |
| `cbf8c3e` | 進度改由存檔事實推導、導航收成五頁、全站共用存檔 chips |
| `7c0456f` | 新增準備頁（卡片＋素材一鍵產出）、CardJobs/PrepareJobs、其餘頁接入存檔列 |
| `69a9bf0` | 驗證報告的收尾修正、52 條回歸測試、交接文件 |
| `21a5409` | 存檔切換收斂到存檔頁、準備頁原地換模板＋模板能力表、抽出 ThemeJobs |
| `c682cb8` | 存檔區改回原本的下拉＋三顆按鈕（使用者要求），撤掉 chips／狀態列 |

## 2. 新增模組

### `utils/SaveState.py` — 存檔事實層（地基）
用檔案事實回答「我到哪一階段、哪幾首還缺、哪些已過期」，只額外寫一個 sidecar
`save_manifest.json`，不改任何既有格式。

- 階段：`uploaded → tuned → cards_ready → videos_ready → edited → exported`。
- 判定依據：`b30_raw.json`／`b30_config.json`／`images/background/*.png`／
  `videos/downloads/*.mp4`（全域共用目錄）／`video_configs.json`／`videos/{user}_Best50.mp4`。
- 逐首狀態：卡片 `ok/stale/missing`、素材 `ok/stale/missing/no_source`，素材判定完全委派
  `DataUtils.describe_video_source`（單一口徑，不另寫一套）。
- 過期判定刻意**不**比 `images/versions_manifest.json` 的 mtime：它是整批畫完才寫的 sidecar，
  單張 PNG 落在批次中間，會把正常卡片誤報成過期（實測 144740 誤報 16/50）。版本組合改用
  「manifest 記的版本簽章 vs 目前選的版本」內容比對。
- 剪輯配置過期不比卡片 mtime：重畫卡片（同模板或換模板）不需要重排時間軸，出片前會重烘底圖。
  只有曲目資料或影片素材變新才判 stale。
- `config_outdated`（重上傳 raw 但配置沒重算）會把所有卡片判過期並在「還缺什麼」列出——
  這是舊版完全靜默的情況。
- manifest 的讀-改-寫有 `_MANIFEST_LOCK`：準備頁的卡片與抓片是兩條背景執行緒，沒有鎖時
  逐首狀態與失敗原因會整批被覆蓋（驗證者用 barrier 實測必掉一半）。
- 生成鎖：`begin_run/update_run/end_run` 寫 `run` 欄位（心跳每 2 秒），15 分鐘沒心跳自動失效。
- dry-run CLI（不寫任何檔）：
  `venv\Scripts\python.exe utils\SaveState.py --all`
  加 `--json` 輸出結構化結果（多份存檔時是一個 JSON 陣列）、加 `--write` 才寫 manifest。

### `utils/SaveChips.py` — 全站存檔列
頂部一列 chips（不是下拉），顯示「顯示 N/M 份存檔」與目前階段；選擇寫回 session 並持久化到
`b30_datas/.last_save.json`，重整頁面或換瀏覽器後自動回到上次那份存檔。「重設」回到最新一份
並清除記憶。`render_state_banner()` 給頁首一句「還缺什麼」＋具體缺口。

### `utils/VersionPicker.py` — 三服版本選擇器
從舊 Step 2 抽出的「基準／對比 1／對比 2」選擇器，與 Step 2 共用 `version_ref`／
`version_cmp1`／`version_cmp2` 三個 session 鍵；回傳語義與原本一致（只有模板吃三服面板且
選了 ≥2 版時才回 list，否則 None）。

### `utils/CardJobs.py` — 卡片任務層
`plan_card_jobs()`／`run_card_jobs()`／`generate_one()`，無 Streamlit 依賴。
行為與舊 `st_generate_b30_images` 一致：已存在且非 0 字節就跳過、`force` 全重畫、
`version_selection_changed` 視同 force、三服定數 lookup 缺就退回存檔定數、單首失敗不中斷。
實測：副本重畫 3 首與既有 PNG **整張逐像素相同**（含三服版面色）。

### `utils/PrepareJobs.py` — 抓片任務層
`ensure_download_config()`（依 `DOWNLOADER` 選 `b30_config_youtube/bilibili.json`，
缺檔從 `b30_config.json` 複製再 `merge_b50_data`）、`run_video_jobs()`（逐首：無配源→搜尋、
有配源→下載、已快取→跳過；每首落盤、可續跑；同一輸出檔有 clip lock）。

### `st_pages/2_Prepare.py` — 新的「② 準備」頁
- ① 模板與分數：當前模板、曲目數、版本組合；「改模板」「改 B50 分數」直接切到對應頁。
- ② 一鍵產出：卡片（8 路）與素材（4 路）**兩條背景執行緒同時跑**；worker 只更新共用計數器，
  Streamlit 控件全部由主執行緒輪詢更新；逐首結果寫 manifest、每 2 秒或每 5 首心跳。
  - 「一鍵產出（续跑）」＝只補 dirty（缺卡 ∪ 過期）＋缺素材，已完成的不動。
  - 「只重跑失敗項」＝只做 manifest 裡上次失敗的曲目（卡片／素材各自判斷）。
  - 「強制重畫全部卡片」＝等同舊頁的強制重新生成。
  - 抓片失敗不擋剪輯；頁面註明「可以先剪，匯出時缺素材的曲目會被逐條攔下」。
- ③ 問題清單：缺卡／過期／缺素材／無來源／上次失敗逐條原因，可再重跑。
- 底部進階入口連到舊的生成頁與搜片頁（人工校對用）。

## 3. 其他改動

- `st_app.py`：導航改成五頁（① 存檔／② 準備／③ 剪輯／④ 匯出／⑤ 設定・說明）**永遠可見**，
  不再用 `config_saved`／`save_id`／`data_updated_step1` 隱藏頁面；舊頁面降級到「進階」組保留可用。
  側欄一行顯示上次存檔。
- `st_pages/Generate_Pic_Resources.py`：`st_generate_b30_images` 改成薄包裝呼叫 CardJobs，
  進度條／toast／失敗清單／`save_version_selection` 行為不變（實跑驗證）；頁內原本那份
  ~100 行三服版本選擇器改成呼叫 `utils/VersionPicker.py`（兩頁共用同一組 session 鍵與
  同一套「重整後回到上次生成組合」的還原規則）。
- `st_pages/4_Edit_Video_Content.py`、`6_Compostie_Videos.py`：頁首接入存檔列與階段橫幅；
  準備頁生成中時擋住入口（避免半套圖）。舊的 popover 存檔切換保留。
- `1_Setup_Achivments.py`、`3_Confirm_Videos.py`、`Custom_Video_Style.py`、
  `Make_Custom_Save.py`：頁首接入共用存檔列；1 號頁補曲庫狀態。
- `.gitignore`：`tests/` 改為進版控（SaveState 判定是高風險元件，回歸測試要留）。
- `docs/FRONTEND_REFACTOR_SPEC.md`：施工規格（給協作者與驗收用）。

## 4. 驗證紀錄（全部實跑）

- **真實存檔 dry-run**（`utils\SaveState.py --all`）：
  - `185747`：edited，卡片 50/50、素材 50/50、成片 missing ✅
  - `185742`：tuned，卡片 0/50、無抓片索引 → 50 首 no_source ✅
  - `144740`：edited，卡片 50/50（修正前誤報 16 張過期）、成片 stale（配置 05:03 vs 成片 12-07 19:12，真陽性）✅
- **卡片像素比對**：副本重畫 `Best_1..3` 與既有 PNG 整張逐像素相同（1920×1080）。
- **端到端（存檔副本，AppTest 真點按鈕）**：刪 3 張 PNG → 按「一键产出（续跑）」→ 3 張補回、
  其餘 47 張 mtime 未變、manifest 寫入且 run 旗標清空、逐首 50 條、階段回到「已排好剪輯配置」。
- **版本選擇還原（存檔副本，舊 Step 2）**：重整後（session 空）進 Step 2，版本選擇回到
  `versions_manifest.json` 記的 CN／INT／JP，按「生成成绩图底图」→ 0 張重畫（修正前會整批 50 張）。
- **生成鎖**：手動寫 run 旗標後進剪輯頁 → 出現「準備頁正在生成…」警告並停住。
- **整頁導航**：完整 `st_app.py`（st.navigation）逐頁切換 9 頁全部無例外。
- **單元測試**：`tests/test_savestate.py`（unittest，離線 tempfile，52 條），
  跑法 `venv\Scripts\python.exe -m unittest discover tests -v`；詳見 `docs/VERIFY_SAVESTATE.md`。
- **存檔入口收斂（19:15 之後）**：7 個消費頁在「沒有存檔」時都只提示去存檔頁、無例外；
  有存檔時頁面上已找不到「选择存档／使用此存档」控件；存檔頁只剩原本的下拉＋
  「加載此存檔／打開文件夾／刪除存檔」三顆按鈕（chips 與狀態列已撤）。`last_save`
  指向已刪存檔時自動降級到最新一份。
- **準備頁換模板（存檔副本）**：選 default → 套用 → `customization.json` 的 themes 由 mmj→default，
  屬於 `video_configs.main` 的 50 張成績板全部重畫（OTHER 卡不動），無例外。
- **真實存檔污染檢查**：測試前後 `b30_datas/player` 檔案快照相同、`videos/downloads` 維持 93 個、
  `cache/video_cache_index.json` 已還原。

## 5. 已知限制／待辦

1. **真實網路抓片未實跑**：準備頁的抓片路徑用注入的假下載器驗過邏輯（續跑、逐首落盤、失敗原因），
   真的 B 站／YouTube 搜尋下載要等實機。這條最值得下一輪先試一次（挑一份缺素材的存檔）。
2. **⑤ 設定頁還沒收攏**：下載器設定（目前在舊 Step 3 頁）、樣式庫（在樣式編輯器）尚未搬進設定頁；
   現在設定頁＝曲庫狀態＋更新＋說明。報表 §4 的 P5 只完成「曲庫同步」，其餘留在進階頁。
3. ~~三服版本選擇器重複~~：已收斂成 `utils/VersionPicker.py`，舊 Step 2 與準備頁共用；
   重整後會還原 `versions_manifest.json` 記下的組合（否則只選基準版會被判「版本版面變了」
   而整批重畫 50 張——實測踩過）。
4. **`save_manifest.json` 的失敗原因分兩欄**（`card_reason`／`video_reason`，共用 `reason` 給舊讀法）：
   卡片成功不會再洗掉素材的失敗原因（驗證報告 R11 已修）。
5. **GPU（Quadrants）出片未本輪實測**：本輪沒改渲染路徑，但換模板重畫後的實際出片仍建議跑一次。
6. ~~舊頁的存檔下拉仍在~~：已收斂（見下面第 7 節）——存檔切換只在「① 存檔」頁，其他頁只讀。
7. **高峰／長任務**：50 首卡片約十幾秒、素材視網路；準備頁是同步等待（有進度條），不是可關頁面的
   背景任務（關頁面會中斷，但狀態在 manifest，重進可續跑）。
8. **版本版面變了會整批重畫**：這是既有語義（CardJobs 沿用 `version_selection_changed`），
   準備頁會把「本輪待重畫」與預掃文字講明，不會靜默重畫。

## 7. 使用者回饋修正（2026-12-08 19:15 起）

使用者看了實機畫面後指出兩個方向錯誤，已修：

1. **存檔切換只留在「① 存檔」頁，且用回原本的 UI**
   - 存檔頁：上一輪加在頁首的那一列 chips 是重複入口，已刪；後來一度把 chips 併進
     「b50 存档读取 / 编辑」框，使用者表示「用人家本來的 UI」，因此**已改回原本的
     下拉＋「加載此存檔／打開文件夾／刪除存檔」**，不加 chips、不加狀態列；
     下拉預設停在這份存檔上，按「加載此存檔」會記住選擇（`b30_datas/.last_save.json`）。
   - 其餘頁面（準備、剪輯、匯出、逐首搜片、樣式編輯、編輯 B50、舊 Step 2）：
     存檔下拉／chips／popover **全部移除**，只讀目前存檔；沒有選存檔時顯示
     「請先到『① 存檔』頁選一份」並停住（不再各頁自己判斷）。
   - `st_app.py` 啟動時呼叫 `SaveChips.restore_session()`：重整或換瀏覽器後由
     `b30_datas/.last_save.json` 還原上次存檔；若記住的那份已被刪除，自動落到最新一份。
2. **準備頁可以直接換模板，並顯示該模板能力**
   - ① 區新增模板 chips（mmj／ra16／default／init／自訂），按「套用」即複製模板到存檔、
     已生成的成績板與評論文字圖用新模板重畫（帶 N/M 進度），不用跳頁。
   - 下方顯示所選模板的能力表（會畫什麼／可改什麼／不支援什麼），讀
     `assets/themes/<模板>.json` 的 `capabilities`，與樣式編輯器同一份宣告。
   - 原「改模板」按鈕改成「進階樣式編輯（座標／顏色）」，只有要調座標顏色才進去。
   - 模板邏輯抽成 `utils/ThemeJobs.py`（列表／能力／套用＋重畫），樣式編輯器改成薄包裝，
     兩頁共用一份，不再各寫一套。
3. **途中發生的錯誤**：改到一半時使用者刷新頁面，撞到 `SaveChips.render_save_bar` 已改名
   的 AttributeError（頁面報錯）；同批已修完並用 AppTest 全頁回歸。這條是本輪唯一的
   使用者可見故障，教訓：拆 API 時先留相容別名，或一次改完再讓人刷新。

## 6. 排查

- **想知道某份存檔到哪一階段**：`venv\Scripts\python.exe utils\SaveState.py --save b30_datas\<user>\<save>`。
- **頁首顯示的階段怪怪的**：先看那份存檔的 `save_manifest.json`（`stage`、`details`、`songs`）；
  再對照 `--json` 的 `cards`／`videos` 逐首狀態。
- **一鍵產出後還有「待重畫」**：那些卡片被判過期（比分數／樣式檔舊）或版本組合換了；看問題清單的
  「卡片過期」張數與「版本对比」提示，按「一鍵產出（续跑）」會重畫它們。
- **按鈕被鎖住／說有另一輪在跑**：manifest 的 `run` 欄位還在。正常結束會清空；異常退出等 15 分鐘
  自動失效（心跳判定），或到舊頁確認沒有後台任務。
- **準備頁沒變化**：`utils/*` 改了要重啟 `start.bat`；只改 `st_pages/` 可直接刷新。
