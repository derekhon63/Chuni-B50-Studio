# 波 1 交接：③ 剪輯的 core 地基 + CLI（2026-12-09 00:0x）

> 上一份：`HANDOFF_20261208_nicegui.md`（總方案）。這份只記波 1 做了什麼、怎麼驗、下一步。
> 結論：① 環境零 streamlit、② core 地基與 ③ 時間軸資料操作可跑、③ 94 條測試全綠。

## 1. 這一輪改了什麼

### 環境（專案內，不碰系統 PATH／登錄檔）

- `tools/uv/`（uv 0.13.13，sha256 已驗）＋ `tools/python/cpython-3.13.15-*`（`--no-bin`，不寫 `%USERPROFILE%\.local\bin`）。
- `.venv` 由 uv 建，93 個套件；`requirements.txt` 已移除 streamlit／streamlit_sortables／streamlit_searchbox／flask，加入 `nicegui`（只有 app.py／app_ui 可以用）。
- `requirements.lock.txt`：`uv pip freeze` 產出，交付裝這一份。
- 驗證：`import streamlit` → `find_spec("streamlit") is None`；`quadrants 1.3.3` 在 3.13.15 可 import（LLVM 22.1.0）。

### 刪除（照使用者指示：v2 不留 streamlit）

- 帶 `import streamlit` 的 13 個舊模組（交接檔寫 12，實測 13，多出來的是 `PageUtils`，它寫在 `import shutil, streamlit as st`）：CommentEditorUI、DataUtils、fetch_settings、ImageUtils、NlePlayerComponent、NleTimelineComponent、PageUtils、PathUtils、ProgramMonitorComponent、RichTextEditorComponent、SaveChips、VersionPicker、video_crawler。
- 搬進 core 後刪掉舊原檔：SaveState、Variables、TextRenderer、CardLibrary、SheetConstantSync、TimelineUtils。
- 要對照舊寫法：凍結倉庫 `chu-gen\`（tag `frozen-streamlit-2026-12-08`），只讀。

### core/（13 檔，零 UI 框架、零 utils import）

| 檔 | 來源／內容 |
|---|---|
| `core/paths.py` | PathUtils 去 streamlit；`@st.cache_data` → `functools.lru_cache(路徑+版本)`；新增 `DATA_ROOT` 解析（env `CHUGEN_DATA_ROOT` → `global_config.yaml` 的 `DATA_ROOT` → 專案根）與 `enter_data_root()` |
| `core/variables.py` | Variables 原封；刪掉沒人用的 `asset_paths = {}` 全局字典 |
| `core/contracts.py` | `NotReady`（可回傳也可 raise）、`CoreError(code, message)`、`ProgressFn` |
| `core/save_state.py` | SaveState 原封；import 改 core；`save_paths_for`／`iter_saves` 加顯式 `root`（順手修掉舊 `iter_saves` 收了 root 沒往下傳的 bug） |
| `core/save_index.py` | SaveChips 的資料層（`list_saves`／`entry_for`／`latest_entry`／`load_last_save`／`remember_last_save`／`clear_last_save`）；UI 部分（session、activate、banner）刪掉，之後歸 `app_ui/state.py` |
| `core/page_utils.py` | PageUtils 去 streamlit（原本 0 處真 st 呼叫）；import 改 core；0 處全局可變狀態 |
| `core/sheet_constant_sync.py` | SheetConstantSync 原封（本來就只 import 標準庫） |
| `core/text_render.py` | TextRenderer 原封（本來就零 utils／零 streamlit） |
| `core/card_library.py` | CardLibrary import 改 core.paths |
| `core/video_cache.py` | 從 DataUtils 抽出下載快取索引區塊（`video_clip_name`／`infer_video_source`／`describe_video_source`／`is_video_cached`／`mark_video_cached`…）；讀寫可傳顯式 `index_file` |
| `core/ffmpeg.py` | 從 Quadrants/RenderIO 抽出 `get_ffmpeg_binary`（app_root 改走 `core.paths.APP_ROOT`） |
| `core/music_meta.py` | 從 DataUtils 抽出 `cn_version_titles()`（路徑錨在 `DATA_ROOT`） |
| `core/timeline_ops.py` | TimelineUtils 全搬，import 改 core；新增 `load_video_config`／`save_video_config`／`set_clip_range`；5 個依賴已刪模組的函式改成 `raise NotReady` 樁（後續 P2 遷移） |

### cli.py（命令列入口，不 import UI 框架）

`doctor`（Python 版本／streamlit 必須不存在／nicegui 存在／資料根／b30_datas／music_datasets／ffmpeg／存檔數）、
`saves list`、`timeline summary|show|set|move|delete|resize|reorder|split-text`。
`--save` 接受 `user/saveid`、純 saveid、`latest`；資料根只在命令執行期間 chdir，離開還原。

### tests/

- `tests/test_savestate.py`：52 條，import 改 `core.save_state`／`core.video_cache`。
- `tests/test_timeline_ops.py`：38 條新契約測試（純 dict + tempfile，不碰網路／真實存檔）。
- `tests/test_no_ui_imports.py`：4 條守門（AST 掃 import）：core 與 cli 禁 `streamlit`／`nicegui`／`utils`；全倉任何 .py 禁 import streamlit；requirements 禁 streamlit 依賴。
- `tests/audit_real_saves.py`：手動稽核腳本，import 改 core。

## 2. 怎麼驗（照抄即可）

```powershell
cd D:\chu-gen-v2
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe -m unittest discover tests        # Ran 94 tests … OK
.venv\Scripts\python.exe cli.py doctor                      # exit 0，streamlit_absent=true
.venv\Scripts\python.exe cli.py saves list
.venv\Scripts\python.exe cli.py timeline summary --save player/20261208_193404
# {"intro_count":1,"main_count":49,"ending_count":1,"total_seconds":510}
```

寫入類命令的驗法：把 `b30_datas/<user>/<save>/video_configs.json` 複製到
`_tmp\cli_write_test\b30_datas\<user>\<save>\`，設 `CHUGEN_DATA_ROOT=_tmp\cli_write_test` 再跑
`timeline resize/set/move/delete/split-text/reorder`；不要對資料根（凍結舊倉庫）做寫入。

## 3. 決策與已知限制

1. **過渡期的相對路徑語義不改**：`video_configs.json` 存的是 `videos\downloads\...` 相對路徑，
   所以 cli 進場 `chdir(DATA_ROOT)`；`core.music_meta` 則錨在 `DATA_ROOT`。兩者並存是刻意的，
   P2 統一成顯式 resolver 時一起改。後果：在專案根直接呼叫 `page_utils` 讀曲庫會找不到檔。
2. **`set_clip_range` 只給 duration 時不重推 end**：main 段可能出現 `start/end` 與 `duration` 不一致，
   這是規格選擇（CLI 分開給）。UI 接線時要決定「拖時間軸」以哪一組為準。
3. **5 個 NotReady 樁**：`create_b30_template_clip`、`start_background_clip_download`、`get_background_download_jobs`、`mark_background_download_synced`、`dismiss_background_download_job`（等 P2 把 DataUtils／ImageUtils／video_crawler 的功能搬進來）。
4. **utils/ 剩下 8 個無 streamlit 的模組**（CardJobs、FilterUtils、IntroBackground、OAuthUtils、PrepareJobs、PreviewMedia、SegmentUtils、ThemeJobs）目前沒有入口引用；P2／P4 要用時從凍結倉庫對照搬到 core。
5. `app.py`／`app_ui/`／`web/` 都還沒建；首跑 `start.bat` 還沒寫（P6）。

## 4. 波 2 進度（2026-12-09 00:1x）

- `core/preview.py`：`board_has_transparency`、`bg_frame_rgba`、`extract_video_frame_bytes`、`encode_overlay_layer_data_url`、`base_render_config`、`compose_program_frame`、`load_style_config`；`@st.cache_data` → `lru_cache`（mtime 進鍵）。路徑分流：存檔內路徑走 `core.paths.resolve_data_path`、assets／字體走 `resolve_app_path`。
- `core/media.py`：純邏輯（路徑白名單、Range 解析、1MB 分塊、內容定址快取、token 比對）。
- `app_ui/media_route.py`：`build_media_router(token, data_root, app_root)`，GET/HEAD `/media?t=&p=`，支援 206／416／HEAD，不 import nicegui（可用 TestClient 測）。
- `cli.py preview`：`--save --section --index [--at] [--max-w] [--out]`，實測真實存檔 main[0] 出 960×540 JPEG（107,239 bytes）。
- 測試：122 條全綠（新增 preview 16、media 12）。
- 踩坑：`cli` 進場會 chdir 到資料根，`--out` 的相對路徑若在進場後才算 `abspath` 會寫進資料根（實測一度寫進凍結舊倉庫的 `_tmp`，已清掉並改成「以呼叫者 cwd 為準」）。寫入類命令一律先確認輸出路徑絕對值。

## 5. 波 3 進度（2026-12-09 00:4x）：NiceGUI 外殼與時間軸可用

已完成的檔：

| 檔 | 內容 |
|---|---|
| `core/timeline_payload.py` | 時間軸 payload 純資料（舊 `build_nle_timeline_payload` 逐欄照搬） |
| `web/components/timeline.{html,css,js}` | 舊元件前端資產拆檔；JS 只換橋接層（`export default` → `window.chugenTimeline.mount/update`、`setTriggerValue` → `fetch('/api/edit/event')`、nonce 去重整段刪） |
| `app_ui/edit_api.py` | `EditSession`（UI 輕狀態）＋ `GET /api/edit/state`、`POST /api/edit/event`（單一 dispatch，11 種事件；失敗回 `{ok:false}` 不寫檔） |
| `core/nle_payload.py` | 播放器 payload（舊 NlePlayer 純資料段；`media_url` 由外部注入，core 不認識 URL） |
| `app_ui/preview_api.py` | `GET /api/preview/frame`（JPEG）、`GET /api/player/payload` |
| `app.py` | NiceGUI 入口：token、`/media`、編輯／預覽 API、`/edit` 頁、`/` 導向 |
| `app_ui/state.py`、`app_ui/runners.py` | 媒體 URL 組裝／輕狀態；`JobRunner` 介面（InlineRunner 可用、SubprocessRunner 留 P2） |
| `app_ui/pages/step3_edit.py` | ③ 剪輯頁：存檔選擇、時間軸、監視器、播放器；0.6 秒輪詢同步選取 |

驗證（全部實跑）：

```powershell
# 1) 測試：162 條全綠，解釋器沒有 streamlit
.venv\Scripts\python.exe -m unittest discover tests        # Ran 162 tests ... OK

