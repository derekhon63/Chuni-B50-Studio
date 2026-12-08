# SaveState 判定驗證報告（獨立驗證）

- 驗證對象：`utils/SaveState.py`（761 行、`SCHEMA = 1`）
- 驗證版本：commit `7c0456f`（worktree 與 HEAD 一致，git blob `4e4e7d1`；SHA256 `BD2CD8…E2150A`）
- 驗證者：verify（獨立於實作者 lead）
- 日期：2026-12-08（初驗）／2026-12-08 16:00（修正後複驗）
- 依據：`docs/FRONTEND_REFACTOR_SPEC.md` §1／§2、`docs/HANDOFF_20261208_pm.md`

**一句話結論：三份真實存檔的階段判定都與檔案事實一致；初驗抓到的 R1／R3／R4／R5／R6／R7／R9 已在 commit `7c0456f` 修好並逐條回歸通過（`20261207_144740` 現在卡片 50/50 ok、過期 0，成片 stale 仍是真陽性）。剩下 R2／R8／R10 屬未修或設計取捨，另有一個本輪未列的殘留（單一 `reason` 欄位共用）。**

## 0. 結論摘要

| 存檔 | 判定 stage | 檔案證據 | 初驗 | 修正後 |
| :-- | :-- | :-- | :-- | :-- |
| `player/20261207_185747` | `edited` | ✅ 支持 | 正確 | 正確（卡片 50/50、素材 50/50、main 50、無 mp4→export missing） |
| `player/20261207_185742` | `tuned` | ✅ 支持 | 正確 | 正確（只有 raw＋config；無索引→no_source 50） |
| `player/20261207_144740` | `edited` | ✅ 支持 | 成片 stale＝真陽性；16 首卡片過期＝**誤報** | 成片 stale＝真陽性；**卡片 50/50 ok、過期 0**（R1 已修） |

- `--all` 退出碼 0（只有 `empty` 會回 2；本次無）。
- dry-run 前後真實存檔快照完全相同（189 檔名／大小／mtime UTC 逐筆比對），沒有產生 `save_manifest.json`、沒有 `*.tmp`；`--write` 全程未對真實存檔使用。
- 修正後 `--all --json` 解析結果：JSON 陣列、3 份、`stage` 分別 `edited`／`tuned`／`edited`。

## A. 真實存檔逐項核對

### A1. 命令與輸出（修正後）

```powershell
$env:PYTHONIOENCODING='utf-8'
cd <應用根>
.\venv\Scripts\python.exe utils\SaveState.py --all
```

```text
存檔: b30_datas\player\20261207_185747
階段: edited（已排好剪輯配置）
曲目: 50 首
卡片: ok 50/50｜過期 0｜缺 0
素材: ok 50/50｜缺 0｜無來源 0
剪輯配置: ok（main 50）
成片: missing
------------------------------------------------------------
存檔: b30_datas\player\20261207_185742
階段: tuned（已定稿（分數與曲目已生成配置））
曲目: 50 首
卡片: ok 0/50｜過期 0｜缺 50
素材: ok 0/50｜缺 0｜無來源 50
剪輯配置: missing（main 0）
成片: missing
具體缺口: 卡片缺 50 首；50 首沒有指定影片來源
------------------------------------------------------------
存檔: b30_datas\player\20261207_144740
階段: edited（已排好剪輯配置）
曲目: 50 首
卡片: ok 50/50｜過期 0｜缺 0
素材: ok 50/50｜缺 0｜無來源 0
剪輯配置: ok（main 51）
成片: stale
具體缺口: 成片比剪輯配置舊（要重新匯出）
```

`--json` 結構與 spec §2 一致（`schema, save_dir, save_id, stage, stage_label, hint, details, flags, total, cards, videos, counts, lists, edit, export, sources, running, dirty, video_states`，`manifest` 不輸出）；多份 `--all --json` 是單一 JSON 陣列（R9 已修），單份時是物件。逐首證據可重印：

```powershell
.\venv\Scripts\python.exe tests\audit_real_saves.py
```

