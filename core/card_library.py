"""舊 B50 小卡庫與版本快照。

用途：
  - B50 資料過時、需要重建存檔時，把舊存檔的主軌片段（含評論／樣式／貼圖／入出點）
    轉成「小卡」存進**新存檔**，讓它不隨舊存檔被丟掉；
  - 4-1 可以由小卡庫把小卡插回時間軸（成為 Other_N 卡）；
  - 同時保留舊版 b30_config 快照，讓 4-1 能切換「用舊版 B50 還是新版 B50」。

檔案（都在存檔目錄）：
  card_library.json     小卡庫
  b30_config_v1.json    重建前的舊 B50；目前的是 b30_config.json（= 新版）
"""

import copy
import json
import os
from datetime import datetime

from core.paths import (
    DEFAULT_SAVE_ROOT,
    get_user_base_dir,
    is_save_id,
    load_config,
    save_config,
)

CARD_FILE = "card_library.json"
SNAPSHOT_V1 = "b30_config_v1.json"
CURRENT_B30 = "b30_config.json"

# 搬到新片段時要保留的編輯欄位（成績本身與底圖路徑由新版本重建）
_EDIT_FIELDS = (
    "text", "text_segments", "text_style", "overlay_images",
    "start", "end", "duration", "video", "main_image", "is_other_card",
)


def cards_path(save_dir: str) -> str:
    return os.path.join(save_dir, CARD_FILE)


def load_cards(save_dir: str) -> list:
    path = cards_path(save_dir)
    if not os.path.exists(path):
        return []
    data = load_config(path, use_cache=False)
    if isinstance(data, dict):
        cards = data.get("cards")
        return cards if isinstance(cards, list) else []
    return data if isinstance(data, list) else []


def list_cards(save_paths) -> list:
    """由存檔路徑組（`core.paths.get_data_paths` 的回傳）取出小卡庫清單。

    目錄推導只認存檔內既有的路徑鍵（meta_file → video_config → data_file），與
    `core.save_state.save_dir_of` 同一口徑；UI／cli 不必自己 dirname 再拼。
    檔案不存在或內容壞掉時 `load_cards` 已回空清單／拋出真錯誤，這裡不加猜測。
    """
    save_dir = ""
    if not isinstance(save_paths, dict):
        return []
    for key in ("meta_file", "video_config", "data_file"):
        value = str((save_paths or {}).get(key) or "").strip()
        if value:
            save_dir = os.path.dirname(value)
            break
    if not save_dir:
        return []
    return load_cards(save_dir)


def save_cards(save_dir: str, cards: list) -> None:
    os.makedirs(save_dir, exist_ok=True)
    save_config(cards_path(save_dir), {"schema": 1, "cards": cards})


def clip_to_card(clip: dict, origin_save: str, label: str = "OLD") -> dict:
    """把一條主軌片段轉成小卡（保留完整編輯內容，clip_id 之後再由插入時重給）。"""
    saved = {}
    for key in _EDIT_FIELDS:
        if key in clip:
            saved[key] = copy.deepcopy(clip[key])
    saved["clip_id"] = str(clip.get("clip_id") or "")
    saved["song_name"] = str(clip.get("song_name") or "")
    saved["id"] = clip.get("id")
    saved["level_index"] = clip.get("level_index")
    return {
        "card_id": f"{label}_{datetime.now().strftime('%Y%m%d%H%M%S%f')[:18]}",
        "label": label,
        "origin_save": str(origin_save or ""),
        "created": datetime.now().isoformat(timespec="seconds"),
        "song_id": clip.get("id"),
        "level_index": clip.get("level_index"),
        "song_name": str(clip.get("song_name") or ""),
        "clip": saved,
    }


def _card_key(card: dict) -> tuple:
    if str(card.get("label") or "") == "OTHER":
        clip = card.get("clip") or {}
        cid = str(clip.get("clip_id") or "")
        if cid:
            return ("OTHER", str(card.get("origin_save") or ""), cid)
    return (str(card.get("origin_save") or ""), str(card.get("song_id")), str(card.get("level_index")))


def collect_other_cards(save_dir: str, video_config: dict) -> int:
    """把本存檔主軌上的 Other_* 片也存一份進小卡庫（含評論／貼圖等），回傳新增張數。"""
    main = (video_config or {}).get("main") or []
    origin = os.path.basename(os.path.abspath(save_dir))
    incoming = []
    for clip in main:
        if not isinstance(clip, dict):
            continue
        cid = str(clip.get("clip_id") or "")
        if not (cid.lower().startswith("other") or clip.get("is_other_card")):
            continue
        incoming.append(clip_to_card(clip, origin, label="OTHER"))
    if not incoming:
        return 0
    save_cards(save_dir, merge_cards(load_cards(save_dir), incoming))
    return len(incoming)


