"""
TimelineUtils.py - Step 4-1 時間軸編輯器純資料操作輔助函式
（片頭/片尾頁增刪改、主曲目片段增刪排序、總時長統計）
"""

import os
import time
from typing import Optional

from utils.PageUtils import parse_oped_text_markers, record_levels
from utils.PathUtils import is_artifact_valid
from utils.Variables import REVERSE_LEVEL_LABELS


def _default_oped_page(section: str, order: int = 1) -> dict:
    return {
        "id": f"{section}_{order}",
        "duration": 10,
        "text": "",
        "bg_page": False,
        "no_overlay": False,
        "no_sound": False,
    }


def _renumber_oped_ids(items: list, section: str) -> None:
    for i, item in enumerate(items, 1):
        item["id"] = f"{section}_{i}"


def ensure_oped_sections(video_config: dict) -> dict:
    """確保 video_config 含有 intro / ending / main 欄位且格式合法。"""
    if not isinstance(video_config, dict):
        return video_config
    for section in ("intro", "ending"):
        items = video_config.get(section)
        if not isinstance(items, list) or not items:
            video_config[section] = [_default_oped_page(section, 1)]
        else:
            _renumber_oped_ids(items, section)
    if not isinstance(video_config.get("main"), list):
        video_config["main"] = []
    return video_config


def apply_oped_markers(item: dict) -> dict:
    """依文字中的 [静音] / [无底图] 內聯標記同步 no_sound / no_overlay。"""
    _, flags = parse_oped_text_markers(item.get("text", ""))
    if flags is not None:
        item["no_overlay"] = flags["no_overlay"]
        item["no_sound"] = flags["no_sound"]
    return item


def add_oped_page(
    video_config: dict,
    section: str,
    insert_at: Optional[int] = None,
    duration: int = 10,
    text: str = "",
) -> int:
    """新增一頁片頭或片尾，回傳新頁索引。"""
    ensure_oped_sections(video_config)
    items = video_config[section]
    new_item = _default_oped_page(section, len(items) + 1)
    new_item["duration"] = int(duration)
    new_item["text"] = text
    apply_oped_markers(new_item)
    if insert_at is None or insert_at < 0 or insert_at > len(items):
        items.append(new_item)
        new_idx = len(items) - 1
    else:
        items.insert(insert_at, new_item)
        new_idx = insert_at
    _renumber_oped_ids(items, section)
    return new_idx


def delete_oped_page(video_config: dict, section: str, idx: int) -> int:
    """刪除指定片頭/片尾頁（至少保留 1 頁），回傳新的選中索引。"""
    ensure_oped_sections(video_config)
    items = video_config[section]
    if len(items) <= 1 or not (0 <= idx < len(items)):
        return max(0, min(idx, len(items) - 1))
    items.pop(idx)
    _renumber_oped_ids(items, section)
    return min(idx, len(items) - 1)


def move_oped_page(video_config: dict, section: str, idx: int, delta: int) -> int:
    """上移或下移指定片頭/片尾頁，回傳移動後索引。"""
    ensure_oped_sections(video_config)
    items = video_config[section]
    target = idx + delta
    if 0 <= idx < len(items) and 0 <= target < len(items):
        items[idx], items[target] = items[target], items[idx]
        _renumber_oped_ids(items, section)
        return target
    return idx


def move_main_clip(video_config: dict, idx: int, delta: int) -> int:
    """將 main 曲目片段移動 delta 位（-1 上移 / +1 下移），回傳新索引。"""
    items = video_config.get("main") or []
    target = idx + delta
    if 0 <= idx < len(items) and 0 <= target < len(items):
        items[idx], items[target] = items[target], items[idx]
        return target
    return idx


def delete_main_clip(video_config: dict, idx: int) -> int:
    """刪除 main 指定索引的曲目片段，回傳刪除後安全的選中索引。"""
    items = video_config.get("main") or []
    if 0 <= idx < len(items):
        items.pop(idx)
    if not items:
        return 0
    return min(idx, len(items) - 1)