### A2. `20261207_144740`：16 首卡片過期＝誤報（R1，已修）

初驗時的來源檔 mtime：

| 檔案 | mtime | 與卡片（04:46:47~49）的關係 |
| :-- | :-- | :-- |
| `b30_raw.json` | 2026-12-07 14:47:40.923 | 比卡片舊約 14 小時 |
| `b30_config.json` | 2026-12-07 14:47:40.929 | 比卡片舊約 14 小時 |
| `customization.json`（theme=`mmj`） | 2026-12-06 04:19:58.463 | 比卡片舊約 2.5 天 |
| `b30_config_youtube.json` | 2026-12-07 15:17:15.613 | 比卡片舊 |
| `images/versions_manifest.json` | **2026-12-08 04:46:49.127** | **唯一比 16 張卡片新的來源** |
| `video_configs.json` | 2026-12-08 05:03:32.964 | 卡片之後才存的剪輯配置 |
| `videos/player_Best50.mp4` | 2026-12-07 19:12:17.141 | 比剪輯配置舊 9 小時 51 分 |

16 張被判 stale 的 PNG（50 張 PNG 的 mtime 全在 `04:46:47.659`～`04:46:49.110`，是一批連續生成；「差」＝相對 `versions_manifest.json`）：

| # | 卡片 | PNG mtime | 差 | 初驗判定 |
| --: | :-- | :-- | --: | :-- |
| 1 | Best_8 | 04:46:47.659 | -1.469s | stale |
| 2 | Best_3 | 04:46:47.661 | -1.467s | stale |
| 3 | Best_6 | 04:46:47.667 | -1.460s | stale |
| 4 | Best_5 | 04:46:47.693 | -1.435s | stale |
| 5 | Best_7 | 04:46:47.693 | -1.435s | stale |
| 6 | Best_4 | 04:46:47.703 | -1.425s | stale |
| 7 | Best_2 | 04:46:47.710 | -1.417s | stale |
| 8 | Best_1 | 04:46:47.733 | -1.395s | stale |
| 9 | Best_16 | 04:46:48.012 | -1.115s | stale |
| 10 | Best_9 | 04:46:48.012 | -1.115s | stale |
| 11 | Best_15 | 04:46:48.020 | -1.108s | stale |
| 12 | Best_14 | 04:46:48.023 | -1.105s | stale |
| 13 | Best_13 | 04:46:48.063 | -1.065s | stale |
| 14 | Best_10 | 04:46:48.073 | -1.055s | stale |
| 15 | Best_11 | 04:46:48.083 | -1.045s | stale |
| 16 | Best_12 | 04:46:48.083 | -1.045s | stale |

邊界證據：`Best_19`（04:46:48.182，差 -0.945s）判 **ok**、`Best_17`（04:46:48.223，-0.905s）ok、最後一張 `New_20`（04:46:49.110，-0.017s）ok。
→ 16 不是「16 首內容過期」，而是「這一輪生成中，比 sidecar 早超過 1 秒落盤的張數」。

內容／因果證據（已足以判定誤報）：

1. 三個真正的內容來源（`b30_config.json`、`b30_raw.json`、`customization.json`）全部比卡片舊；唯一較新的 `versions_manifest.json` 是生成流程最後寫的 sidecar。
2. `st_gen_b30_images()` 在整批生成結束後無條件呼叫 `save_version_selection()`（`st_pages/Generate_Pic_Resources.py:98-102`）。
3. 反證：`20261207_185747` 的 `versions_manifest.json` 是 `14:14:56.361`，比該存檔 50 張 PNG（`14:15:21.273`～`14:15:28.646`）**早 25～32 秒**——同一支程式、同樣成功，mtime 關係剛好相反。
4. `versions_manifest.json` 內容 `{"versions": [], "layout": 1}`，版本組合沒有變（`version_selection_changed()` 回 `False`）。
5. 調色盤直方圖（PIL 64×64 RGB、每通道 8 bin、正規化 L1 平均差）：16 stale 與 34 ok 的組中心距離 **0.0009**；同存檔對 `20261207_185747`（default 模板）距離 **0.0359** → 同一批、同一模板畫的。