def merge_cards(existing: list, incoming: list) -> list:
    """同一份來源存檔、同一首歌只留一張（重新遷移時不會愈積愈多）。"""
    merged = []
    seen = set()
    for card in list(incoming or []) + list(existing or []):
        key = _card_key(card)
        if key in seen:
            continue
        seen.add(key)
        merged.append(card)
    return merged


def cards_from_main(main_clips: list, origin_save: str) -> list:
    cards = []
    for clip in main_clips or []:
        if not isinstance(clip, dict) or clip.get("is_transition"):
            continue
        if not (clip.get("id") or clip.get("song_name")):
            continue
        cards.append(clip_to_card(clip, origin_save))
    return cards


def list_saves(username: str) -> list:
    # root 顯式傳入 core.paths 的預設存檔根（b30_datas）；相對語義沿用舊版存檔格式，
    # 由 cli 進場時 enter_data_root() 對齊資料根（core/paths.py 的既定過渡策略）。
    base = get_user_base_dir(username, root=DEFAULT_SAVE_ROOT)
    if not os.path.isdir(base):
        return []
    found = []
    for name in os.listdir(base):
        full = os.path.join(base, name)
        if os.path.isdir(full) and is_save_id(name):
            found.append(full)
    found.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return found


def migrate_from_previous_save(username: str, new_save_dir: str) -> dict:
    """把「上一份存檔」的主軌片段搬成小卡、並留下舊版 B50 快照。

    回傳統計：{"source_save": ..., "cards": n, "snapshot": bool}
    """
    result = {"source_save": None, "cards": 0, "snapshot": False}
    new_dir = os.path.abspath(new_save_dir)
    previous = None
    for save_dir in list_saves(username):
        if os.path.abspath(save_dir) == new_dir:
            continue
        previous = save_dir
        break
    if not previous:
        return result

    result["source_save"] = os.path.basename(previous)
    prev_config = load_config(os.path.join(previous, "video_configs.json"), use_cache=False)
    prev_main = (prev_config or {}).get("main") or []
    incoming = cards_from_main(prev_main, os.path.basename(previous))
    # 舊存檔自己的小卡也一起帶過來
    incoming += load_cards(previous)
    if incoming:
        merged = merge_cards(load_cards(new_dir), incoming)
        save_cards(new_dir, merged)
        result["cards"] = len(incoming)

    prev_b30 = os.path.join(previous, CURRENT_B30)
    snapshot_path = os.path.join(new_dir, SNAPSHOT_V1)
    if os.path.exists(prev_b30) and not os.path.exists(snapshot_path):
        try:
            data = load_config(prev_b30, use_cache=False)
            save_config(snapshot_path, data)
            result["snapshot"] = True
        except Exception as exc:
            print(f"[CardLibrary] 舊版 B50 快照寫入失敗：{exc}")
    return result


def list_b50_versions(save_dir: str) -> list:
    """可用來切換的 B50 版本：[{version, path, label, mtime}]"""
    versions = []
    current = os.path.join(save_dir, CURRENT_B30)
    if os.path.exists(current):
        versions.append({
            "version": "current", "path": current, "label": "新版（目前）",
            "mtime": os.path.getmtime(current),
        })
    v1 = os.path.join(save_dir, SNAPSHOT_V1)
    if os.path.exists(v1):
        versions.append({
            "version": "v1", "path": v1, "label": "旧版（重建前）",
            "mtime": os.path.getmtime(v1),
        })
    return versions


def next_other_clip_id(existing_ids) -> str:
    used = {str(x) for x in (existing_ids or [])}
    n = 1
    while f"Other_{n}" in used:
        n += 1
    return f"Other_{n}"


def card_to_clip(card: dict, existing_ids, default_duration: int = 10) -> dict:
    """把小卡還原成一條可插入主軌的片段（Other_N）。"""
    saved = dict(card.get("clip") or {})
    clip = {
        "clip_id": next_other_clip_id(existing_ids),
        "is_other_card": True,
        "id": card.get("song_id"),
        "level_index": card.get("level_index"),
        "song_name": card.get("song_name") or saved.get("song_name") or "",
        "video": saved.get("video") or "",
        "main_image": saved.get("main_image") or "",
        "full_image": "",
        "text": saved.get("text") or "",
        "text_style": copy.deepcopy(saved.get("text_style") or {}),
        "overlay_images": copy.deepcopy(saved.get("overlay_images") or []),
        "start": int(saved.get("start") or 0),
        "end": int(saved.get("end") or (int(saved.get("start") or 0) + int(saved.get("duration") or default_duration))),
        "duration": int(saved.get("duration") or default_duration),
    }
    if isinstance(saved.get("text_segments"), list) and saved["text_segments"]:
        clip["text_segments"] = copy.deepcopy(saved["text_segments"])
    return clip