# 2) CLI 單獨跑（不需要 UI）
.venv\Scripts\python.exe cli.py timeline summary --save latest
.venv\Scripts\python.exe cli.py preview --save latest --section main --index 0

# 3) 起 UI（開發資料根：_data/b30_datas 是副本，videos/music_datasets 是指向舊倉庫的 junction）
$env:CHUGEN_DATA_ROOT='D:\chu-gen-v2\_data'
.venv\Scripts\python.exe app.py            # http://127.0.0.1:8080/edit

# 4) 真實瀏覽器（系統 Python 的 playwright + 本機 chromium）
python _tmp\browser_smoke.py
```

瀏覽器實測輸出（2026-12-09 00:5x）：頁面 51 個 V1/V2 片段與 51 個 trim 把手都渲染；
監視器 img 960×540 來自 `/api/preview/frame`；把 main[0] 右緣拖 48px → `POST /api/edit/event`
回 `{ok:true, duration:10}`，畫面即時更新；**重新整理頁面後仍是 10 秒**（存檔一致）；console 0 error。
截圖：`_tmp/ui_edit_page.png`。

HTTP 層面另驗過：`/media` Range 回 206（`bytes 0-1023/80074852`）、未知事件回 `{ok:false}` 不 crash、
resize 後檔案真的落盤。

還沒做（刻意留到下一波）：
1. **監視器／播放器／富文本的完整互動元件**：監視器改成伺服器端合成（同一份 `core/preview`），播放器先用原生 `<video>`（無舊版的自訂圖層疊加）。富文本編輯器未接。
2. `app_ui/components.py` 不需要了：時間軸 JS 由頁面注入、事件走 HTTP，沒有額外橋接層。
3. 時間軸只支援單一實例（CSS 用 `#nle-shell` 隔離），與舊版一致。
4. 存檔切換靠頁面 select（`EditSession.select_save`），沒有獨立 HTTP 端點。
5. `core.media.prune_cache()` 目前沒有定期呼叫（生成物只增不減，功能不受影響）。