**初驗結論：16/16 誤報**（慢機器／更多版本變體會中更多；誤報不會自行消失）。
**修正後**：`card_status()` 已不再把 `versions_manifest.json` 的 mtime 當判據；版本組合改用「manifest `artifacts.versions`（上次生成）vs derive 的 `selected_versions`」內容比對。實測 `--all` 與稽核腳本均為 **卡片 50/50 ok、過期 0**，其餘判定不變。
回歸：`tests/test_savestate.py::CardStaleTest::test_versions_manifest_mtime_does_not_mark_cards_stale`、`SelectedVersionsTest`（6 條）。

### A3. `20261207_144740`：成片 stale＝真陽性

- `video_configs.json`：`2026-12-08 05:03:32.964`（main 51 段、intro 1、ending 1）
- `videos/player_Best50.mp4`：`2026-12-07 19:12:17.141`（335 MB）
- 差 35,475.8 秒（約 9 小時 51 分）：改過剪輯配置但沒有重新匯出 → `export.status = stale` 正確（修正後仍是 stale）。
- `main` 51 段 vs 50 首：是 `3069`、`3014` 各出現 2 段，不是判定錯誤。

### A4. `20261207_185747`：edited 正確

| 事實 | mtime |
| :-- | :-- |
| `b30_raw.json` / `b30_config.json` | 2026-12-07 18:57:47.911 / .917 |
| `customization.json`（theme=`default`） | 2026-12-08 05:06:48.275 |
| `b30_config_youtube.json` | 2026-12-08 13:57:26.999 |
| `images/versions_manifest.json` | 2026-12-08 14:14:56.361 |
| `images/background/*.png`（50 張） | 2026-12-08 14:15:21.273～14:15:28.646 |
| `video_configs.json`（main 50） | 2026-12-08 14:17:01.648 |
| `videos/` | 空目錄 → export missing 正確 |

50 張全在來源之後 → cards 50/50 ok；素材 50/50 ok：逐首 `videos/downloads/{id}-{難度}.mp4` 用 `is_artifact_valid` 全部通過（快取索引 43 筆，其餘 7 首走「無索引且 p_index=0 信任舊檔」的既有規則）；`main` 50 → edited；無 mp4 → export missing。

### A5. `20261207_185742`：tuned 正確

只有 `b30_raw.json`／`b30_config.json`／`save_meta.json`（三者 `18:57:43.15x`），沒有 `images/`、`videos/`、`customization.json`、任何抓片索引、`video_configs.json`；raw 與 config 同秒 → tuned；50 首 no_source（無索引可指定來源）→ 階段停在 tuned，吻合。

### A6. 素材判定是否跟著 `global_config.yaml` 的 DOWNLOADER

- 本機 `DOWNLOADER: yt-dlp` → `load_match_songs()` 用 `config_yt` 優先；兩份有索引的存檔來源全是 `YouTube`，50/50 有實際檔案。
- `20261207_185742` 兩份索引都不存在 → 50 首全 `no_source`（不是 missing、沒有崩潰）。
- bilibili 順序由單元測試以 mock 驗證：`DOWNLOADER: "Bilibili"`／`"  BILIBILI  "` 時改讀 `b30_config_bilibili.json`，來源標籤變 `Bilibili`。

## B. 單元測試

位置：`tests/test_savestate.py`（標準庫 `unittest`；pytest 沒裝）。全部用 `tempfile` 造假存檔，素材目錄用 `derive(..., downloads_dir=<暫存>)`、快取索引傳 `{}`、`read_global_config` 用 mock 固定，**不碰真實 `b30_datas/` 與 `videos/downloads`**。

```powershell
$env:PYTHONIOENCODING='utf-8'
cd <應用根>
.\venv\Scripts\python.exe -m unittest discover tests -v
```

最近結果（連跑 3 次皆同）：

```text
Ran 52 tests in 0.571s
OK
```

覆蓋對照：

