# 前端流程改造：實作規格（給協作者讀）

本檔是 2026-12-08「前端流程改造報告」的施工規格。動手前先讀完本檔與
`docs/HANDOFF_20261208_pm.md`。改造只動頁面層，**不動渲染與出片核心**。

## 0. 環境

- 應用根：`D:\chu-gen`（Windows）。**一律用 venv 的 Python**：`D:\chu-gen\venv\Scripts\python.exe`
  （系統 python 沒有依賴）。Streamlit 1.68.0，Python 3.13。
- PowerShell 跑任何會 print 中文的程式前先 `$env:PYTHONIOENCODING='utf-8'`（控制台是 cp950）。
- 專案不是 git 以外的自動化：commit 由 lead 統一處理，**協作者不要 git commit / add**。
- 測試一律用存檔副本，不得寫入真實存檔目錄（`b30_datas/player/2026120*`）。

## 1. 現況事實（已核實，不要重複猜）

存檔目錄 `b30_datas/<user>/<save_id>/` 內：

| 檔案 | 內容 |
| :-- | :-- |
| `save_meta.json` | 來源/區域 sidecar（`{"schema","server","region","region_source","created"}`） |
| `b30_raw.json` | 上傳的原始成績 |
| `b30_config.json` | 定稿曲目清單（50 首，`clip_id`＝`Best_1`/`New_20` 這類），頁面與出片都讀它 |
| `b30_config_youtube.json` / `b30_config_bilibili.json` | 抓片索引（曲目 + `video_info_list` + `video_info_match`），Step 3 實際讀這份 |
| `customization.json` | 樣式/主題（`themes` 欄位） |
| `images/background/{clip_id}.png` | 成績板卡片 |
| `images/versions_manifest.json` | 上次生成用的三服版本組合 |
| `video_configs.json` | 剪輯配置（`intro`/`ending`/`main`） |
| `videos/{username}_Best50.mp4` | 輸出成片 |

素材是全站共用目錄，不在存檔內：`videos/downloads/{曲ID}-{難度}.mp4`（例 `1086-MASTER.mp4`）。

可重複使用的既有函式（不要另寫一套，口徑必須一致）：

- `utils.PathUtils`：`get_data_paths`、`is_artifact_valid`（非空檔案才算有）、`load_config`、
  `save_config`（原子寫）、`DOWNLOADS_DIR`、`get_user_versions`、`read_global_config`。
- `utils.DataUtils`：`video_clip_name(song)`、`describe_video_source(song, dir, cache_index)`、
  `is_video_cached`、`load_video_cache_index`、`search_one_video(dl, song)`、
  `download_one_video(dl, song, dir, high_res, cache_index=None)`、`merge_b50_data`、
  `infer_video_source`、`REVERSE_LEVEL_LABELS`。
- `utils.fetch_settings`：`settings_from_config(G_config)`、`init_downloader(settings)`、
  `render_fetch_settings`、`settings_fingerprint`。
- `utils.ImageUtils`：`generate_single_image(record_detail, custom_data, image_path, version_columns=None, version_levels=None)`、`version_selection_changed(image_dir, versions)`、`save_version_selection(image_dir, versions)`、`positive_constant`。
- `utils.PageUtils`：`load_config`、`build_song_indexes`、`lookup_song_fields`、`record_levels` 等（沿用既有 import 風格 `from utils.PageUtils import *`）。

## 2. 已由 lead 實作的模組（直接 import，不要改）

### `utils/SaveState.py`（已完成，dry-run 可驗）

以檔案事實推導階段，只額外寫一個 sidecar `save_manifest.json`，不改既有格式。

