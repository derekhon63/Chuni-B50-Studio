# chu-gen-videob30 工作交接：設定彈窗與「詳細版步驟」

> 日期：2026-12-08 晚（22:10 定稿）
> 上一份交接：`HANDOFF_20261208_night.md`（前端流程改造）
> 這份交接講的是「導覽收成四頁＋設定改彈窗＋進階工具內嵌」這一整輪。

---

## 0. 可直接貼進新對話的開場（複製這段）

```
chu-gen-videob30（D:\chu-gen，Streamlit，venv\Scripts\python.exe）接續工作。
現況：側欄四頁 ①存檔 ②準備 ③剪輯 ④匯出，左下「⚙ 設定」開彈窗；
設定彈窗＝詳細版步驟（①存檔 ②準備 ③模版 ④匯出＋關於），四個舊頁（生成成績圖／
逐首搜片／樣式編輯器／編輯B50）已內嵌在各步驟的「進階」框裡，不再有獨立頁面。
設定面板在 st_pages/_settings_panel.py，走 utils/hotload.py 熱載入，改完刷新即生效。
先讀 docs/HANDOFF_20261208_settings_dialog.md，跑 venv\Scripts\python.exe -m unittest discover tests（應 78 條全過）。
```

---

## 1. 現在的樣子（使用者最終定案）

- **側欄**：只有 ① 存檔、② 準備、③ 剪輯、④ 匯出。最左下固定一顆「⚙ 設定」按鈕，按了開彈窗，不佔流程編號。
- **設定彈窗**：固定大小（約 1280×800），左右各一個固定框——
  - 左框（選項）：`設定（步驟的詳細版）`＝① 存檔／② 準備／③ 模版／④ 匯出；`其他`＝關於。
  - 右框（內容）：選中步驟的設定卡＋該步驟的進階工具（正常的框，**不折疊**；內容多就在右框內捲）。
  - 頂部固定一行：玩家｜存檔 ID｜階段（＋還缺）＋「打開資料夾」「打開設定檔」。
- **步驟與內容對應**：
  | 步驟 | 設定卡（右框上方） | 進階工具（右框下方，內嵌） |
  |---|---|---|
  | ① 存檔 | 曲庫與資料（狀態／版本表／兩個更新按鈕） | 編輯 B50 數據 |
  | ② 準備 | 下載與來源（平台／代理／搜尋參數／B 站登入） | 生成成績圖（保留定數版本選擇）、逐首搜片與校對 |
  | ③ 模版 | 外觀與模板（目前模板；能力表在樣式編輯器） | 樣式編輯器 |
  | ④ 匯出 | 匯出狀態＋前往④匯出的入口 | — |
  | 關於 | 版本、連結、注意事項、資料位置 | — |
- **① 存檔頁**：不論新建或載入存檔，下一步都去 ② 準備（`_go_prepare = _HAVE_PREPARE`）。
- **② 準備頁**的「進階樣式編輯」「改 B50 分數」與底部兩個入口：改成寫 session 後 rerun，由 `st_app.py` 側欄按鈕開設定彈窗並跳到對應步驟。

## 2. 這輪 commits（由舊到新，都在 master）

| Commit | 摘要 |
|---|---|
| `10cd3ed` | 側欄收五頁＋⑤設定改分區卡＋新建存檔導向②準備（第一版） |
| `22ec72f` | 設定改側欄左下按鈕開 DSH 式兩欄彈窗 |
| `efcf692` | 進階工具改「一工具一頁」（左欄各自一項） |
| `8f98d1e` | 面板搬到頁面腳本層＋`utils/hotload.py` 熱載入（改完不用重啟） |
| `6fd86a8` | 四個舊頁全部內嵌進設定彈窗（不再有獨立頁面） |
| `bd2030b` | 隱藏內嵌頁大標題、合併重複設定、載入存檔也去②準備 |
| `82efaf5` | 設定左側改「詳細版步驟」分組，工具掛回各自步驟 |
| `96d00ed` | ③ 剪輯 → ③ 模版（僅設定分組名稱） |
| `9de17e5` | 設定裡取消所有折疊，改成正常框 |
| `14503cc` | 彈窗固定大小（第一版：86vh 整體捲動） |
| `36d2f47` | 改成左右各一個固定框，右框自己捲（最終版） |

## 3. 改過的檔案與職責

| 檔案 | 角色 |
|---|---|
| `st_app.py` | 導覽（四頁＋`homepage` 隱藏頁保留 `/homepage` 深連結）、側欄左下設定按鈕（消費 `open_settings_requested`）、全域 CSS（側欄按鈕絕對定位在左下） |
| `st_pages/_settings_panel.py` | **設定面板本體**（新增，約 470 行）。左選單／各步驟內容／內嵌渲染器 `_render_embedded_page()`。頁面與彈窗共用；放在頁面腳本層並用 `load_fresh` 每次重新執行 |
| `utils/hotload.py` | **熱載入**（新增）：`load_fresh()` 直接讀原文 `compile`＋`exec`，刻意不走 importlib 載入器（`.pyc` 以 mtime＋size 判失效，同秒同長度改動會拿到舊 bytecode） |
| `st_pages/0_homepage.py` | 薄殼：`load_fresh("st_pages/_settings_panel.py").render_settings_panel()`，只給 `/homepage` 深連結備援 |
| `st_pages/1_Setup_Achivments.py` | 下一步一律 ② 準備（2_Prepare 缺失時降級回舊頁）；`_save_just_created` 用後即清 |
| `st_pages/2_Prepare.py` | 進階入口改成 `_open_settings(step)`：寫 session → rerun → st_app 開彈窗 |
| `st_pages/3_Confirm_Videos.py` | 內嵌時（`_embedded_tool` 旗標）不重畫抓取設定，只沿用已保存設定初始化下載器 |
| `utils/fetch_settings.py` | `render_fetch_settings(..., bordered=True)` 多一個參數（預設行為不變） |
| `st_pages/Generate_Pic_Resources.py`、`Custom_Video_Style.py`、`Make_Custom_Save.py` | 內容沒有改；不再註冊成頁面，只被設定面板內嵌執行 |
| `tests/test_navigation_static.py` | 導航／設定面板結構的靜態回歸（頁面註冊、步驟分組、內嵌、去折疊、兩框） |
| `tests/test_hotload.py` | 熱載入回歸（改檔後必須拿到新內容、不得共用模組物件） |
| `docs/SETTINGS_REFACTOR_20261208.pdf` | 這輪的施工與驗證報告（給使用者看的版本） |