| 主題 | 測試 |
| :-- | :-- |
| 七種階段 | `StageTest`：empty / uploaded / tuned / cards_ready / videos_ready / edited / exported＋`test_raw_newer_than_config_is_not_tuned`、`test_export_stale_when_config_newer_than_film` |
| stale 判定（R1 後） | `CardStaleTest`：舊→stale、新→ok、0 字節→missing、customization 新→stale、1 秒容差、**`test_versions_manifest_mtime_does_not_mark_cards_stale`** |
| 版本組合內容比對（R1 新行為） | `SelectedVersionsTest`：`test_refresh_records_versions_artifact`、`test_same_versions_keeps_cards_ok`、`test_changed_versions_marks_all_cards_stale`、`test_single_selected_version_does_not_force_stale`、`test_recorded_signature_needs_two_versions`、`test_no_signature_does_not_force_stale` |
| manifest 保留失敗原因／時間戳（R6） | `test_refresh_manifest_preserves_failure_reason_and_timestamps`、`test_record_song_results_roundtrip`、`test_refresh_manifest_is_dry_run_when_write_false` |
| run 鎖（R9 heartbeat） | `test_begin_run_sets_both_stamps_and_locks`、`test_both_stamps_stale_unlocks`、**`test_heartbeat_new_started_old_still_running`**、`test_run_within_stale_window_still_running`、`test_malformed_stamps_is_not_running`、`test_started_valid_but_heartbeat_malformed_uses_started`、`test_end_run_clears_lock` |
| 素材來源 | `VideoSourceTest`：無索引→no_source、yt／bi 切換、大小寫空白正規化、有來源但無檔→missing |
| 成片語義（R4／R5） | `ExportSafetyTest`：**`test_export_ignores_segment_mp4_without_username`**、**`test_export_without_video_config_is_missing`**、`test_export_missing_when_video_config_has_empty_main` |
| 原始成績比配置新（R7） | `ConfigOutdatedTest`：`test_config_older_than_raw_marks_cards_stale_and_blocks_stage`、`test_config_outdated_without_cards_only_updates_details`、`test_same_second_raw_config_is_tuned` |
| manifest 併發（R3） | `ManifestConcurrencyTest`：**`test_concurrent_record_song_results_keeps_both`**（兩執行緒×20 首×5 輪）、`test_update_run_and_record_do_not_clobber_each_other` |
| CLI JSON（R9） | `CliJsonTest`：**`test_all_json_is_single_json_array`**、`test_single_json_is_object_not_array`、`test_all_json_ignores_non_save_directories` |
| 設計取捨／殘留 | `ObservedBehaviourTest`：`test_stage_can_be_edited_while_cards_stale`、`test_edit_state_ignores_card_mtime`、`test_edit_state_stale_when_scores_newer_than_timeline`；`ResidualRiskTest`：`test_single_reason_field_is_still_shared_between_card_and_video`、`test_corrupted_manifest_degrades_without_crash` |

隔離證據：跑 dry-run＋52 條測試前後，真實存檔 189 個檔案的「路徑|大小|mtime(UTC ticks)」快照完全相同；沒有新增 `save_manifest.json`、沒有 `*.tmp`。另附 `tests/audit_real_saves.py`（只讀稽核腳本，檔名不符 `test_*`，不會被 unittest 收集）。

## C. 風險清單與修正狀態