def build_main_clip_from_b30(
    song: dict,
    images_path: str,
    videos_path: str,
    start: int = 5,
    duration: int = 10,
    text: str = "",
) -> dict:
    """將一筆 b30_config 曲目轉成 video_configs.json 相容的 main 片段字典。"""
    clip_tag = song.get("clip_id") or f"Custom_{int(time.time())}"
    diff_label = REVERSE_LEVEL_LABELS.get(song.get("level_index", 3), "MASTER")
    video_tag = f"{song.get('id', '')}-{diff_label}"

    img_path = os.path.normpath(os.path.join(images_path, clip_tag + ".png"))
    if not is_artifact_valid(img_path):
        img_path = ""

    vid_path = os.path.normpath(os.path.join(videos_path, video_tag + ".mp4"))
    if not is_artifact_valid(vid_path):
        vid_path = ""

    lvls = record_levels(song)
    start_val = max(0, int(start))
    dur_val = max(1, int(duration))
    return {
        "id": song.get("id", ""),
        "clip_id": clip_tag,
        "song_name": song.get("song_name", ""),
        "artist": song.get("artist", ""),
        "level_cn": lvls.get("CN"),
        "level_jp": lvls.get("JP"),
        "level_int": lvls.get("INT"),
        "level": lvls.get("CN") or lvls.get("JP") or song.get("level"),
        "level_next": lvls.get("JP") or lvls.get("CN") or song.get("level_next") or song.get("level"),
        "level_index": int(song.get("level_index", 3)),
        "score": int(song.get("score", 0)),
        "rating": song.get("rating", 0),
        "full_combo": song.get("full_combo"),
        "full_chain": song.get("full_chain"),
        "main_image": img_path,
        "full_image": None,
        "video": vid_path,
        "duration": dur_val,
        "start": start_val,
        "end": start_val + dur_val,
        "text": text,
    }


def build_custom_main_clip(
    song_name: str,
    artist: str = "",
    level_index: int = 3,
    score: int = 1009000,
    level: float = 14.0,
    clip_id: str = "",
    main_image: str = "",
    video_path: str = "",
    start: int = 0,
    duration: int = 10,
    text: str = "",
    song_id: str = "",
) -> dict:
    """建立手動自訂曲目片段（支援空白/自由補充曲目）。"""
    cid = (clip_id or "").strip() or f"Custom_{int(time.time() * 1000) % 1000000}"
    sid = (song_id or "").strip() or cid
    start_val = max(0, int(start))
    dur_val = max(1, int(duration))
    return {
        "id": sid,
        "clip_id": cid,
        "song_name": song_name.strip() or cid,
        "artist": artist.strip(),
        "level_cn": level,
        "level_jp": level,
        "level_int": level,
        "level": level,
        "level_next": level,
        "level_index": int(level_index),
        "score": int(score),
        "rating": 0,
        "full_combo": None,
        "full_chain": None,
        "main_image": main_image.strip(),
        "full_image": None,
        "video": video_path.strip(),
        "duration": dur_val,
        "start": start_val,
        "end": start_val + dur_val,
        "text": text,
    }


def add_main_clip(video_config: dict, new_clip: dict, insert_at: Optional[int] = None) -> int:
    """插入一筆 main 片段，若 clip_id 重複則自動加後綴去重，回傳插入索引。"""
    ensure_oped_sections(video_config)
    items = video_config["main"]
    existing_ids = {str(c.get("clip_id") or "") for c in items}
    base_cid = str(new_clip.get("clip_id") or "Clip")
    if base_cid in existing_ids:
        n = 2
        while f"{base_cid}_{n}" in existing_ids:
            n += 1
        new_clip["clip_id"] = f"{base_cid}_{n}"

    if insert_at is None or insert_at < 0 or insert_at > len(items):
        items.append(new_clip)
        return len(items) - 1
    items.insert(insert_at, new_clip)
    return insert_at


def reorder_section_clip(video_config: dict, section: str, from_idx: int, to_idx: int) -> int:
    """在指定軌道區段內拖放重排片段，回傳移動後的新索引。"""
    ensure_oped_sections(video_config)
    items = video_config.get(section) or []
    if not items or not (0 <= from_idx < len(items)):
        return max(0, min(from_idx, len(items) - 1))
    target = max(0, min(int(to_idx), len(items) - 1))
    if from_idx == target:
        return from_idx
    moved = items.pop(from_idx)
    items.insert(target, moved)
    if section in ("intro", "ending"):
        _renumber_oped_ids(items, section)
    return target


