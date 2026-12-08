# chu-gen 交接：從 Streamlit 遷到 NiceGUI（方案＋交接）

> 日期：2026-12-08 22:50（23:05 修訂）
> 上一份交接：`HANDOFF_20261208_settings_dialog.md`（Streamlit 四頁＋設定彈窗的最終定案）
> 這一份不是完成紀錄，是「換框架重構」的施工方案。看完才有資格動手。
> 修訂內容：加入 uv 首跑鏈（§9）、CLI 與 JobRunner 的分離邊界（D2）、鎖 Python 3.13；取消 exe 打包。

---

## 0. 貼進新對話的開場（複製這段）

```
工作區：chu-gen-v2（NiceGUI 重構版）。舊版在同層 `chu-gen\`，已凍結（tag `frozen-streamlit-2026-12-08`），
它能出片但只讀；要對照舊頁邏輯就去那裡看，不要在裡面改任何東西。
先讀 docs/HANDOFF_20261208_nicegui.md（方案＋交接：實測數字、六階段驗收、坑、未決問題）。
硬規則：core 與 cli 不准 import 任何 UI 框架；每項功能都要能在命令列單獨跑；首跑走 uv 鏈並鎖
Python 3.13.15（見 §9）；st_pages/ 與 st_app.py 已刪除，不要從舊倉庫搬回來。
現在可執行：無（入口還沒寫）。第一步只回報你要怎麼切 core / cli / app_ui / web，以及第一個切片
（③ 剪輯）的檔案清單，等使用者確認再動檔。
現有測試：python -m unittest discover tests（只剩 test_savestate.py，必須全綠）。
施工要拆給 subagent 做，規則與三段提示詞見 D7；主 agent 只做整合、review diff 與跑測試。
```

---

## 1. 為什麼換（決策紀錄，別再重討論）

使用者的判準兩條，缺一不可：

1. 別人從 GitHub clone 下來就要能好好用，不是只有作者本機能跑。
2. UI 不能是一堆框；設定頁不能像現在這樣「寫到很爛」。

已評估並排除的選項：

| 選項 | 排除理由 |
|---|---|
| 留在 Streamlit，只把程式切乾淨 | 架構級限制不變：無版面模型、每次互動重跑整份腳本、元件間無標準通訊 |
| Flet / PySide6 | 四個自訂元件是 HTML＋JS 字串，搬不過去，等於把最貴的 4702 行重寫 |
| FastAPI + React | UI 上限最高，但要 Node 建置與 CI 出包，單人交付維護成本最重 |
| FastAPI + Jinja + htmx | 可行，但 HTML/CSS 全自己寫；互動密集時手續多 |

選 NiceGUI 的理由：版面、彈窗、抽屜、固定欄都是原生概念（不用像現在用絕對定位與容器硬湊）；
底層是 FastAPI + Quasar，MIT；`ui.run(native=True)` 能開原生桌面視窗（pywebview 內嵌），
使用者的體驗是雙擊就開，不是打開瀏覽器貼網址；`ui.html` 可沿用現有 HTML/JS 元件。

反面提醒（使用者已知道，但新會話要有心理準備）：換完之後路由、靜態檔、錯誤處理、打包全部自己管，
單人維護成本上升。這是換取「產品形態」要付的價。

---

## 2. 現況實測（2026-12-08，全部用命令量的）

| 項目 | 數字 | 怎麼量的 |
|---|---|---|
| 頁面層（st_pages/） | 9357 行、1910 個 `st.*` 呼叫 | 逐檔累加 |
| 引擎層（utils/） | 27219 行 | 逐檔累加 |
| utils 內 import streamlit 的模組 | 12 / 34 | grep import |
| 四個自訂元件 | NleTimeline 896、ProgramMonitor 639、RichTextEditor 2120、NlePlayer 1047 | 行數 |
| 元件實作方式 | 全部 `st_v2.component(html=..., js=...)`，純 HTML＋JS 字串 | grep |
| 測試 | 78 條（SaveState 52、導航與設定 21、熱載入 5） | 交接紀錄 |
| git | 95 個 commit、**沒有 remote**、第一個 commit 是 `initial local baseline`（原始檔快照） | `git log`／`git remote -v` |
| 授權 | MIT，Copyright (c) 2024 Nickbit & MetallicAllex | LICENSE |
| 版控檔案數 | 227 | `git ls-files` |
| Python | 3.13.15（venv 內）；機器上只有這一個直譯器 | `python -V`／`py -0p` |
| 原生依賴實測 | `quadrants 1.3.3` 在 3.13.15 上可 import，自印 llvm 22.1.0、win、python 3.13.15 | `python -c "import quadrants"` |
| 已裝關鍵套件 | numpy 2.5.5、opencv 5.1.0.95、pandas 2.3.3、pillow 11.3.0、aiohttp 3.14.5、streamlit 1.68.0 | `pip list` |