## 7. 波次① 收口 ＋ 階段② 接入 CLI（2026-12-09 01:3x）

### 清理（使用者四條審計漏洞）

- `utils/` 目錄已整個消失（最後的 `SegmentUtils.py` 搬成 `core/render_cpu.py`，26 處 import 改 core.*）。
- `_tmp/legacy_src/` 已刪；`tests/test_no_ui_imports.py` 的 `SKIP_DIRS` 取消 `_tmp` 豁免。
- C2／C3 各自單獨 commit（`4d1c524`／`37cb49c`），沒有混波。
- `core/render_gpu/` 收口：`QuadRenderer` 等對 `core.render_cpu` 的延遲 import 已可解析；
  `tests/test_render_package.py` 用「乾淨子進程逐一 import」釘住，不留導入必崩的碼。
- 重複小函式合併到 `core/image_common.py`：`save_png_atomic`、`file_stamp_ns`／`file_stamp_unix`
  （兩種格式刻意分開，避免快取／render_manifest 失效）、`board_has_transparency`、`rgb_to_hex`。
- 順手修：`core/crawler.load_credential` 損壞憑證刪不掉（Windows 檔案鎖）；`core/oauth_utils` 令牌目錄
  從 cwd 相對改成 `APP_ROOT/cred_datas`；OAuth 登入流程（瀏覽器跳轉／callback server）移出 core。