```python
from utils import SaveState as SS

state = SS.derive(save_paths, username=username)   # 純讀，回 dict：
#  state["stage"]        "empty"/"uploaded"/"tuned"/"cards_ready"/"videos_ready"/"edited"/"exported"
#  state["stage_label"]  中文階段名；state["hint"] 一句「還缺什麼」
#  state["details"]      list[str] 具體缺口
#  state["counts"]       {"total","cards_ok","cards_stale","cards_missing","videos_ok","videos_missing","no_source"}
#  state["cards"][clip]  {"status":"ok"/"missing"/"stale", "path","mtime","reason"?}
#  state["videos"][clip] {"status":"ok"/"missing"/"stale"/"no_source", "label","clip_file","source"}
#  state["edit"]/["export"]  {"status","main"/"name","mtime"}
#  state["lists"]        {"cards_missing","cards_stale","videos_missing","no_source"}（clip_id 清單）
#  state["dirty"]        {"cards":[...], "videos":[...]}   要重做的清單

SS.refresh_manifest(save_paths, username=u)                 # 推導後寫回 manifest
SS.record_song_results(save_paths, {clip: {"status":"ok"/"failed"/"pending","reason":...}}, "card"|"video")
SS.begin_run(save_paths, "prepare", total) / SS.update_run(save_paths, done=n) / SS.end_run(save_paths, summary)
SS.is_running(save_paths, state.get("running"))             # 生成中鎖
SS.summary_line(state)                                      # 「卡片就緒｜卡片 50/50｜素材 48/50」
```

CLI：`venv\Scripts\python.exe utils\SaveState.py --all`（dry-run 不寫檔）、加 `--write` 才寫 manifest、`--json` 出完整結構。

### `utils/SaveChips.py`（lead 實作；**19:15 後已改版**）

使用者要求：**存檔切換只存在於「① 存檔」頁**，其他頁面不要再放任何存檔下拉／chips。

```python
SaveChips.restore_session() -> dict | None
# st_app 導航前呼叫：用「上次記住」→「最新一份」把存檔放回 session（不是 UI）
SaveChips.current_save(require=True, with_state=False) -> dict
# 其他頁用：只讀 session，回 {"username","save_id","paths"}；沒有就提示去存檔頁並 st.stop()
SaveChips.remember_last_save(username, save_id)   # 存檔頁按「加載此存檔」時記住
SaveChips.render_state_banner(entry) -> dict | None
# 頁首「目前階段＋還缺什麼」，只顯示不切換（準備頁在用）
```

> 19:25 修正：存檔頁的切換 UI 用回原本的下拉＋「加載此存檔／打開文件夾／刪除存檔」，
> 不再有 chips 或狀態列（使用者要求）；其他頁面只讀目前存檔。
### `utils/ThemeJobs.py`（lead 實作）

```python
ThemeJobs.list_available_themes()                 # themes/ 下可用模板名
ThemeJobs.capabilities_lines(theme)               # 所選模板「會畫什麼／能改什麼／不支援什麼」
ThemeJobs.apply_and_regen(save_paths, theme, *, customize=False, progress_cb=None)
# 套用模板到存檔（舊檔備份 .bak）→ 已生成過就用新模板重畫成績板與評論文字圖
```

### `utils/VersionPicker.py`（lead 實作中，介面固定）

```python
def render_version_picker(save_paths, key_prefix="") -> list | None
# 基準＋對比1＋對比2 三服選擇（沿用 session_state 的 version_ref/cmp1/cmp2），
# 回傳要交給 generate 的 version_columns：模板不是 default/custom_default 或只選一版時回 None。
```

## 3. 待實作

### 3.1 `utils/CardJobs.py`（協作者 A）

把 `st_pages/Generate_Pic_Resources.py` 的 `st_generate_b30_images` 核心抽成無 Streamlit 的可重用層：

```python
def run_card_jobs(save_paths, songs, *, version_columns=None, force=False,
                  threads=8, progress_cb=None) -> list[dict]
# progress_cb(done, total, key, status, reason)；回 [{"key","status":"ok"/"skipped"/"failed","reason"}]
def generate_one(...) -> dict      # 單首（測試與「只重跑失敗項」用）
```

必須保留原行為：已存在且非 0 字節就跳過（`is_artifact_valid`）；`force=True` 全重畫；
`version_selection_changed` 為真時視同 force；有 `version_columns` 時按
`build_song_indexes`＋`lookup_song_fields` 取三服定數（缺就退回 `record_levels`），
無則走原本 `generate_single_image` 單一呼叫；單首失敗不得中斷整批，回 `failed` + 原因。

`Generate_Pic_Resources.py` 端只留 UI：把 `st_generate_b30_images` 改成薄包裝
（進度條、toast、失敗清單、`save_version_selection` 全部照舊），不得改變 Step 2 對外行為。

### 3.2 `utils/PrepareJobs.py`（協作者 A）

影片任務層（無 Streamlit）：

