# 清理 utils/ ＋ P2（② 準備）核心代碼 LIST（審計用）

> 2026-12-09 00:5x。這份是「動手前的清單」，不是完成紀錄。供其他對話逐項審計。
> 現況：`core/` 18 個模組（③ 剪輯已可用，162 條測試綠）；`utils/` 剩 14 個檔（8 個主模組＋
> `Quadrants/` 6 個），目前沒有任何入口 import，屬死代碼。
> 目標：① 把 `utils/` 清空（該搬的搬、`PreviewMedia` 刪）、② 做 P2（② 準備頁：卡片／素材一鍵
> 產出、逐首狀態、問題清單、續跑）。

---

## 0. 兩個原則

1. **一個檔案只能有一個 owner**；介面先定（這份清單就是介面），實作後填，不准改簽名。
2. 每波結束：`python -m unittest discover tests` 全綠 ＋ 一個 commit。波與波之間測試紅代表上一波沒做完。

---

## 1. 清理波 C1：純搬與刪除（無新功能）

| utils 來源 | core 目標 | 行數 | 真 st 呼叫 | 依賴（搬後） | 備註 |
|---|---|---|---|---|---|
| `FilterUtils.py` | `core/filter_utils.py` | 582 | 0 | 無 | 純搬，零改動 |
| `OAuthUtils.py` | `core/oauth_utils.py` | 626 | 0（1 處只是 docstring 提到 `st.link_button`，改字） | 無 | 純搬 |
| `IntroBackground.py` | `core/intro_background.py` | 248 | 0 | `core.paths`／`core.variables`／`core.render_gpu` | Quadrants 依賴等 C3；C1 先把 `_ffmpeg_binary` 改走 `core.ffmpeg` |
| `ThemeJobs.py` | `core/theme_jobs.py` | 217 | 0 | `DataUtils`／`ImageUtils`／`PageUtils`／`Paths`／`Variables` | C2 完成前不可 import，先搬 |
| `CardJobs.py` | `core/card_jobs.py` | 228 | 0 | 同上 | 同上 |
| `PrepareJobs.py` | `core/prepare_jobs.py` | 264 | 0 | `DataUtils`／`PathUtils` | 同上 |
| `PreviewMedia.py` | **刪除** | 214 | 0 | — | 全倉 0 個 callers（只有註解提到）；功能由 `core/media.py` ＋ `/media` 路由取代 |
| `utils/` 目錄 | 搬完後刪除 | — | — | — | 之後所有 import 只走 `core.*` |

驗收：`utils/` 不存在；`core/*` 仍不 import utils；測試 162 綠；`python -c "import core.filter_utils, core.oauth_utils"` 通過。

---

## 2. 清理波 C2：P2 取數／素材（從凍結倉庫 `chu-gen\` 搬進來並拔 st）

來源是已刪的 Streamlit 模組，原件在凍結倉庫（`utils/`），搬遷時**不搬 UI 段**。

| 凍結倉庫來源 | core 目標 | 行數 | 待拔 st | 依賴 | 切分決定 |
|---|---|---|---|---|---|
| `DataUtils.py` | `core/data_utils.py` | 2701 | 11 | Filter／OAuth／Page／Path／Sheet／Timeline／Variables／crawler | 整檔搬；曲庫取數那半（`music_library_status`、`fetch_*_music_data`、`start_music_data_update` 等 30 餘函式）第一版留在同檔，P2 後可再拆 `core/music_data.py` |
| `ImageUtils.py` | `core/image_utils.py` | 2018 | 13 | DataUtils／PageUtils／PathUtils／TextRenderer／Variables | 整檔搬（卡片／成績板生成） |
| `video_crawler.py` | `core/crawler.py` | 1980 | 21 | PageUtils／PathUtils／Quadrants | `streamlit_login_bilibili` 不搬（UI 段），登入流程改由 app_ui 用 `core.oauth_utils` |
| `fetch_settings.py` | `core/fetch_settings.py` | 356 | 82 | PathUtils／video_crawler | 只留純邏輯：`settings_from_config`、`settings_fingerprint`、`apply_fetch_settings`、`init_downloader`、`credential_state`；`bilibili_login_dialog`／`render_fetch_settings` 進 `app_ui/`（P5） |
| `VersionPicker.py` | `core/version_picker.py` | 177 | 28 | DataUtils／ImageUtils／PageUtils／Variables | 只留 `load_song_indexes`、`version_coverage`、`selected_versions`、`selection_token`、`selected_versions_for`、`read_region`；`render_version_picker` 進 `app_ui/`（P5） |

拔 st 規則沿用交接檔 D6：
- 未就緒 → `return NotReady(reason)` 或 `(None, reason)`；
- 真錯誤 → `raise CoreError(code, 人話)`；
- `st.warning/error/success` → 回傳結果帶 `warnings`／`errors` 欄位或 `on_progress` 日誌，不印 UI；
- `st.session_state` → 顯式參數或呼叫端保存；`st.rerun` → 刪；
- 不改函式簽名（除了把 session 狀態改成參數）。

驗收：`core/data_utils`、`core/image_utils`、`core/crawler`、`core/fetch_settings`、`core/version_picker` 都能在無 streamlit 的解釋器 import；`test_savestate` 那條 import 鏈（save_state → video_cache → data_utils）仍綠。

---

## 3. 清理波 C3：P4 渲染先搬不接線