## 4. 關鍵坑（下次別再踩）

1. **`st.Page(..., visibility="hidden")` 只負責不畫在側欄，不負責註冊**——頁面物件仍要傳進 `st.navigation`，漏傳 `st.page_link` 會丟 `StreamlitPageNotFoundError`。
2. **`utils/` 模組會被 Python 模組快取住**：Streamlit 只熱載入頁面腳本，改 `utils/*.py` 要重啟（這輪曾因此讓使用者看到舊畫面）。要靠熱載入的 UI 放 `st_pages/` 並用 `load_fresh`。
3. **熱載入不能用 importlib 載入器**：同秒內改成同長度內容會命中舊 `.pyc`（用 mtime＋size 判失效），所以 `load_fresh` 直接編譯原始碼。
4. **彈窗內不能再開彈窗**（`st.dialog` 巢狀）→ 內嵌時把 `st.dialog` 換成 identity 裝飾器（原地渲染）。
5. **`st.stop()` 會中止整頁**：內嵌時改為 catch `StopException`，只停那段內嵌內容。
6. **`st.set_page_config` 只能呼叫一次**：內嵌頁若呼叫要吞掉（Custom_Video_Style 會）。
7. **`switch_page` 在內嵌時要攔掉**：否則內嵌內容會把使用者帶離設定頁。
8. **Streamlit 的 dialog 沒有高度參數**；用 `st.container(height=..., border=True)` 做「左右各一框」最穩，不要硬改 dialog 內部 DOM（試過，flex/overflow 會打架）。
9. **`st.navigation` 的項目壓不到側欄底部**：設定按鈕用 `position:absolute` 定位在 `[data-testid="stSidebar"]` 左下，並在 user content 底部留 padding 防遮擋。

## 5. 驗證紀錄（本輪實跑，皆在 8501 未重啟下驗證熱載入）

- `venv\Scripts\python.exe -m unittest discover tests` → **78 條全過**（SaveState 52 ＋ 導航/設定 21 ＋ 熱載入 5）。
- 側欄：4 個流程項目 ＋ 左下「⚙ 設定」；彈窗內左框 5 項（4 步驟＋關於）。
- 五個步驟逐個點：`stException` 皆 0。
- 兩框：五個頁面彈窗高度皆 800px；右框 `scrollTop=900` 時左選單位置不動（y=220）、左框 `scrollTop=0`。
- 內嵌：四個工具都能渲染；內嵌頁大標題不出現；內嵌「逐首搜片」沒有重複的下載設定表單；`expander` 數量全為 0。
- ② 準備 → 「進階樣式編輯」：彈窗打開並跳到 ③ 模版。
- ① 存檔頁載入存檔情境（AppTest）：按鈕＝「前往② 準備：一键产出卡片与素材」。
- 熱載入：在面板檔加標記 → 刷新彈窗立即出現；還原 → 立即消失。

## 6. 待辦／未解

1. **生成成績圖的「定數版本選擇」與 ② 準備的版本 chips 語義重疊**：使用者決定暫時保留（B：留），若之後要合併再談。
2. **內嵌的 3_Confirm 初次進入仍會初始化下載器**（可能聯網、跳 toast），因為它的搜片功能需要實例；目前接受。
3. **四頁舊頁檔案本身沒搬動**：若要徹底刪掉獨立頁面能力，可再清理 `5_Edit_OpEd_Content.py` 等未被導航註冊的殘留頁（本輪沒動）。
4. **手機／窄螢幕未實測**：兩框高度固定 620px，窄螢幕可能偏擠，需要時改成依 viewport 自適應（例如容器高度用 CSS clamp／vh）。
5. **報告 PDF** 是 `docs/SETTINGS_REFACTOR_20261208.pdf`（第五版名義，內容已含兩框與去折疊）。

## 7. 回滾

```bash
git -C D:\chu-gen revert --no-commit 36d2f47 9de17e5 96d00ed 82efaf5 bd2030b 6fd86a8 8f98d1e efcf692 22ec72f 10cd3ed
# 或直接回到上一份交接的狀態：
git -C D:\chu-gen checkout 925a038 -- st_app.py st_pages/ utils/ tests/
```
刪掉新增檔：`st_pages/_settings_panel.py`、`utils/hotload.py`、`tests/test_hotload.py`。
改到 `utils/` 或 `st_app.py` 的部分需要重啟程式才生效。
