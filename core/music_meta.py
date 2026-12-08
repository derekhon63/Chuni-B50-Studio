"""曲庫 meta 的純資料查詢（不碰 UI、不從本檔位置推路徑）。

從舊 `utils/DataUtils.py` 只搬出 `cn_version_titles()` 與它真正需要的私有輔助
（2026-12-08），其他 DataUtils 功能沒有一起搬進來：

- `cn_version_titles()`：落雪 version 整數 -> 版本標題（'CHUNITHM VERSE'）。
- `_load_optional_json()`：讀「可能不存在」的 JSON，缺失回 None，不讓呼叫方炸。

`cn_song_meta_path` 常數留在 `core.variables`（常量唯一來源）。它是相對路徑；
舊版靠「進場先 chdir 到資料根」讓相對路徑成立，這裡改成用 `core.paths.DATA_ROOT`
顯式解析，呼叫端不必先切 cwd。

不 import streamlit / nicegui / utils（tests/test_no_ui_imports.py 會擋）。
"""
from __future__ import annotations

import os

from core.paths import DATA_ROOT, load_config
from core.variables import cn_song_meta_path


def _resolve_data_path(path):
    """把 core.variables 的相對資料路徑接到 core.paths.DATA_ROOT；絕對路徑原樣回傳。"""
    if not path or os.path.isabs(path):
        return path
    return os.path.normpath(os.path.join(DATA_ROOT, path))


def _load_optional_json(filepath, use_cache=True):
    """读一份可能不存在的曲库；缺失只意味着少几个筛选项，不该让建档失败。"""
    try:
        if filepath and os.path.exists(filepath):
            return load_config(filepath, use_cache=use_cache)
    except Exception as e:
        print(f"[!] 读取曲库 {filepath} 失败: {e}")
    return None


def cn_version_titles():
    """落雪 version 整数 -> 版本标题（'CHUNITHM VERSE'）。这份表 song/list 有、本地曲库没有。"""
    meta = _load_optional_json(_resolve_data_path(cn_song_meta_path)) or {}
    return {entry["version"]: entry["title"] for entry in meta.get("versions") or [] if entry.get("version") is not None}
