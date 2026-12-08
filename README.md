# chu-gen-v2（重構中）

把 CHUNITHM 的 Best 30 / New 20 成績做成展示影片的工具。原本是 `chu-gen-videob30`（上游
`mai-gen-videob50` 的 fork），現在正在把外殼從 Streamlit 換成 NiceGUI，並把功能抽成可獨立執行的 CLI。

**這份是施工狀態，不是使用說明。目前不能出片。**

## 目前狀態

| 項目 | 狀態 |
|---|---|
| 引擎 `utils/` | 已隨倉庫過來，尚未搬進 `core/`；其中 12 個模組仍 import streamlit，待拔 |
| 舊外殼 `st_pages/`、`st_app.py` | 已從本倉庫刪除，不再維護 |
| 新外殼 `app_ui/`、入口 `app.py`、`cli.py` | 尚未建立 |
| 測試 | 只剩 `tests/test_savestate.py` 與 `tests/audit_real_saves.py` |
| 可執行 | 無 |

## 動手前

先讀 `docs/HANDOFF_20261208_nicegui.md`：方案、六階段驗收、坑、未決問題都在裡面。

舊版（可出片、已凍結只讀）在同層目錄 `chu-gen\`，需要對照舊頁邏輯時去那裡看，不要在裡面改。

## 授權

MIT，原始版權 Nickbit & MetallicAllex，見 `LICENSE`。本專案源自
[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)（MIT）。

遊戲曲繪、封面等素材不隨本倉庫分發。