```python
def ensure_download_config(save_paths) -> str
# 依 global_config.yaml 的 DOWNLOADER 選 config_yt/config_bi；不存在就從 b30_config.json 複製，
# 再用 merge_b50_data 併入舊索引（與 st_pages/3_Confirm_Videos.py 現行行為一致）。

def run_video_jobs(save_paths, songs, *, dl_instance, settings,
                   downloads_dir=None, threads=4, progress_cb=None) -> list[dict]
# 逐首：無 video_info_match → search_one_video；仍無 → failed("無搜尋結果")；
# 有則 download_one_video；已 cached（is_video_cached）算 skipped。
# 每首完成即 save_config 回寫抓片索引（並行時用一個 threading.Lock 保護），
# 中斷後可續跑。回 [{"key","status":"ok"/"skipped"/"failed","reason"}]
```

注意：搜尋有平台限流，沿用 `settings['search_wait_time']` 的退避；並行度預設 3～4。
`search_one_video` / `download_one_video` 會就地改 song dict，再把結果寫回索引。

### 3.3 `st_pages/2_Prepare.py`（協作者 A）

新頁「準備（卡片＋素材）」，舊的 Step 2 / Step 3 檔案保留、照舊可用（先並存）。

1. 頁首：`SaveChips.render_save_bar()` → `render_state_banner(entry)`。
2. 區塊①「模板與分數」：顯示主題、首數、版本組合（`VersionPicker`）、
   「改模板」→`st.switch_page("st_pages/Custom_Video_Style.py")`、
   「改 B50 分數」→`st.switch_page("st_pages/Make_Custom_Save.py")`。
3. 區塊②「一鍵產出」：
   - 兩件事同時跑（互不依賴）：卡片（`run_card_jobs`）＋素材（`search_one_video`/`download_one_video`）。
     用兩個背景 `threading.Thread` 各跑一個 `ThreadPoolExecutor`；**Streamlit 控件只能在主執行緒碰**，
     所以 worker 只更新共用計數器，主迴圈 `while` 輪詢並更新 `st.progress` / 狀態列。
   - 按鈕：「一鍵產出（續跑）」、「只重跑失敗項」、勾選「強制重畫全部卡片」。
   - 逐首結果寫回 manifest（`SS.record_song_results`），每 2 秒或每 5 首 `SS.update_run` 心跳。
   - 開始時 `SS.begin_run`、結束 `SS.end_run`；失敗不得吞掉，逐首原因寫進 manifest。
   - 抓片失敗不擋剪輯（報告 §5），頁面要講清楚「可以先剪，缺的匯出時會擋」。
4. 區塊③「問題清單」：缺卡／缺素材／無來源／上次失敗原因（讀 manifest），可按「重跑失敗項」。
5. 底部進階入口：`st.page_link` 到舊的「生成 Best50 图 / 查看数据」與「搜索、检查和下载视频」（人工校對用）。

## 4. 驗收（每項都要實跑，回報命令與結果）

1. `utils/SaveState.py --all` 對三份真實存檔的判定與證據一致（mtime/檔案都要列出來佐證）。
2. `run_card_jobs` 對存檔副本生成 3 首，PNG 與既有同曲 PNG 抽查像素一致（尺寸 + 至少 3 個點）。
3. `2_Prepare.py` 用 Streamlit `AppTest` 實跑：無例外、能顯示階段與計數、按鈕存在。
4. 「中斷後續跑」：卡片生成中斷（只跑 5 首）後再進頁，狀態顯示 5/50，續跑只補剩下的。
5. 「只重跑失敗項」：手動把 manifest 一首標 failed，按鈕只重做那一首。
6. 全部測試用存檔副本，跑完刪除副本；真實存檔 mtime 不變（列出前後 mtime 佐證）。

## 5. 風格與邊界

- 註解用中文、解釋「為什麼這樣寫」（跟 repo 現有風格），不要寫「做了什麼」的廢話。
- 不新增第三方依賴；不改 `requirements.txt`。
- 不動 `video_configs.json` / `images/` 的路徑與格式（MCP 插件依賴它們）。
- 不刪任何既有頁面檔案；`st_app.py` 導航由 lead 改。
- 遇到既有程式碼的坑（例如某欄位缺值會 KeyError），照既有寫法補預設值，不要順手重構。