三個要特別記住的實測結論：

1. **`start.bat` 與 `global_config.yaml` 沒有進版控**（被 `.gitignore` 排除）。README 第一條卻叫使用者
   「雙擊 start.bat」。任何人 clone 下來第一步就斷。這跟框架無關，是交付面的事。
2. **跟上游沒有共同祖先**，所以 GitHub 的 fork 按鈕幫不上（fork 要求同一個倉庫有共同歷史）。
   正路是開新 repo，README 寫明源自上游 MIT 專案並附連結。
3. **`assets/images/` 底下有從官方圖床抓的曲繪與底板已入庫**。公開 repo 前要挑出來，這是唯一
   別人發版權主張時站得住的地方。程式碼本身 MIT 沒問題。

---

## 3. 目標架構

```
app.py                  # UI 入口：NiceGUI 啟動、路由註冊、native 視窗
cli.py                  # 功能入口：子命令 prepare / export / doctor；不准 import 任何 UI 框架
core/                   # 純 Python，不准 import nicegui、不准 import streamlit
  save_state.py         # 由 utils/SaveState.py 搬入（幾乎原封不動）
  save_index.py         # 由 utils/SaveChips.py 的資料部分搬入（去掉 render_* ）
  constants_sync.py     # SheetConstantSync.py
  data_utils.py         # DataUtils.py（需拔 streamlit）
  image_utils.py        # ImageUtils.py（需拔 streamlit）
  text_render.py        # TextRenderer.py
  render_cpu.py         # SegmentUtils.py
  render_gpu.py         # Quadrants/
  crawler.py            # video_crawler.py（需拔 streamlit）
  media.py              # 影片/圖片供應（取代 PreviewMedia 的獨立端口）
app_ui/                 # NiceGUI 頁面與狀態
  pages/step1_save.py step2_prepare.py step3_edit.py step4_export.py settings.py
  runners.py            # JobRunner 介面：InlineRunner / SubprocessRunner（見 D2）
  state.py              # 目前存檔、目前頁面的輕狀態（不存業務資料）
web/                    # 前端資產
  components/           # 四個元件的 html/js 拆成真檔案
  static/               # 字體、圖示、樣式
tests/                  # 沿用 test_savestate.py；導航與熱載入測試隨 Streamlit 一起退役
```

分離的邊界（使用者原話：「不想這個專案功能本身太依賴 Streamlit 這層 UI 殼」）：**功能歸 core 與
cli，畫面歸 app_ui**。判斷標準很具體：把 `app_ui/` 整個刪掉，`cli.py` 還能跑完一次完整出片，
就算合格。做不到就代表功能還黏在 UI 上，先搬邏輯再談畫面。

兩條硬規則：

1. `core/` 與 `cli.py` 不准出現任何 UI 框架的名字（nicegui、streamlit 都不行）。
2. 例外只能往 `app_ui/` 放，不准為了整齊把 UI 依賴塞進 core。

要從 core 拔掉 streamlit 的模組（12 個裡真正要處理的 7 個）：
`DataUtils.py`、`ImageUtils.py`、`video_crawler.py`、`fetch_settings.py`、`PathUtils.py`、
`SaveChips.py`、`VersionPicker.py`。另外 5 個（`CommentEditorUI`、`Nle*`、`ProgramMonitor`、
`RichTextEditor`）本來就是元件，會整個重寫，不用拔。

---

## 4. 關鍵設計決定

**D1 桌面視窗還是瀏覽器：先用瀏覽器，P6 再開 native。**
`ui.run(native=True)` 靠 pywebview，Windows 上要 WebView2 執行環境。陌生人電腦有沒有裝要驗（待驗 T1）。
第一階段別碰 native，用瀏覽器把功能跑通，最後一階段才切視窗，這樣問題好定位。

