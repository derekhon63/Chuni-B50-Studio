# chu-gen-videob30 工作交接（2026-12-08 下午）

> 本輪集中在三件事：樣式頁的模板切換體驗、背景素材的上傳模型、以及搜片自動認定的規則。
> 程式已 commit，README 已同步。測試全程使用存檔副本，未改動真實存檔。

---

## 1. 本輪 commits（由舊到新）

| Commit | 摘要 |
| :--- | :--- |
| `9994063` | 樣式頁：移除「选择预设模板」旁冗餘的說明 tooltip（內容與下方模板能力表重複） |
| `11712a3` | 背景素材統一上傳：一個上傳框收圖片／影片，模板專屬背景存 `Background.png` / `Background.mp4` |
| `f800286` | 搜片自動認定放寬：曲名＋難度標籤即可，標題數值定數不再攔阻 |
| `112e9d5` | Step 3 快速跳轉下拉與編輯區雙向同步，移除多餘的「跳转」按鈕 |
| `62bcf20` | 換預設模板時，已生成的成績板與評論文字圖自動用新模板重畫 |
| `9b6308d` | 重畫進度改為按鈕列上方的整行進度條（`N/M`），不再擠在窄欄裡 |

---

## 2. 新增／改動模組

### 新增
- `utils/IntroBackground.py` 擴充為「模板背景」唯一入口（原本只管片頭靜態圖）：
  - `intro_bg_video(theme)`：模板專屬背景影片 `Base/intro/<模板>/Background.mp4`。
  - `theme_bg_kind(theme)`：目前這個模板用自己的背景是哪一種（`video` / `image` / `''`＝用共用 `bg.mp4`）。
  - `is_video_usable(path)`：用 `ffprobe` 確認檔案裡真的有一條影片流，上傳端先擋壞檔。
  - `apply_theme_background(theme, filename, data)`：圖片→`Background.png`、影片→`Background.mp4`；換素材時舊的先備份成 `*_bak`，另一種讓位；回 `{ok, kind, message}`。
  - `restore_theme_background(theme)`：優先還原圖片（模板原圖），還原後清掉過期的另一種備份。
  - `ensure_intro_bg_video(theme)`：有模板專屬影片就直接回它（不轉檔），否則照舊把靜態圖快取成 `bg_intro_<模板>.mp4`。

### 改動
- `st_pages/Custom_Video_Style.py`
  - 「背景视频」分頁合併為單一「背景素材」區：預覽、檔名／大小、備份、上傳、還原都在同一處；說明文字與原本 `bg.mp4` 那區一致。
  - 新增 `_regen_generated_images_if_any(progress=None)`：換模板後重畫 `images/background/*.png` 並重烘 `fullbg`／`text`；沿用 `images/versions_manifest.json` 記下的三服版本組合；片段缺少 `play_count`／`level_next` 這類欄位時補預設值再畫（否則 default 路徑會 KeyError）。
  - `_apply_preset_theme` 在套用／切換／轉為可編輯後觸發上述重畫，進度顯示在按鈕列上方的 `apply_status_slot`。
- `utils/DataUtils.py`
  - `video_match_warning` 移除「標題數值難度與本譜面不一致」這道攔阻：曲名＋難度標籤已足以認定同一譜面，數值定數改版後標題往往沒跟著改。數值仍參與排序計分。批量配源（`apply_playlist_matches`）本來就只認標籤，現在單曲搜尋與它一致。
- `st_pages/3_Confirm_Videos.py`
  - 「快速跳转到曲目」改為雙向同步：選了就切換（`on_change` 寫 `current_index`），按上一個／下一個時把 widget 值撥回去；移除「跳转」按鈕。

---

## 3. 行為變化與注意

### 3.1 背景素材模型
- 底圖與全片共用的 `assets/BgClips/bg.mp4` 在出片時是同一層，優先序：`Background.mp4` → `Background.png`（轉成影片）→ 共用 `bg.mp4`。
- CPU（`SegmentUtils`）、GPU（`QuadRenderer`）、4-1 預覽（`ProgramMonitorComponent`）都經 `ensure_intro_bg_video`，所以換素材不需要改三處。
- 上傳影片先驗檔：壞檔當場刪除並把原檔放回，不會等到出片時每段各爆一次。
- 同一模板只保留一種（圖片或影片）；「还原背景素材」＝回到上傳前，優先還原模板原圖。
- 樣式頁的說明文字已統一，不再有「mmj 專屬」的敘述。

