# chu-gen-v2（重構中）

把 CHUNITHM 的 Best 30 / New 20 成績做成展示影片的工具。原本是 `chu-gen-videob30`（上游
`mai-gen-videob50` 的 fork），現在正在把外殼從 Streamlit 換成 NiceGUI，並把功能抽成可獨立執行的 CLI。

**這份是施工狀態，不是使用說明。目前不能出片。**

## 目前狀態（2026-12-09 波 1 完成）

| 項目 | 狀態 |
|---|---|
| 環境 | 專案內 `tools/`（uv + CPython 3.13.15）＋ `.venv`；`requirements.lock.txt` 鎖 93 個套件；**環境裡沒有 streamlit** |
| 引擎 `core/` | 13 個模組已就位：`paths` `variables` `contracts` `save_state` `save_index` `page_utils` `sheet_constant_sync` `text_render` `card_library` `video_cache` `ffmpeg` `music_meta` `timeline_ops`；零 UI 框架、零 `utils` import |
| 舊引擎 `utils/` | 帶 streamlit 的 13 個模組與已搬進 `core/` 的原檔全部刪除；剩 8 個尚未搬、目前無入口引用 |
| `cli.py` | 已建立：`doctor`、`saves list`、`timeline summary/show/set/move/delete/resize/reorder/split-text` |
| 新外殼 `app.py`、`app_ui/` | ③ 剪輯頁可用：`/edit` 有存檔選擇、多軌時間軸（拖曳改時長／剪開／換位）、監視器、播放器；API 走 `/api/edit/*`、`/api/preview/*`、`/media` |
| 自訂元件 | 時間軸已搬（`web/components/timeline.*`）；播放器先用原生 `<video>`、監視器改用伺服器端合成，富文本未接 |
| 測試 | 162 條：SaveState 52、時間軸契約 38、切分守門 4、預覽 16、媒體 12、時間軸 API 20、播放器 payload 10、預覽 API 10。全部在**沒有 streamlit** 的 `.venv` 上綠 |
| 可執行 | CLI 的 ③ 剪輯資料操作與 `preview`；網頁 ③ 剪輯（需資料根，見下） |

## 動手前

先讀 `docs/HANDOFF_20261208_nicegui.md`（方案、六階段驗收、坑、未決問題）與
`docs/HANDOFF_20261209_wave1.md`（波 1 做了什麼、怎麼驗、下一步）。

舊版（可出片、已凍結只讀）在同層目錄 `chu-gen\`，需要對照舊頁邏輯時去那裡看，不要在裡面改。
資料根由 `global_config.yaml` 的 `DATA_ROOT` 決定（過渡期指到舊倉庫，只讀取用）。

## 常用命令

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe cli.py doctor
.venv\Scripts\python.exe cli.py timeline summary --save latest
.venv\Scripts\python.exe cli.py preview --save latest --section main --index 0
.venv\Scripts\python.exe -m unittest discover tests
```

啟動網頁（開發期資料根：`_data/` 放 `b30_datas` 副本，`videos`、`music_datasets` 用 junction
指到舊倉庫，避免把寫入落進凍結倉庫）：

```powershell
# 一次性準備（_data/ 已在 .gitignore）
New-Item -ItemType Directory _data
Copy-Item -Recurse chu-gen\b30_datas _data\b30_datas
New-Item -ItemType Junction _data\videos -Target chu-gen\videos
New-Item -ItemType Junction _data\music_datasets -Target chu-gen\music_datasets

$env:CHUGEN_DATA_ROOT=(Resolve-Path _data).Path
.venv\Scripts\python.exe app.py     # http://127.0.0.1:8080/edit
```

## 授權

MIT，原始版權 Nickbit & MetallicAllex，見 `LICENSE`。本專案源自
[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)（MIT）。

遊戲曲繪、封面等素材不隨本倉庫分發。