- 全量測試：330 條綠。

### 階段②（② 準備）接入 CLI

- `core/prepare_ops.py`：`load_songs`／`plan`／`run_cards`／`run_videos`／`prepare_all`；
  進度寫 `save_manifest.run`，`end_run` 後摘要進 `last_run`；失敗先收尾再拋。
- `cli.py prepare plan|cards|videos|all`：`--save`／`--limit`／`--force`／`--dry-run`；
  進度印 stderr、結果 JSON 印 stdout。
- 實測（`CHUGEN_DATA_ROOT=_data` 的真實存檔副本）：
  `prepare plan --save latest` → 49 首、stage=edited、cards to_generate=49；
  `prepare cards --limit 2 --force` → 真的出圖（`Best_1.png`/`Best_2.png` 500KB+），
  manifest `last_run={kind:cards,total:2,ok:2}`；凍結舊倉庫的檔案 mtime 未變。
- 全量測試：339 條綠。

### 還沒做

1. ④ 匯出：`core/export_ops.py`（render_cpu／render_gpu 編排）＋ `cli.py export`。
2. ① 存檔：`core/save_ops.py`（建存檔／讀 CSV／寫 b30_config）＋ `cli.py save`。
3. ⑤ 設定：`core/settings_ops.py`（抓取設定、版本選擇、主題）＋ `cli.py settings`。
4. NiceGUI 前端皮：導覽、①存檔頁、②準備頁、④匯出頁、⑤設定頁（等 core 全接完才動）。
5. `app_ui/` 結構紅線（禁檔案 I/O／業務迴圈、回呼 ≤30 行）尚未加守門測試。

## 6. 下一步

- `core/preview.py`：把 ProgramMonitor 的 `compose_program_frame`／`bg_frame_rgba` 與 NlePlayer 的 payload 純資料段搬成 core，加 `cli.py timeline preview` 出一張 PNG。
- `core/media.py`＋`app_ui/media_route.py`：FastAPI Range 路由取代 PreviewMedia 的第二端口。
- 測試：`tests/test_preview.py`、`tests/test_media_range.py`。
- 之後才是波 3（NiceGUI 頁面與四個元件）。