**D2 長任務與分離：分離「邏輯」，進程分離做成可切換。**
使用者要求「功能不要太依賴 UI 殼」，但對「要不要獨立進程」還沒定案，所以定成兩層：

- **硬性（必做）**：每項功能都能在 `cli.py` 用子命令單獨跑（`prepare`／`export`／`doctor`），
  `core/` 與 `cli.py` 不准 import 任何 UI 框架。做完這一條，「功能被 UI 綁住」的問題就沒了。
- **可切換（先做介面）**：UI 只認 `JobRunner` 介面，兩種實作——
  `InlineRunner`（同進程直接呼叫 core，開發與快速操作用）與
  `SubprocessRunner`（用 `CREATE_NO_WINDOW` 啟動 `cli.py`，關掉 UI 也照跑）。
  哪一個預設是設定，不是架構；之後要換不用重寫頁面。
- **狀態一律走檔案**：進度照舊寫進 `save_manifest.json` 的 run 欄位
  （`begin_run`／`update_run`／`end_run`），UI 用 `ui.timer(0.5)` 重讀。
  不要改成 WebSocket 推送，那會把進度綁在連線上，斷線就看不到。
- **取消**：`SubprocessRunner` 用「停止旗標檔 ＋ PID」雙保險，CLI 每處理完一首檢查旗標一次。
  不用消息佇列，笨但跨進程可靠，出事看得見。
- **日誌**：CLI 的輸出一律落檔並帶時間，UI 只讀檔尾顯示。不要讓 UI 去捕子進程的 stdout（Windows
  上容易卡死管線）。

**D3 影片供應：改成同一個 FastAPI 的一個路由，不要再開第二個端口。**
現況 `utils/PreviewMedia.py` 在行程內起一個只綁 127.0.0.1、帶 token、支援 Range 的 `http.server`。
NiceGUI 本身就是 FastAPI，直接把這段改成 FastAPI 路由（保留範圍校驗與 Range），少一個端口、
少一次 token 傳遞、打包也少一個變數。**Range 一定要保留**，拖時間軸 seek 靠它。

**D4 設定頁＝真頁面。**
不再有彈窗、不再有 `_render_embedded_page()` 那種 exec 加全域替換（現檔 `st_pages/_settings_panel.py`
142–209 行）。四個進階工具改成獨立路由，從設定頁連過去。這一改，現在那四五層框自然消失，
因為框的來源就是「彈窗裝四個頁面」的 workaround 疊層。