### 3.2 自動認定規則
- 只看標題是否含曲名、是否含該難度標籤（`BASIC`／`ADVANCED`／`EXPERT`／`MASTER`／`ULTIMA`）。
- 數值定數只加分不擋：實測案例 `ラヴィ`（ULTIMA 實際 14.5、影片標題寫 `[ULTIMA 14]`）過去被判「待確認」，現在可自動匹配。
- 風險界線：不同難度的影片仍會被難度標籤擋掉（MASTER 影片不會被當成 ULTIMA），曲名閘門不變。

### 3.3 Step 3 快速跳轉
- 選單選了立即切換當前曲目，備選影片、手動搜索、狀態標頭全部跟著換。
- 上一個／下一個按鈕會把選單文字同步過來；過去「選單顯示新曲目、下面還在編輯舊曲目」的錯位已消失。

### 3.4 換模板自動重畫
- 觸發點：樣式頁的「套用此模板」「切換到此模板」「套用并编辑」「转为可编辑」。
- 只處理已生成過成績板的存檔（`images/background` 內有 PNG）；沒生成過就完全不動。
- 畫完板子後會重烘評論文字圖與合成圖（`render_all_images(force_regen=True)`），所以評論位置與字樣也會跟著新模板。
- 三服對比面板沿用上次 Step 2 的版本選擇（記在 `images/versions_manifest.json`）；讀不到就退回基本版面。
- 50 首約十幾秒，期間顯示 `N/M` 進度條，完成後 toast 回報張數。

---

## 4. 驗證紀錄（本輪實測）

- `utils/IntroBackground.py` 行為測試 21 條全過：模板判定、圖片轉背景影片、影片優先、壞檔拒收且保住原檔、還原回圖片、空模板名拒收。
- 樣式頁以 Streamlit `AppTest` 實跑：無例外；上傳框型別確認為 `png/jpg/jpeg/mp4`；背景預覽顯示 `Background.png (1.90 MB)`。
- 換模板往返（存檔副本）：default → mmj 後 `New_20` 板評論區像素由 `(251,255,254)` 變 `(214,234,255)`；再切回 default 變回 `(251,255,254)`；`customization.json` 的 `themes` 同步正確。
- 有評論文字的情境：`render_all_images(force_regen=True)` 會生成 `text/` 與 `fullbg/`，換模板後檔案時間戳有更新。
- 匹配規則重算該存檔 50 首：49 首已匹配的首選一條都沒變、原本缺的 1 首（`ラヴィ` ULTIMA）變成可自動匹配、沒有新增誤配。
- Step 3 跳轉：選 `ラヴィ` 後編輯區變 `New_6`、候選清單 key 變 `radio_select_New_6`；按「下一个」變 `New_7` 且選單同步；全程無例外。
- 上述測試都用臨時存檔副本（`20261207_2359xx`），跑完即刪，真實存檔未被寫入。

---

## 5. 已知限制／待辦

1. **Step 2 暫不刪**：它是新存檔第一次生成成績板、以及三服版本選擇的唯一入口。要移除得先把「首次生成」與「版本選擇」搬進 4-1／生成配置，否則新存檔會沒有板。
2. **換模板重畫是同步阻塞**：50 首十幾秒，期間頁面在跑進度條；若之後要更快，可考慮只重畫受影響的主軌並行處理。
3. **模板背景影片未強制統一規格**：使用者自備 `.mp4` 的 fps／解析度不強制，出片端會縮放；建議仍用 1920×1080。
4. **`default` 等模板的板不透明**：背景只會在無板頁或板外可見，這是模板設計，FAQ 已寫明避免誤判成掉圖。
5. 自動重畫用「時間軸片段」的資料畫板（時長／成績都在），若片段上做過非常規改動（例如手動改 clip 的曲名），重畫以該片段內容為準。
6. GPU（Quadrants）路徑本輪未改動，但換模板重畫後未實機出片驗證。

---

## 6. 排查

- **換模板後畫面沒變**：確認該存檔 `images/background/` 內有 PNG（沒生成過就不會自動重畫）；看終端是否有 `[调色] 重画 xxx 失败` 訊息。
- **重畫失敗**：頁面會顯示「成绩板重画失败」；終端會印出個別曲目失敗原因（多為該片段缺欄位或素材缺圖）。
- **背景影片沒生效**：上傳時若被 `ffprobe` 判為壞檔會當場提示並保留原檔；確認檔名是 `Background.mp4`（大寫 B），且該模板目錄下沒有殘留的 `Background.png` 造成誤判（正常情況影片優先）。
- **背景只剩圖片**：`Background_bak.png`／`Background_bak.mp4` 是備份，不會被讀取；要還原請用頁面上的「还原背景素材」。
- 修改 `utils/*` 後必須重啟 `start.bat`；只改 `st_pages/` 可直接刷新頁面。
