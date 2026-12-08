"""三服定數版本選擇器的純邏輯（C2 由凍結舊倉庫 `utils/VersionPicker.py` 搬入，拔掉 UI）。

只留資料層函式；`render_version_picker`（畫選擇器與覆蓋率面板）不搬，P5 用 NiceGUI 重寫。
回傳值語義與原版一致：只有「模板吃三服對比面板」且「至少選了兩版」時才回 list，
否則回 None —— 呼叫端據此決定要傳 version_columns 給生成函式還是走單一版面。

簽名變更（原 UI 的 session_state 改成呼叫端傳入的顯式參數）：
- `selected_versions()` → `selected_versions(state=None)`：
  `state` 是呼叫端傳入的映射（普通 dict 或 UI 的 session_state 都行），鍵為
  `version_ref` / `version_cmp1` / `version_cmp2`；省略時視同三個都沒選。
- `selected_versions_for(save_paths)` → `selected_versions_for(save_paths, state=None)`：
  除上述三個鍵外，還會檢查 `state["_version_ref_sync_token"]` 是否等於
  `selection_token(save_paths)`；對不上就回 None（避免把上一份存檔的選擇帶進來）。
- 其餘（`load_song_indexes`、`version_coverage`、`selection_token`、`read_region`）簽名不變。

依賴：`core.page_utils`／`core.paths`／`core.variables`／`core.music_meta` 在模組層；
`core.image_utils`（`positive_constant`）由並行搬遷的 C2 同波 agent 建立，所以放在函式內
延遲 import，搬遷期間模組層仍可 import。
"""
from __future__ import annotations

import os

from core.music_meta import _load_optional_json
from core.page_utils import (build_song_indexes, load_config, lookup_song_fields,
                             read_save_meta, record_levels)
from core.paths import resolve_data_path
from core.variables import (intl_music_info_path, jp_music_info_path,
                            music_info_path)

VERSION_LABELS = {"CN": "国服", "JP": "日服", "INT": "国际服"}
# 只有這兩個模板會畫「定数变动」三欄面板；其他模板選了對比也沒有欄位可放
VERSION_AWARE_THEMES = ("default", "custom_default")

# 版本選擇在呼叫端狀態映射裡的三個資料鍵（舊版就是這三個 session_state 鍵，勿改名：
# 換頁後要沿用同一份選擇）
VERSION_STATE_KEYS = ("version_ref", "version_cmp1", "version_cmp2")
# 「這份選擇屬於哪份存檔」的同步記號鍵
VERSION_SYNC_TOKEN_KEY = "_version_ref_sync_token"


def load_song_indexes():
    """三服曲庫索引。曲庫還沒載好時回 None（呼叫端要能處理「還不能選版本」）。"""
    try:
        return build_song_indexes(
            load_config(resolve_data_path(music_info_path), use_cache=True) or [],
            load_config(resolve_data_path(jp_music_info_path), use_cache=True) or [],
            _load_optional_json(resolve_data_path(intl_music_info_path)) or [],
        )
    except Exception:
        return None


def version_coverage(songs, indexes):
    """每一服有幾首查得到定數。口徑必須與真正渲染時一致：CN 按 id、
    日服/國際服按曲名，不能這裡按曲名、下面按 id 各算一套。
    """
    from core.image_utils import positive_constant

    stats = {"CN": 0, "JP": 0, "INT": 0}
    for item in songs or []:
        _, levels = lookup_song_fields(
            item.get("id"), item.get("song_name") or "",
            item.get("level_index"), indexes,
        )
        stored = record_levels(item)
        for key in stats:
            if positive_constant(levels.get(key) or stored.get(key)) is not None:
                stats[key] += 1
    return stats


def selected_versions(state=None):
    """目前三個選擇框的值（依序：基準、對比1、對比2，已去掉空值）。

    state：呼叫端傳入的狀態映射（dict 或 UI 的 session_state）；原版直接讀
    st.session_state，現在改由呼叫端決定狀態存哪裡。
    """
    state = state or {}
    return [v for v in (state.get("version_ref"),
                        state.get("version_cmp1"),
                        state.get("version_cmp2")) if v]


def selection_token(save_paths):
    """這份存檔的版本選擇「屬於誰」的識別（沿用舊 Step 2 的 (username, save_id, region) 形狀）。"""
    region = read_region(save_paths)
    save_dir = os.path.dirname(save_paths.get("meta_file", ""))
    return (os.path.basename(os.path.dirname(save_dir)),
            os.path.basename(save_dir), region)


def selected_versions_for(save_paths, state=None):
    """目前狀態裡的版本選擇——但只有當它確實屬於這份存檔時才回。

    頁首橫幅、側欄這種「沒有選擇器」的地方要用它：把上一份存檔留下的三個鍵
    直接丟進 derive，會讓剛切過來的存檔莫名被判「版本組合換了 → 全部卡片過期」。
    state 需含 VERSION_STATE_KEYS 與 VERSION_SYNC_TOKEN_KEY；原版直接讀 st.session_state。
    """
    state = state or {}
    if state.get(VERSION_SYNC_TOKEN_KEY) != selection_token(save_paths):
        return None
    return selected_versions(state) or None


def read_region(save_paths):
    meta = read_save_meta(save_paths.get("meta_file")) or {}
    region = meta.get("region")
    return region if region in ("CN", "INT", "JP") else ""