| # | 嚴重度 | 狀態 | 摘要 |
| :-- | :-- | :-- | :-- |
| R1 | 高 | **已修** | versions_manifest mtime 造成卡片 stale 誤報 → 改內容簽章比對 |
| R2 | 中 | 未修 | `customization.json` mtime 雙向失真（套模板 `copy2` 保留模板 mtime；存檔又會 bump） |
| R3 | 高 | **已修** | manifest 讀-改-寫無鎖、並行掉結果 → 加 `_MANIFEST_LOCK` |
| R4 | 低 | **已修** | `derive()` 沒傳 username 時把逐段 mp4 當成片 → 只認 `*_Best50.mp4` |
| R5 | 低 | **已修** | 無 `video_configs.json` 也判 exported → 現在一律 missing |
| R6 | 低 | **已修** | `refresh_manifest` 清掉 `card_at`／`video_at` → 現在保留 |
| R7 | 中 | **已修** | 重上傳 raw、config 未重生時畫面無聲 → `config_outdated` 全卡 stale＋details，且下游階段全部要求 tuned |
| R8 | 低 | 未修（設計取捨） | `edited` 可與 `cards_stale` 並存；hint 不加重警告 |
| R9 | 低 | **已修** | `--all --json` 不是合法單一 JSON；run 鎖只看 started → 陣列輸出＋取 `max(heartbeat, started)` |
| R10 | 低 | 未修（設計取捨） | run 鎖不看 pid；`begin_run` 不防重入；崩潰後最多鎖 15 分鐘 |
| R11 | 低 | 未修（本輪未列） | manifest 每首歌只有一個 `reason`，卡片／素材兩條產出線共用（素材成功會清掉卡片失敗原因） |

### 修正後逐條複驗（對 commit `7c0456f`）

- **R1 已修且有效**：`card_status()` 只比 `b30_config.json`／`b30_raw.json`／`customization.json`；版本變更改由 `derive(selected_versions=...)` 與 `manifest["artifacts"]["versions"]` 內容比對（兩邊都 >=2 版且集合不同才全體 stale）。真實 `20261207_144740`：卡片 50/50 ok、過期 0；以真實存檔副本（`185747`，versions=`CN/INT/JP`）端到端驗：同組 0 stale、換組 50 stale、只選 1 版 0 stale，details 出「三服版本組合換了：卡片要按新版本重畫」。注意：`SaveChips`／舊頁／CLI 的 `derive()` 沒傳 `selected_versions`，這條判斷目前只在有傳的入口（T1 的 `2_Prepare.py` L250／L485）生效，跨頁的 chips banner 不會顯示版本過期。
- **R3 已修且有效**：`_MANIFEST_LOCK`（RLock）包住 `record_song_results`／`refresh_manifest`／`begin_run`／`update_run`／`end_run`，並在鎖內重讀。兩執行緒各 20 首×5 輪後 40 首全在；心跳與逐首結果併發互不覆蓋。
- **R4／R5 已修且有效**：成片只認 `*_Best50.mp4`（上層 `videos/`、非遞迴），沒傳 username 也一樣；`edit missing` 或無有效 `video_configs.json` 時 export 一律 missing。
- **R6 已修且有效**：`refresh_manifest` 保留 `reason`＋`card_at`／`video_at`（測試斷言磁碟內容）。
- **R7 已修且有效**：`config_outdated`（raw 比 config 新）→ 全部「ok」卡片轉 stale、details 出「原始成績比配置新：要重新生成配置，否則分數對不上」，且 `tuned/cards_ready/videos_ready/edited/exported` 全部要求 tuned 成立；同秒容差仍成立。
- **R9 已修且有效**：`--all --json` 對兩份存檔輸出可 `json.loads` 的陣列、單份輸出物件；`begin_run` 同時寫 heartbeat；「started 30 分鐘前、heartbeat 剛剛」仍算 running（長批次不被誤判死亡）。
- **額外發現（不在 lead 清單裡的改動，已驗證）**：`edit_state()` 這輪也改了——不再比卡片 PNG mtime，改比 `data_file` 與素材。我以 `test_edit_state_ignores_card_mtime`、`test_edit_state_stale_when_scores_newer_than_timeline` 把這個行為釘住；它會讓 R8 的形狀變成「時間軸比新分數還新時才會 edited＋卡片 stale」，屬合理修正。
- **小瑕疵（不影響判定，未動）**：`card_status()` docstring 仍寫「PNG 比……（分數/曲目、樣式、版本組合）都舊」，但版本組合已移到 `derive` 比內容；`read_sources()` 仍記錄 `versions_manifest.json` 的 mtime（只作資訊，不參與判定）。`refresh_manifest()` 沒有 `selected_versions` 參數，`2_Prepare.py:391` 刷新時不帶版本 → manifest 內的 `stage/details` 可能少記版本過期（頁面本身仍用有帶版本的 state）。

## D. 未驗證／限制