**D5 舊版只當保險，不再改它。**
舊倉庫（同層 `chu-gen\`，tag `frozen-streamlit-2026-12-08`）保持可出片，任何時候能回去拿一支片。
新倉庫裡已沒有 `st_pages/`、`st_app.py`，所以不存在「兩套同時維護」。回滾靠 git tag，不靠留活頁面。

**D6 剝離時的三類替換規則（照這三條做，不要照網上那套「stop 一律改成 raise」）。**
曾評估過一份流行流程：把所有 `st.error`／`st.stop` 換成 `raise ValueError`、把狀態改成一個
`core.py` 的純函式、進度用 `on_progress` 回調、UI 用記憶體字典綁定。那套對本專案有三處不成立：

1. **`st.stop()` 要分兩類，不能一律 raise。** 實測本專案 24 處 `st.stop()`，混著兩種：
   ① 未就緒（缺存檔、缺曲目、資料還沒建）→ 回傳 `NotReady(reason)` 或 `(None, reason)`，不要拋例外；
   ② 真錯誤（IO、解析、外部 API 失敗）→ 拋自訂 `CoreError(code, message)`，訊息要是能直接顯示的人話。
   反例證據：`2_Prepare.py:441-442`「这份存档还没有曲目数据」＋`st.stop()`，那是正常狀態；改成例外，
   使用者第一次開新存檔就會看到紅字。
2. **進度不靠記憶體、不靠回調。** 一律寫 `save_manifest.json` 的 run 欄位
   （`begin_run`／`update_run`／`end_run`）。核心函式可以有可選 `on_progress` 給 CLI 印日誌，
   但**不能當成 UI 的唯一來源**；UI 只讀檔案。跨進程時記憶體字典完全無效（見 D2）。
3. **狀態要分類，不要整包換成全域 dict。** 實測頁面層有 550 個 `st.session_state` 引用，分三類：
   ① 純 UI 選擇（目前選哪首、哪個分頁、展開哪個框）→ 留在 UI 層，用查詢字串或 UI 記憶體；
   ② 業務中間資料 → 進 core 的顯式參數，或由 `SaveState.derive()` 從檔案推導（本來就有）；
   ③ 跨頁共享的當前存檔 → 走 `SaveIndex.current_save()` 一條路，不要每頁各存一份。
   把 550 個引用換成模組級全域字典，會在多分頁／重跑時留下髒資料，而且更難查。
4. **`core/` 是套件，不是單一 `core.py`。** 引擎 27,219 行、34 個模組，單檔會變成怪物。
   至少切成：`save_state`／`save_index`／`data_utils`／`image_utils`／`text_render`／`render_cpu`／
   `render_gpu`／`crawler`／`media`。
5. **每剝離一個模組就補一個契約測試**，不要等 34 個全搬完才測。測試是純函式層的，不碰 UI。

**D7 分 Agent 施工（每個階段的提示詞都要求拆給 subagent，主 agent 只做整合與驗收）。**
理由：這份專案單檔上千行，一個 agent 一次讀完會把上下文耗光，而且容易改出「只改一半」的半成品。
分工規則（硬性，寫進每一段提示詞）：

- **一個檔案只能有一個 owner。** 兩個 agent 同時改 `utils/` 或同一頁，等於手工製造衝突。
- **介面先定，實作後填。** 主 agent 先把函式簽名、資料契約、回傳型別寫進 `core/contracts.py` 或
  交接檔，subagent 只准填實作，不准改簽名。
- **subagent 交回三樣：改了哪些檔、測試輸出、還沒解決的疑點。** 不貼整段程式碼。
- **整合與驗收只有主 agent 做**：跑測試、review diff、決定取捨。subagent 不准自己跑 git commit。
- **並行上限 3 個。** 超過就代表切太碎，改成串行。

第一段（剝離，同一對話，3 個 agent 並行）：

```
Agent A（寫）：把 utils/ 內仍 import streamlit 的 7 個模組逐一拔乾淨
  （DataUtils、ImageUtils、video_crawler、fetch_settings、PathUtils、SaveChips、VersionPicker）。
  規則照交接檔 D6：不加新的全域狀態、不改函式簽名、每個模組改完自己跑一次 import 冒煙。
Agent B（只讀）：盤點頁面層 550 個 st.session_state 引用，按 D6 的三類做成對照表，
  標出哪些能直接刪、哪些要進 core 參數、哪些留 UI。不准改檔。
Agent C（只讀）：跑 tests/test_savestate.py 拿基線，並列出「剝離後會失去保護」的斷言，
  給主 agent 決定要不要補測試。不准改檔。
```

第二段（CLI 冒煙，1 個 agent，串行）：

```
寫 cli.py：子命令 prepare／export／doctor，用 argparse；進度寫 save_manifest 的 run 欄位；
  每首歌後檢查停止旗標檔；輸出一律落 logs/ 並帶時間戳；不准 import nicegui 或 streamlit。
  驗收：刪掉 app_ui/ 之後，cli.py prepare --save <id> 能在真實存檔上跑完一輪。