def resize_section_clip(video_config: dict, section: str, idx: int, new_duration: int) -> int:
    """調整指定片段的持續時長（秒），回傳實際套用的時長。"""
    ensure_oped_sections(video_config)
    items = video_config.get(section) or []
    if not items or not (0 <= idx < len(items)):
        return 0
    item = items[idx]
    if section in ("intro", "ending"):
        dur = max(1, min(60, int(round(new_duration))))
        item["duration"] = dur
        return dur
    dur = max(1, min(180, int(round(new_duration))))
    start_val = max(0, int(item.get("start") or 0))
    item["start"] = start_val
    item["duration"] = dur
    item["end"] = start_val + dur
    return dur


def split_clip_text_segment(video_config: dict, section: str, idx: int, seg_idx: int = 0) -> int:
    """在指定片段的評論軌道（V2）中點剪開為兩段，回傳新建片段索引。"""
    ensure_oped_sections(video_config)
    items = video_config.get(section) or []
    if not items or not (0 <= idx < len(items)):
        return 0
    item = items[idx]
    total_dur = max(1, int(item.get("duration") or 10))
    segs = item.get("text_segments")
    if not isinstance(segs, list) or not segs:
        segs = [{"start": 0, "end": total_dur, "text": str(item.get("text") or "")}]

    safe_idx = max(0, min(int(seg_idx), len(segs) - 1))
    target = segs[safe_idx]
    s = max(0, int(target.get("start") or 0))
    e = max(s + 1, int(target.get("end") or total_dur))

    if e - s <= 1:
        new_seg = {"start": e, "end": e + 1, "text": ""}
        segs.insert(safe_idx + 1, new_seg)
    else:
        mid = s + max(1, (e - s) // 2)
        target["start"] = s
        target["end"] = mid
        segs.insert(safe_idx + 1, {"start": mid, "end": e, "text": ""})

    item["text_segments"] = segs
    item["text"] = str(segs[0].get("text") or "")
    return safe_idx + 1


def delete_clip_text_segment(video_config: dict, section: str, idx: int, seg_idx: int) -> int:
    """刪除指定文字分段並將區間併入相鄰分段；僅剩一段時退回單段模式。"""
    ensure_oped_sections(video_config)
    items = video_config.get(section) or []
    if not items or not (0 <= idx < len(items)):
        return 0
    item = items[idx]
    segs = item.get("text_segments")
    if not isinstance(segs, list) or len(segs) <= 1:
        if isinstance(segs, list) and len(segs) == 1:
            item["text"] = str(segs[0].get("text") or "")
        item.pop("text_segments", None)
        return 0

    safe_idx = max(0, min(int(seg_idx), len(segs) - 1))
    removed = segs.pop(safe_idx)
    if safe_idx > 0:
        segs[safe_idx - 1]["end"] = max(
            int(segs[safe_idx - 1].get("end") or 0),
            int(removed.get("end") or 0),
        )
        new_sel = safe_idx - 1
    else:
        segs[0]["start"] = min(
            int(segs[0].get("start") or 0),
            int(removed.get("start") or 0),
        )
        new_sel = 0

    item["text"] = str(segs[0].get("text") or "")
    if len(segs) == 1:
        item.pop("text_segments", None)
        return 0
    item["text_segments"] = segs
    return new_sel


def calc_timeline_summary(video_config: dict) -> dict:
    """統計時間軸各區段頁數與預估總時長（秒）。"""
    intro = video_config.get("intro") or []
    main = video_config.get("main") or []
    ending = video_config.get("ending") or []
    total_sec = (
        sum(max(0, int(it.get("duration") or 0)) for it in intro)
        + sum(max(0, int(it.get("duration") or 0)) for it in main)
        + sum(max(0, int(it.get("duration") or 0)) for it in ending)
    )
    return {
        "intro_count": len(intro),
        "main_count": len(main),
        "ending_count": len(ending),
        "total_seconds": total_sec,
    }