1. 沒有對真實存檔執行 `--write`（依指示），manifest 寫回只在假存檔與「真實存檔副本」上驗證；真實存檔目前都還沒有 `save_manifest.json`。
2. 沒有把 16 張卡片重畫做像素級比對。內容證據是「同批 mtime 連續、三個內容來源都更舊、sidecar 內容未變、同模板調色盤距離 0.0009」；要 100% 確認內容正確仍需人工抽查或重畫比對。
3. 沒有驗證 bilibili 真實下載（本機 `DOWNLOADER: yt-dlp`、無 bilibili 憑證），只 mock 驗證選檔順序。
4. 沒有跑 Streamlit UI／AppTest／頁面導航（屬 T1 範圍），只驗 SaveState 純函式判定與 CLI；`2_Prepare` 傳 `selected_versions` 的整合只以真實存檔副本驗到 `derive` 層。
5. `version_selected` 造成的全體 stale 只在「有傳 `selected_versions` 的入口」生效（見 C 段 R1 複驗）；`SaveChips` 等未傳的入口不會顯示版本過期。
6. 沒有實際重新匯出影片來驗證 export mtime 邊界（R4 只有單元測試）。
7. 沒有驗證多進程（兩個 Streamlit process）同時操作同一存檔；R3 只涵蓋同進程多執行緒（這已是 T1 的實際用法）。
8. 本報告釘的是 commit `7c0456f` 的 `SaveState.py`（blob `4e4e7d1`）。若之後再改，需重跑 `python -m unittest discover tests -v` 與 `--all`。

## E. 重跑方式

```powershell
$env:PYTHONIOENCODING='utf-8'
cd <應用根>

# 1) 真實存檔 dry-run（不寫檔；--write 不要用在真實存檔上）
.\venv\Scripts\python.exe utils\SaveState.py --all
.\venv\Scripts\python.exe utils\SaveState.py --save b30_datas/player/20261207_144740 --json
.\venv\Scripts\python.exe utils\SaveState.py --all --json      # 應為單一 JSON 陣列

# 2) 只讀稽核：來源 / 卡片 / 批次 mtime / 下載檔證據
.\venv\Scripts\python.exe tests\audit_real_saves.py

# 3) 單元測試（52 條，全離線）
.\venv\Scripts\python.exe -m unittest discover tests -v
```

## F. 附件

- `tests/test_savestate.py`：52 條離線單元測試（含修正後回歸）。
- `tests/audit_real_saves.py`：三份真實存檔的只讀稽核（印 mtime 表與下載檔證據）。
- 註：`tests/` 在 `.gitignore`（第 192 行），lead commit 時需 `git add -f tests/` 或調整 `.gitignore`。

## G. Lead 後續補充（2026-12-08 晚，複驗後追加）

複驗結論之後又做了三處收尾，與本報告的關係：

1. **R11（卡片／素材共用一個 reason）已修**：manifest 改記 `card_reason` / `video_reason`，
   共用 `reason` 只保留「目前還存在的那個原因」給舊讀法；素材成功不再清掉卡片的失敗原因。
   `tests/test_savestate.py::ResidualRiskTest` 已改成斷言新語義（52 條仍全綠）。
2. **版本過期判定補上其他入口**：`SaveChips.render_state_banner()` 現在會傳
   `selected_versions_for(save_paths)`（只有當這組 session 選擇確實屬於這份存檔時才傳），
   所以頁首橫幅與舊頁也看得到「版本組合換了要重畫」。`refresh_manifest()` 也加了
   同名可選參數，準備頁收尾時會帶。
3. **`edit_state()` 不再比卡片 PNG mtime** 是本輪有意改動：換模板／重畫卡片不需要重排時間軸
   （出片前會重烘底圖）；只有曲目資料或影片素材變新才判 stale。端到端驗證確認「補 3 張卡」
   之後階段仍為「已排好剪輯配置」。
4. `tests/` 的忽略規則已從 `.gitignore` 移除（改為只忽略 `tests/**/__pycache__/`、`tests/tmp/`），
   測試進版控。