```

第三段（新對話，NiceGUI 外殼，分 3 個 agent）：

```
先只給 core 的函式簽名與資料契約，不給舊頁面檔案（避免把 Streamlit 的寫法帶進來）。
Agent D：app.py 骨架、四頁路由、設定頁、SaveIndex 接線。
Agent E：搬四個自訂元件（web/components/），只換橋接層，JS 邏輯不動；先做時間軸那一個。
Agent F：② 準備頁與 JobRunner 接線（InlineRunner 先，SubprocessRunner 後）。
三個 agent 不准碰同一個檔；D 先把頁面骨架與 contracts 寫好，E、F 才開始。
```

---

## 5. 施工順序與驗收（粗估，不是承諾）

| 階段 | 內容 | 驗收（可執行的） | 粗估 |
|---|---|---|---|
| P0 | **已完成**：新工作區與剪枝（見 §13）。**剩餘**：首跑鏈（uv → 3.13.15 → lock，§9）、資料根設定、LICENSE＋NOTICE、素材分流、`.gitignore` 收尾 | 在沒裝 Python 的機器上按 `start.bat` 能起 `app.py`；`python -m unittest discover tests` 全綠 | 2 輪 |
| P1 | 骨架：`app.py`、四頁空殼＋設定頁、`core/save_state.py` 搬入、存檔清單與切換 | ① 存檔頁能列存檔、載入、記住上次選擇；`tests/test_savestate.py` 全綠 | 2–3 輪 |
| P2 | ② 準備：卡片／素材一鍵產出、逐首狀態、問題清單、續跑 | 真實存檔跑一輪，中斷後再按能續跑，狀態與舊版一致 | 3–4 輪 |
| P3 | ③ 剪輯（垂直切片，最難）：時間軸、監視器、播放器、富文本 | 拖時間軸改入出點、存檔後重開數值一致；監視器能播本段 | 5–8 輪 |
| P4 | ④ 匯出：烘焙底圖、CPU/GPU 渲染、拼接、進度 | 出一支成片，與舊版同一份 `video_configs.json` 出片結果一致 | 3–4 輪 |
| P5 | 設定頁：曲庫與資料、下載與來源、樣式、編輯 B50 | 四個工具各自可用，無 exec、無 API 替換 | 2–3 輪 |
| P6 | 首跑自動化收尾與陌生人測試：native 視窗、FFmpeg 內嵌、安裝進度顯示、錯誤訊息人話化、README 重寫 | 在一台沒裝 Python 的乾淨 Windows 上：clone → 按 `start.bat` → 等安裝 → 出片 | 3–5 輪 |

P3 過不了就不要往下做，代表選型要重新談；P3 過了，P4/P5 是重複勞動。
每一階段的 agent 分工照 D7 的三段提示詞執行，不要一個 agent 從頭做到尾；主 agent 不准把
「整合」也外包出去。

---

## 6. 舊檔對照

| 舊 | 新 | 備註 |
|---|---|---|
| `st_app.py`（導覽＋側欄按鈕＋全域 CSS） | `app.py` | 側欄按鈕釘底那套 CSS 全部不需要 |
| `st_pages/1_Setup_Achivments.py`（1605 行） | `app_ui/pages/step1_save.py` | 含三服建檔、油猴 JSON 上傳、CSV 貼分 |
| `st_pages/2_Prepare.py`（685） | `app_ui/pages/step2_prepare.py` | 一鍵產出、問題清單 |
| `st_pages/4_Edit_Video_Content.py`（1863） | `app_ui/pages/step3_edit.py` | 最重，P3 主戰場 |
| `st_pages/6_Compostie_Videos.py`（650） | `app_ui/pages/step4_export.py` | |
| `st_pages/_settings_panel.py`（484） | `app_ui/pages/settings.py` ＋ 四個工具路由 | 142–209 行的 shim 整段刪除 |
| `st_pages/Generate_Pic_Resources.py`、`3_Confirm_Videos.py`、`Custom_Video_Style.py`、`Make_Custom_Save.py` | 各自成為獨立路由 | 不再被 exec 內嵌 |
| `st_pages/0_homepage.py`、`5_Edit_OpEd_Content.py` | 刪除或併入 | 已不註冊進導覽 |
| `utils/hotload.py` ＋ `tests/test_hotload.py` | 刪除 | NiceGUI 有內建熱重載 |
| `tests/test_navigation_static.py` | 刪除 | 測的是 Streamlit 的導覽結構 |

---

## 7. 元件橋接契約（這一節最容易做錯）

現況（實測 `NleTimelineComponent.py` 871–896 行）的模式，四個元件都一樣：

```
payload = build_xxx_payload(...)        # 純資料建構，回 dict，不碰 st
result  = _component(data=payload, key=key, width="stretch", height="content",
                     on_action_change=lambda: None)
