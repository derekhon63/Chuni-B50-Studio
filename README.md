# Chuni B50 Studio

把 CHUNITHM 的 Best 30 / New 20 成績做成展示影片的工具。原本是 `chu-gen-videob30`（上游
`mai-gen-videob50` 的 fork），現在正把外殼從 Streamlit 換成 NiceGUI，並把功能抽成可獨立執行的 CLI。

**施工狀態：功能核心（core）與 CLI 已完成；NiceGUI 五頁（① 存檔／② 準備／③ 剪輯／④ 匯出／⑤ 設定）與左側導覽已接上，UI 與 CLI 都能走完整流程。**

## 目前狀態（2026-12-09）

| 項目 | 狀態 |
|---|---|
| 架構 | `core/`（純 Python，零 UI 框架）＋ `cli.py`（功能入口）＋ `ui_nicegui/`（NiceGUI 工作台）＋ `web/components/`（前端資產） |
| 舊引擎 `utils/` | 已整個刪除；所有邏輯都搬進 `core/`，要對照舊寫法看凍結倉庫 `chu-gen\` |
| 核心功能 | ①存檔 ②準備 ④匯出 ⑤設定 的業務都在 `core/*_ops.py`，CLI 各有子命令 |
| UI | `app.py` ＋ `ui_nicegui/` 五頁（`/save` `/prepare` `/edit` `/export` `/settings`）與左側流程列 |
| 渲染 | CPU 的 ffmpeg 管線（GPU 後端已移除）；影格、編碼、拼接都走 `core/ffmpeg.py` 與 `core/render_cpu.py` |
| 測試 | 471 條全綠：`python -m unittest discover tests` |
| 環境 | 專案內 uv＋CPython 3.13.15，**沒有 streamlit**；`requirements.lock.txt` 為交付鎖檔 |

## 快速開始

最省事：雙擊專案根目錄的 `start.bat`。它會用 `.venv` 的 Python 起服務、自動開瀏覽器到
`/save`、優先用 `_data` 開發副本；關掉那個黑窗就等於關掉程式。下面 1–3 是它背後做的事。

### 1. 環境（已建好可跳過）

專案內的 `tools/uv`、`tools/python`、`.venv` 都不入版控。重建方式：

```powershell
# uv（固定版本，驗 sha256）與 Python 3.13.15 都落在專案內，不碰系統 PATH
# 依序：tools\uv\uv.exe python install 3.13.15 --install-dir tools\python --no-bin
#       tools\uv\uv.exe venv .venv --python tools\python\cpython-3.13.15-*
#       tools\uv\uv.exe pip install --python .venv\Scripts\python.exe -r requirements.lock.txt
```

### 2. 資料根

所有存檔、影片、曲庫都從 `global_config.yaml` 的 `DATA_ROOT` 解析。過渡期指到同層凍結倉庫
（只讀）；要寫入（建存檔、產卡片）就用本機副本：

```powershell
# 一次性：建一個可寫的資料根，大檔用 junction 指回舊倉庫
New-Item -ItemType Directory _data
Copy-Item -Recurse chu-gen\b30_datas _data\b30_datas
New-Item -ItemType Junction _data\videos -Target chu-gen\videos
New-Item -ItemType Junction _data\music_datasets -Target chu-gen\music_datasets

$env:CHUGEN_DATA_ROOT=(Resolve-Path _data).Path    # 每個新終端都要設
```

`_data/` 已進 `.gitignore`。

### 3. 命令列（不需要 UI）

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe cli.py doctor
.venv\Scripts\python.exe cli.py saves list

# ⑤ 設定
.venv\Scripts\python.exe cli.py settings show
.venv\Scripts\python.exe cli.py settings themes
.venv\Scripts\python.exe cli.py settings versions show --save latest
.venv\Scripts\python.exe cli.py settings videos list --save latest --missing-only

# ① 存檔：貼 CSV 或猴子 JSON 建一份新存檔
.venv\Scripts\python.exe cli.py save sources
.venv\Scripts\python.exe cli.py save create --user player --source monkey --file all_records_raw.json

# ② 準備：卡片與素材
.venv\Scripts\python.exe cli.py prepare plan --save latest
.venv\Scripts\python.exe cli.py prepare cards --save latest --limit 2

# ③ 剪輯：時間軸資料操作與監視器預覽
.venv\Scripts\python.exe cli.py timeline summary --save latest
.venv\Scripts\python.exe cli.py timeline set --save latest --section main --index 0 --start 3 --end 12
.venv\Scripts\python.exe cli.py preview --save latest --section main --index 0 --out _tmp\frame.jpg

# ④ 匯出：烘焙→渲染→拼接
.venv\Scripts\python.exe cli.py export plan --save latest
.venv\Scripts\python.exe cli.py export all  --save latest
```

### 4. 網頁（五頁工作台）

```powershell
$env:CHUGEN_DATA_ROOT=(Resolve-Path _data).Path
.venv\Scripts\python.exe app.py        # http://127.0.0.1:8080/save
```

左側流程列（帶現況徽章）＋底部活動列，五頁共用同一個外殼：

- **① 存檔**：左邊讀檔管理（存檔清單顯示區服／查分器／建立時間，加載、打開資料夾），
  右邊按區服分流——國服走水魚／落雪 OAuth 授權與抓取條件，國際服／日服上傳
  CHUNITHM-NET JSON，其他上傳 CSV 或直接貼成績；建檔後自動切換到新存檔。
- **② 準備**：模板與分數 → 一鍵產出（卡片＋譜面影片）→ 逐首來源確認（篩選 chips、
  點列看候選影片／貼連結／本機檔／重畫卡片）→ 問題清單。
- **③ 剪輯**：時間軸（拖曳、剪開、換位）＋ 主軌／片頭／片尾清單 ＋ 檢視器
  （監視器合成幀、播放器、入出點即時套用、文案分段檢視）。
- **④ 匯出**：計畫統計、逐段狀態（可篩選）、烘焙／渲染／拼接／一鍵出片、成片結果。
- **⑤ 設定**：曲庫與資料、模板與樣式、版本與定數、逐首來源、素材重生成、查分器登入、關於。

長工作（卡片、素材、下載、渲染）一律走 `run.io_bound`，進度讀 `save_manifest.json` 的
`run` 欄位，底部活動列常駐顯示；錯誤原樣顯示並寫進活動記錄。

⑤ 設定不含抓取設定與下載引擎切換（`cli.py settings show/set` 改）。舊版 `app_ui/`
保留為對照，新的介面在 `ui_nicegui/`。

### 5. 測試

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe -m unittest discover tests
```

守門測試會擋：`core/` 或 `cli.py` import streamlit／nicegui／`utils`、全倉 import streamlit、
`requirements.txt` 出現 streamlit 依賴。

## 目錄

```
app.py              NiceGUI 入口（首頁導向 /save，五頁＋媒體／時間軸 API）
start.bat           雙擊啟動（用 .venv、優先 _data、自動開瀏覽器）
cli.py              功能入口：doctor/saves/save/prepare/timeline/preview/export/settings
core/               純 Python 功能層（資料、取數、圖像、時間軸、渲染、各階段編排）
ui_nicegui/         工作台（shell／widgets／pages）與 HTTP 轉接（media/edit/preview API）
app_ui/             上一版介面（保留對照；驗收後可移除）
web/components/     時間軸前端資產（timeline.html/css/js）
tests/              471 條 unittest（契約測試＋切分守門）
docs/               交接與設計文件；最新一份是 交接_2026-12-09_02-36.md
```

## 設計約定

- `core/`／`cli.py` 不准 import 任何 UI 框架；`ui_nicegui/` 只做版面與轉接，業務一律呼叫 core。
- 存檔 JSON 的結構定在 `core/schema.py`（`video_configs.json`、`save_manifest.json`、`save_meta.json`、`customization.json`），
  對外入口用 `validate_*`／`parse_*` 把關。
- 長任務進度一律寫 `save_manifest.json` 的 `run` 欄位，UI 只讀檔，不靠 WebSocket。
- 影片／圖片供應走同一個 FastAPI 路由（`/media`，支援 Range），不另開端口。

## 還沒做

1. 貼連結下載走 pytubefix 抓 YouTube 時會回 `RegexMatchError`（YouTube 頁面／風控變動，
   庫解析不到）；要真的下載成功需更新 pytubefix、改用 yt-dlp 或提供 cookies。
2. ⑤ 設定不含抓取設定與下載引擎切換（刻意；用 CLI 改）。
3. `start.bat` 首次安裝鏈（uv 下載、進度顯示、錯誤訊息人話化）。
4. 公開前整理：`global_config.yaml` 的本機 proxy 設定、素材授權、README 陌生人測試。

## 授權

MIT，原始版權 Nickbit & MetallicAllex，見 `LICENSE`。本專案源自
[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)（MIT）。

遊戲曲繪、封面等素材不隨本倉庫分發。