| utils 來源 | core 目標 | 行數 | 依賴 | 備註 |
|---|---|---|---|---|
| `SegmentUtils.py` | `core/render_cpu.py` | 1884 | DataUtils／ImageUtils／IntroBackground／PageUtils／PathUtils／Quadrants／Variables | 真 st 呼叫 0（`st_mtime`／`st_size` 是變數名誤判） |
| `Quadrants/__init__.py`、`QuadAccel.py`、`QuadRenderer.py`、`RenderIO.py`、`IslandConcat.py`、`SafeRender.py` | `core/render_gpu/`（同名結構） | 4357 | 內部 import 改 `core.*`（`utils.Variables` → `core.variables`） | `RenderIO.get_ffmpeg_binary` 已被 `core/ffmpeg.py` 取代，搬過去時改 re-export，不留兩份 |

驗收：`core/render_cpu` 與 `core/render_gpu.*` 可 import（`quadrants` 套件在 3.13.15 已實測可用）；不接任何 UI／cli 路由。

---

## 4. P2 檔案清單（② 準備頁）

### 4.1 core

| 檔 | 內容 |
|---|---|
| `core/prepare_ops.py`（新） | 編排層：`plan(save_paths) -> dict`（逐首要做的卡片／素材清單、缺少項）、`run_cards(save_paths, on_progress=None) -> dict`、`run_videos(save_paths, on_progress=None) -> dict`、`prepare_all(save_paths, on_progress=None) -> dict`、`missing_report(save_paths) -> dict`。進度寫 `save_manifest.json` 的 `run` 欄位（`begin_run/update_run/end_run`），不靠記憶體 |
| `core/card_jobs.py` | C1 搬入；`run_card_jobs` 等 |
| `core/prepare_jobs.py` | C1 搬入；逐首下載 jobs |
| `core/theme_jobs.py` | C1 搬入；換主題與重生成 |
| `core/data_utils.py`／`image_utils.py`／`crawler.py`／`fetch_settings.py`／`version_picker.py` | C2 搬入 |

### 4.2 cli（每項功能都要能命令列單獨跑）

```
cli.py prepare plan     --save latest                 # 印逐首待辦與缺少項（唯讀）
cli.py prepare run      --save latest [--what cards|videos|all] [--limit N] [--dry-run]
cli.py prepare report   --save latest                 # 逐首狀態／失敗原因
```
輸出 JSON＋人類可讀摘要；進度寫 manifest；中斷後重跑同一命令要能續跑（已完成的略過）。

### 4.3 app_ui

| 檔 | 內容 |
|---|---|
| `app_ui/prepare_api.py`（新，不 import nicegui） | `GET /api/prepare/state`（逐首狀態＋清單）、`POST /api/prepare/start`、`POST /api/prepare/cancel`、`GET /api/prepare/report` |
| `app_ui/pages/step2_prepare.py`（新） | ② 準備頁：卡片／素材一鍵產出、逐首狀態表、問題清單、續跑按鈕；進度用 `ui.timer` 讀 manifest |
| `app.py` | 註冊 `build_prepare_router(session)` 與 `/prepare` 頁；導覽列加 ①②③④ 入口 |

### 4.4 tests

| 檔 | 內容 |
|---|---|
| `tests/test_data_utils_contract.py` | 成績配置產生／合併的契約（純 dict，tempfile） |
| `tests/test_crawler_contract.py` | 下載器工廠、關鍵字回退、憑證讀寫（不連網） |
| `tests/test_prepare_ops.py` | 假存檔跑 `plan`／`run_cards`（用假 renderer 注入）→ manifest run 欄位正確、中斷後續跑只做剩下的 |
| `tests/test_prepare_api.py` | TestClient：state／start／cancel／report 的 200 與 no-ready 行為 |
| 既有 | 162 條全綠，`test_no_ui_imports` 掃 core 與 cli 照舊 |

### 4.5 P2 驗收

1. `cli.py prepare plan --save latest` 印出與舊版 ② 頁一致的逐首清單（人工比對一份真實存檔）。
2. `cli.py prepare run --what cards` 對 `_data` 存檔產出卡片；中斷再跑只補缺的。
3. 網頁 `/prepare` 按一鍵產出 → 進度條走 → 逐首狀態與 manifest 一致；切到 ③ 剪輯頁看得到新卡片。
4. 把 `app_ui/` 整個改名，`cli.py prepare` 仍跑得完（功能不黏 UI）。
5. 測試全綠（預估 162 → 200+）。

---

## 5. 執行順序與並行

| 波 | 內容 | 並行 agent | 產出 |
|---|---|---|---|
| C1 | 純搬＋刪 PreviewMedia | 1 個 | utils 只剩 C2/C3 來源 |
| C2 | 取數／素材搬遷＋拔 st | 3 個（DataUtils／ImageUtils／crawler+settings+version） | core 可 import 的完整資料層 |
| C3 | 渲染搬進 `core/render_gpu/`＋`render_cpu` | 2 個（Quadrants 內部／SegmentUtils 與依賴） | utils 目錄消失 |
| P2 | `prepare_ops`＋cli＋api＋頁面＋測試 | 2 個（core+cli／api+頁面），主 agent 整合 | ② 準備頁可用 |

每波獨立 commit；C3 完成後打 tag `p2-core-clean`，P2 完成後打 `p2-prepare-done`。

## 6. 風險與回滾

- `PreviewMedia` 刪除前已確認 0 caller（`rg` 只命中註解）；回滾靠 git。
- C2 搬入的模組在 P2 前不會被任何入口 import，壞了不會影響 ③ 剪輯頁。
- `quadrants` 原生庫在 3.13.15 已實測可 import（交接檔 §12），C3 只需驗 import／冒煙，不跑渲染。
- 每波都先跑 `test_no_ui_imports` + 全量測試；紅燈就不往下波。