action  = result.action                 # dict，或用 None request
# 再用 nonce + st.session_state 去重，避免重跑時同一事件觸發兩次
```

搬到 NiceGUI 後要改成：

1. **payload 建構器原封不動留下**，搬進 `core/` 或 `app_ui/`。這部分不含 UI，是資產。
2. **事件不再靠 rerun**：元件改成用 `fetch("/api/event/<page>", {...})` 送事件，後端路由處理後
   回一份新的 payload 或指示前端重抓。沒有 rerun，就**不需要 nonce 去重**（這段邏輯可以整段刪）。
   這是換框架最大的簡化，別把它搬過來。
3. **HTML/JS 拆成真檔案**：現在是 Python 裡的大字串常數，搬的時候拆到 `web/components/<name>.js`
   與 `.html`，用 NiceGUI 的靜態檔服務。好處是前端可以單獨改、不再受 Python 字串轉義折磨。
4. **面板狀態不進元件**：現在選中哪一段、哪一欄是存在 `session_state`。新架構下這些放進 URL 查詢
   或後端 `app_ui/state.py` 的記憶體字典（單一使用者本機工具，可以接受重啟就忘）。
5. **四個檔要逐一確認**：`NleTimelineComponent.py` 已核實是上面的模式；`ProgramMonitorComponent.py`、
  `RichTextEditorComponent.py`（2120 行，最大）、`NlePlayerComponent.py` 需逐檔確認差異，
  不要假設四份一樣。

`NlePlayerComponent.py` 另外依賴 `utils/PreviewMedia.py` 的 URL（`media_url(path)`），
P3 接的時候順便把 D3 一起做掉。

---

## 8. 坑（沿用、失效、新增）

沿用的：

- `utils/` 那種「模組層」的檔案改了不會自動生效的問題依然存在（NiceGUI 只熱重載頁面）。
  所以把 UI 放 `app_ui/pages/`，讓它可重載；`core/` 改了就是重啟。
- **不要**把 `videos/` 或 `b30_datas/` 掛成靜態目錄（幾十 GB、上千檔案）。走 D3 的專用路由。
- 影片必須支援 Range，否則 seek 不能用。
- 曲繪／字體缺字那些渲染問題跟框架無關，別在重構時順手改，會混淆歸因。

失效的（可以整段刪掉，不要留戀）：

- 彈窗內不能再開彈窗 → NiceGUI 沒這限制。
- `st.stop()` 中止整頁 → 沒這概念。
- `set_page_config` 只能呼叫一次 → 沒這概念。
- `switch_page` 攔截 → 用正常路由。
- `expander` 換成容器 → 用 `ui.expansion`。
- 側欄按鈕壓不到底部、dialog 沒有高度參數 → 版面原語足夠，不需要絕對定位。

新增的：

- **不做 exe（2026-12-08 定）**，所以 PyInstaller 那一整套坑（含 NiceGUI 打包後 uvicorn 在
  `get_subprocess` 撞 `AttributeError: 'NoneType' object has no attribute 'fileno'`）不會遇到。
  代價是最後一階段改做首跑自動化，而且首跑要下載 Python 與依賴，時間以分鐘計，
  安裝畫面必須有進度，否則使用者會以為當掉。
- **uv 下載的 Python 是 python-build-standalone 版**，跟現在 venv 的 python.org 3.13.15 不是同一份
  執行檔。`quadrants` 是綁 LLVM 的原生庫，必須實測能不能 import（待驗 T6）。這是整條鏈唯一可能
  翻車的點，其餘套件都是 wheel 齊全的。
- **Windows 子進程**：`SubprocessRunner` 要加 `CREATE_NO_WINDOW` 免黑窗；子進程輸出導到日誌檔，
  不要用管道回讀，容易卡死。
- **native 視窗要 WebView2**（待驗 T1）。沒裝就退回瀏覽器模式，README 要寫清楚。
- NiceGUI 的原生視窗是「一個視窗一個頁面」，多視窗要另外搞（P3 的監視器若想開獨立視窗，先別想）。

---

## 9. 交付面（與框架無關，但 P0 就要做）

- `start.bat`、`global_config.yaml` 入版控；或改成由程式在首次啟動時生成預設值並印出說明。
- **首跑鏈（2026-12-08 定，已實測，見 §12）**：`start.bat` → `tools\uv.exe` 不存在就下載固定版本
  並校驗 sha256 → `uv python install 3.13.15 --install-dir tools\python --no-bin`
  → `uv venv` → `uv pip sync requirements.lock.txt` → 啟動 `app.py`。
  全部落在專案內，不碰系統 PATH、不改登錄檔、不裝任何憑證。
  **`--no-bin` 要加**：不加的話 uv 會在 `%USERPROFILE%\.local\bin` 放一個 `python3.13.exe` 捷徑，
  那是專案外的檔案。`tools\`（實測 93 MB）與 venv 要進 `.gitignore`，`_tmp\` 本來就已忽略。
- **版本鎖到 patch，不只鎖 3.13**。實測教訓：寫 `uv python install 3.13`，uv 裝的是 **3.13.18**，
  不是本機 venv 的 3.13.15。要一致就寫死 `3.13.15`，並在三處對齊：README 的環境需求、
  `start.bat` 的版本檢查、`.python-version` 檔。`start.bat` 用 uv 管的那份，不要用裸 `python`。
- **依賴兩個檔分工**：`requirements.txt` 留範圍（開發用）；另出 `requirements.lock.txt`
  （`pip freeze` 或 `uv pip compile` 的精確版本，交付用）。`start.bat` 一律從 lock 裝，
  讓陌生人裝到跟你一樣的一批套件，而不是「大概差不多」。
- 遷完後可移除的依賴：`streamlit`、`streamlit_sortables`、`streamlit_searchbox`、`flask`
  （`PreviewMedia` 用不到就一起走）。`requirements.txt` 要重寫，順手把「傳遞依賴為何必顯式釘住」
  那些註解保留，那是踩過坑的紀錄。
- FFmpeg／FFprobe 目前靠 PATH，交付要一起帶（體積換取「開箱能用」）。
- Node 只有 MCP 插件需要；`package.json` 與 `package-lock.json` 被 `.gitignore` 排除，
  若要靠 repo 發佈插件，這條要改。
- `git status` 現在另有 39 個未入庫檔案（2026-12-08 實測）：6 個思源黑體字重、33 張 `assets/images/
  Base/content/mmj/jackets/*.png` 曲繪快取。**字體可以入庫**（SIL OFL，記得帶授權檔），
  **曲繪不要入庫**（遊戲素材），改成首次使用時自動下載，或列入 `.gitignore` 並在 README 說明。
- 公開前：LICENSE 保留 MIT 原聲明，另加 NOTICE 寫「本專案源自 mai-gen-videob50（MIT）」；
  倉庫內不放 `b30_datas/`、`videos/`、`cred_datas/`、`.streamlit/`、任何 token 與 cookie；
  `assets/images/` 的遊戲素材要挑掉或改成首次啟動時下載。

---

## 10. 未決問題

| 編號 | 問題 | 怎麼解決 |
|---|---|---|
| T1 | 陌生人電腦的 WebView2 是否普遍存在 | P6 前找一台乾淨 Windows 實測；不確定就先只給瀏覽器模式 |
| T2 | 四個元件除 Timeline 外的實際模式差異 | 逐檔讀，不要假設；先做 P3 的 Timeline 一片 |
| T3 | 富文本編輯器 2120 行是否值得原樣搬 | 先搬能跑的版本，樣式細節之後再補 |
| T4 | MCP 遠端預覽插件（chugen-preview）是否依賴 Streamlit | 它不在本 repo，遷完前要確認；若依賴舊頁就一起退役 |
| T5 | 測試策略：SaveState 52 條保住，UI 怎麼測 | 建議只做「資料層契約測試」＋「一支真實存檔的端到端冒煙」，不做 UI 快照 |
| T6 | ~~uv 管的 Python 能不能跑 `quadrants`~~ **已驗，通過** | 見 §12：3.13.18 上 import 正常、LLVM 22.1.0、x64 與 Vulkan 後端都能 init |
| T7 | 首跑的總下載量與耗時 | 實測一次（uv＋Python＋依賴＋FFmpeg），數字寫進 README，避免使用者以為卡死 |
| T8 | `cli.py` 與 `app_ui` 的邊界誰來守 | 建議加一條靜態檢查（grep `import nicegui`／`import streamlit` 不得出現在 core 與 cli），放進測試 |

---

## 11. 回滾

每階段前打 tag：`git tag pre-nicegui-p0`、`pre-nicegui-p1`…… 回滾就是 `git checkout <tag> -- .`。
P6 之前 `st_app.py` 一直能跑，所以任何時候使用者都能用舊版出片。真正不可逆的只有
「刪除舊頁檔案」這一步，放在最後、最後、最後。

---

## 12. 驗證紀錄：uv 首跑鏈（T6，2026-12-08 23:05 實跑）

全部在專案內 `tools\` 與 `_tmp\` 進行，沒有裝到系統、沒有改 PATH。命令與結果：

| 步驟 | 命令 | 結果 |
|---|---|---|
| 取 uv 版本 | node fetch `api.github.com/repos/astral-sh/uv/releases/latest` | `v0.13.13` |
| 下載並驗簽 | 下載 `uv-x86_64-pc-windows-msvc.zip`（15.7 MB）＋ `.sha256` | `MATCH true`（b656d0fe…576a） |
| 解壓 | `Expand-Archive` → `tools\uv\` | `uv 0.13.13 (f213d1e48 2026-12-04 x86_64-pc-windows-msvc)` |
| 裝 Python | `UV_PYTHON_INSTALL_DIR=tools\python; uv python install 3.13` | 下載 21.4 MB，**裝到 3.13.18**，12.85 秒 |
| 建 venv | `tools\python\cpython-3.13.18-...\python.exe -m venv _tmp\venv_t6` | 成功 |
| 裝最硬的依賴 | `uv pip install --python _tmp\venv_t6\Scripts\python.exe quadrants==1.3.3 pydantic cffi` | 成功（numpy 2.5.5、pydantic 2.14.4 一起帶入） |
| **關鍵驗證** | `import quadrants` | `[Quadrants] version 1.3.3, llvm 22.1.0, commit 00423caa, win, python 3.13.18` |
| x64 後端 | `qd.init()` | `Arch.x64`，成功 |
| GPU 後端 | `qd.init(arch=qd.gpu)` | CUDA 找不到 `nvcuda.dll` 後自動退到 **Vulkan**，`Arch.vulkan` 成功 |

結論：**uv 下載的 python-build-standalone 版本能跑 `quadrants`，包含 GPU（Vulkan）路徑。**
這條鏈唯一的技術風險解除。

兩個副作用，P0 要處理：

1. 不加 `--no-bin` 時，uv 會在 `%USERPROFILE%\.local\bin\python3.13.exe` 放一個捷徑。那是專案外的
   檔案，首跑鏈一定要帶 `--no-bin`。
2. 測試留下的體積：`tools\` 93 MB、`_tmp\venv_t6` 144 MB、`_tmp\uv.zip` 15 MB。`_tmp\` 已在
   `.gitignore`，`tools\` 還沒有，P0 要加。

---

## 13. 新工作區現況（2026-12-08 23:15，已實做完成）

舊倉庫 `chu-gen\` 已打 tag `frozen-streamlit-2026-12-08` 凍結，仍可出片，之後只讀。
新倉庫 `chu-gen-v2\` 是從它 clone 出來的，所以 95 個 commit 的歷史完整保留，但**沒有 remote**。

已完成的動作：

| 動作 | 細節 |
|---|---|
| 剪枝 | `git rm` 掉 `st_pages/`（11 檔）、`st_app.py`、`utils/hotload.py`、`tests/test_hotload.py`、`tests/test_navigation_static.py`；追蹤檔數 227 → 212 |
| 追蹤檔 | `utils/` 全數保留（含仍 import streamlit 的 12 個模組，搬 `core/` 時一併處理） |
| 新檔 | `.python-version`（`3.13.15`）、`global_config.yaml`（原封搬入）、`.gitignore` 加 `tools/` |
| 文件 | 本檔、`README.md` 改寫為施工狀態說明 |

還沒做，接手的從這裡開始：

1. `app.py`、`cli.py`、`core/`、`app_ui/`、`web/` 都還不存在。
2. **資料根先處理**：`b30_datas/`、`videos/`、`music_datasets/`、`assets/BgClips/`、`cred_datas/` 都在舊倉庫，
   幾十 GB，**不要複製**。規則：所有資料路徑經一個 `data_root` 設定解析，過渡期指向同層 `chu-gen\`，
   之後在設定頁讓使用者自己改。
3. `global_config.yaml` 裡有本機 proxy 位址（`127.0.0.1:7890`、`127.0.0.1:10808`）與
   `!!python/tuple` 這種 Python 專屬 YAML 標籤。公開前要改成預設空值＋純量清單，別把作者的本機設定
   一起發出去。
4. `requirements.txt` 仍是舊的（含 streamlit、streamlit_sortables、streamlit_searchbox、flask），
   等 `core` 搬完再重寫，並產出 `requirements.lock.txt`。
5. `start.bat` 尚未寫（舊版是 `streamlit run`，不能沿用）。
6. 素材授權：`assets/images/` 內的曲繪與底板是遊戲素材，公開前處理。

驗證用命令（現在就能跑）：

```
python -m unittest discover tests        # 只剩 test_savestate.py
git log --oneline -1                     # 應看到剪枝後的 commit
```
