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
from core.variables import (
    LEVEL_LABELS,
    cn_song_meta_path,
    intl_music_info_path,
    jp_music_info_path,
    music_info_path,
)

_CATALOG_CACHE: dict = {"sig": None, "by_title": {}, "lower_map": {}, "titles": []}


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


def _parse_const(value) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _file_sig(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _load_song_catalog() -> dict:
    """合併三服本地曲庫為按曲名索引的快取（檔案 mtime/size 變動時自動重載）。"""
    cn_path = _resolve_data_path(music_info_path)
    intl_path = _resolve_data_path(intl_music_info_path)
    jp_path = _resolve_data_path(jp_music_info_path)
    sig = (_file_sig(cn_path), _file_sig(intl_path), _file_sig(jp_path))
    if _CATALOG_CACHE["sig"] == sig and _CATALOG_CACHE["by_title"]:
        return _CATALOG_CACHE

    by_title: dict[str, dict] = {}

    def ensure_entry(title: str, artist: str = "") -> dict:
        entry = by_title.get(title)
        if entry is None:
            entry = {"title": title, "artist": "", "levels": {}}
            by_title[title] = entry
        if artist and not entry["artist"]:
            entry["artist"] = artist
        return entry

    def set_level(entry: dict, level_idx: int, region: str, val) -> None:
        num = _parse_const(val)
        if num is None:
            return
        slot = entry["levels"].setdefault(level_idx, {"CN": None, "INT": None, "JP": None})
        slot[region] = num

    for song in _load_optional_json(cn_path) or []:
        if not isinstance(song, dict):
            continue
        title = str(song.get("title") or "").strip()
        if not title:
            continue
        entry = ensure_entry(title, str(song.get("artist") or "").strip())
        for diff in song.get("difficulties") or []:
            if isinstance(diff, dict) and diff.get("difficulty") is not None:
                try:
                    idx = int(diff["difficulty"])
                except (TypeError, ValueError):
                    continue
                set_level(entry, idx, "CN", diff.get("level_value"))

    for song in _load_optional_json(intl_path) or []:
        if not isinstance(song, dict):
            continue
        title = str(song.get("title") or "").strip()
        if not title:
            continue
        entry = ensure_entry(title, str(song.get("artist") or "").strip())
        for label, val in (song.get("difficulty") or {}).items():
            idx = LEVEL_LABELS.get(str(label).upper())
            if idx is not None:
                set_level(entry, idx, "INT", val)

    for song in _load_optional_json(jp_path) or []:
        if not isinstance(song, dict):
            continue
        meta = song.get("meta")
        if not isinstance(meta, dict):
            continue
        title = str(meta.get("title") or "").strip()
        if not title:
            continue
        entry = ensure_entry(title, str(meta.get("artist") or "").strip())
        for label, info in (song.get("data") or {}).items():
            idx = LEVEL_LABELS.get(str(label).upper())
            if idx is not None and isinstance(info, dict):
                set_level(entry, idx, "JP", info.get("const"))

    lower_map = {t.casefold(): t for t in by_title}
    titles = sorted(by_title.keys(), key=lambda s: s.casefold())
    _CATALOG_CACHE.update({"sig": sig, "by_title": by_title, "lower_map": lower_map, "titles": titles})
    return _CATALOG_CACHE


def list_song_titles() -> list[str]:
    """回傳三服合併後的全部曲名（依大小寫無關排序，供 UI 自動補全使用）。"""
    return list(_load_song_catalog()["titles"])


def resolve_save_region(save_paths: dict | None, fallback: str = "CN") -> str:
    """從存檔 meta_file 讀取本服區服（CN / INT / JP）；讀不到時退回 fallback。"""
    from core.page_utils import VALID_REGIONS, read_save_meta

    meta = read_save_meta((save_paths or {}).get("meta_file")) or {}
    region = str(meta.get("region") or "").upper()
    if region in VALID_REGIONS:
        return region
    fb = str(fallback or "").upper()
    return fb if fb in VALID_REGIONS else "CN"


def lookup_song_manual_defaults(song_name: str, level_index: int, region: str = "CN") -> dict | None:
    """依曲名與難度查詢手動填寫預設值：優先取本服定數，沒有則回退日服。"""
    key = str(song_name or "").strip()
    if not key:
        return None
    catalog = _load_song_catalog()
    by_title = catalog["by_title"]
    entry = by_title.get(key)
    if entry is None:
        canon = catalog["lower_map"].get(key.casefold())
        entry = by_title.get(canon) if canon else None
    if entry is None:
        return None

    reg = str(region or "CN").upper()
    slot = entry["levels"].get(int(level_index)) or {}
    chosen_level = None
    chosen_region = None
    for cand in (reg, "JP"):
        val = slot.get(cand)
        if val is not None:
            chosen_level = val
            chosen_region = cand
            break

    return {
        "title": entry["title"],
        "artist": entry["artist"],
        "level": chosen_level,
        "level_region": chosen_region,
        "available_levels": sorted(entry["levels"].keys()),
    }
