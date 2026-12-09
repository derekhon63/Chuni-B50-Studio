"""
TimelineUtils.py - Step 4-1 時間軸編輯器純資料操作輔助函式
（片頭/片尾頁增刪改、主曲目片段增刪排序、總時長統計）

v2 遷移（2026-12-08）：由舊 `utils/TimelineUtils.py` 搬入 core，只做三件事：
1. import 改走 core.page_utils / core.paths / core.variables，不再依賴 utils。
2. 依賴已刪除模組的函式（B30 模版卡生成、背景下載）保留函式名與簽名，改成
   `raise NotReady(...)` 的 P2 樁（docstring 第一行標「P2 待遷移」）；純資料操作全部可跑。
3. 新增 CLI 用的 load_video_config / save_video_config / set_clip_range。
原本只服務背景下載的 `_BG_DL_JOBS` / 鎖 / 日誌 helper 一併移除：模組不再有可變全局狀態。
"""

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Optional

from core.contracts import CoreError, NotReady
from core.page_utils import build_song_indexes, calculate_rating, parse_oped_text_markers, record_levels
from core.paths import get_video_duration, is_artifact_valid, load_config, save_config
from core.schema import SECTIONS, VideoConfig, parse_video_config
from core.variables import (
    CHUNI_CHAIN_TYPES,
    DIFFICULTY_MAP,
    LEVEL_LABELS,
    REVERSE_LEVEL_LABELS,
    intl_music_info_path,
    jp_music_info_path,
    music_info_path,
)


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


def split_timeline_clip(
    video_config: dict,
    section: str,
    idx: int,
    split_offset: Optional[int] = None,
) -> int:
    """在指定區段的片段上將影片與評論文字一起剪開為相鄰兩段，回傳後半段索引。"""
    ensure_oped_sections(video_config)
    items = video_config.get(section) or []
    if not items or not (0 <= idx < len(items)):
        return 0

    item = items[idx]
    total_dur = max(1, int(item.get("duration") or 10))
    if total_dur < 2:
        raise ValueError("片段時長不足 2 秒，無法剪開")

    if split_offset is not None:
        try:
            off_val = int(round(float(split_offset)))
        except (TypeError, ValueError):
            off_val = total_dur // 2
        left_dur = off_val if 1 <= off_val < total_dur else (total_dur // 2)
    else:
        left_dur = total_dur // 2
    right_dur = total_dur - left_dur

    right = copy.deepcopy(item)

    segs = item.get("text_segments")
    if isinstance(segs, list) and len(segs) >= 2:
        left_segs = []
        right_segs = []
        for seg in segs:
            s = max(0, int(seg.get("start") or 0))
            e = max(s + 1, int(seg.get("end") or total_dur))
            txt = str(seg.get("text") or "")
            if s < left_dur:
                left_segs.append({"start": s, "end": min(e, left_dur), "text": txt})
            if e > left_dur:
                rs = max(0, s - left_dur)
                re_val = min(right_dur, e - left_dur)
                if re_val > rs:
                    right_segs.append({"start": rs, "end": re_val, "text": txt})

        if len(left_segs) <= 1:
            item["text"] = str(left_segs[0].get("text") or "") if left_segs else str(item.get("text") or "")
            item.pop("text_segments", None)
        else:
            item["text_segments"] = left_segs
            item["text"] = str(left_segs[0].get("text") or "")

        if not right_segs:
            right["text"] = ""
            right.pop("text_segments", None)
        elif len(right_segs) == 1:
            right["text"] = str(right_segs[0].get("text") or "")
            right.pop("text_segments", None)
        else:
            right["text_segments"] = right_segs
            right["text"] = str(right_segs[0].get("text") or "")
    else:
        item["text"] = str(item.get("text") or "")
        item.pop("text_segments", None)
        right["text"] = ""
        right.pop("text_segments", None)

    if section in ("intro", "ending"):
        item["duration"] = left_dur
        item["full_image"] = None
        right["duration"] = right_dur
        right["full_image"] = None
        items.insert(idx + 1, right)
        _renumber_oped_ids(items, section)
        return idx + 1

    orig_start = max(0, int(item.get("start") or 0))
    item["start"] = orig_start
    item["duration"] = left_dur
    item["end"] = orig_start + left_dur
    item["full_image"] = None

    existing_ids = {str(c.get("clip_id") or "") for c in items}
    base_cid = re.sub(r"_p\d+$", "", str(item.get("clip_id") or "Clip"))
    part_num = 2
    while f"{base_cid}_p{part_num}" in existing_ids:
        part_num += 1
    right["clip_id"] = f"{base_cid}_p{part_num}"
    right["start"] = orig_start + left_dur
    right["duration"] = right_dur
    right["end"] = orig_start + total_dur
    right["full_image"] = None

    items.insert(idx + 1, right)
    return idx + 1


def sort_main_clips_countdown(clips: list) -> list:
    """依 N20 → N1 → B30 → B1 倒序重排主曲目列表，拆開的子片段保持相鄰順序，自訂／過渡片段維持相對位置於後方。"""
    new_items = []
    best_items = []
    other_items = []
    for orig_idx, clip in enumerate(clips or []):
        cid = str(clip.get("clip_id") or "")
        m_new = re.match(r"^New_(\d+)(?:_p(\d+))?$", cid, re.I)
        m_best = re.match(r"^Best_(\d+)(?:_p(\d+))?$", cid, re.I)
        if m_new and not clip.get("is_transition"):
            part_num = int(m_new.group(2)) if m_new.group(2) else 1
            new_items.append((int(m_new.group(1)), part_num, orig_idx, clip))
        elif m_best and not clip.get("is_transition"):
            part_num = int(m_best.group(2)) if m_best.group(2) else 1
            best_items.append((int(m_best.group(1)), part_num, orig_idx, clip))
        else:
            other_items.append((orig_idx, clip))

    new_items.sort(key=lambda x: (-x[0], x[1], x[2]))
    best_items.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [x[3] for x in new_items] + [x[3] for x in best_items] + [x[1] for x in other_items]


def import_transition_video(
    title: str,
    transitions_dir: str,
    src_path: Optional[str] = None,
    uploaded_bytes: Optional[bytes] = None,
    original_name: Optional[str] = None,
    duration: Optional[int] = None,
    start: int = 0,
    no_sound: bool = False,
) -> dict:
    """匯入過渡影片（複製或以 FFmpeg 封裝為 mp4）並建構時間軸過渡片段物件。"""
    if not src_path and uploaded_bytes is None:
        raise ValueError("請上傳過渡影片檔案，或輸入有效的本機影片路徑")

    os.makedirs(transitions_dir, exist_ok=True)
    ts_tag = int(time.time() * 1000) % 10000000
    clip_id = f"Trans_{ts_tag}"

    if src_path:
        src_path = os.path.abspath(os.path.expanduser(str(src_path).strip().strip('"').strip("'")))
        if not os.path.isfile(src_path):
            raise FileNotFoundError(f"找不到本機影片：{src_path}")
        raw_name = original_name or os.path.basename(src_path)
    else:
        raw_name = original_name or f"{clip_id}.mp4"

    safe_stem = re.sub(r"[^0-9A-Za-z._-]+", "_", os.path.splitext(os.path.basename(raw_name))[0]) or clip_id
    ext = os.path.splitext(raw_name)[1].lower() or ".mp4"
    dest_path = os.path.normpath(os.path.join(transitions_dir, f"{clip_id}_{safe_stem}.mp4"))

    tmp_in = None
    tmp_out = None
    try:
        if ext == ".mp4":
            fd, tmp_out = tempfile.mkstemp(prefix=".trans_", suffix=".mp4", dir=transitions_dir)
            os.close(fd)
            if uploaded_bytes is not None:
                with open(tmp_out, "wb") as f:
                    f.write(uploaded_bytes)
            else:
                shutil.copy2(src_path, tmp_out)
            os.replace(tmp_out, dest_path)
            tmp_out = None
        else:
            if uploaded_bytes is not None:
                fd_in, tmp_in = tempfile.mkstemp(prefix=".trans_in_", suffix=ext, dir=transitions_dir)
                os.close(fd_in)
                with open(tmp_in, "wb") as f:
                    f.write(uploaded_bytes)
                in_file = tmp_in
            else:
                in_file = src_path

            fd_out, tmp_out = tempfile.mkstemp(prefix=".trans_out_", suffix=".mp4", dir=transitions_dir)
            os.close(fd_out)
            proc = subprocess.run(
                ["ffmpeg", "-y", "-i", in_file, "-c", "copy", "-movflags", "+faststart", tmp_out],
                capture_output=True, text=True,
            )
            if proc.returncode != 0 or not is_artifact_valid(tmp_out):
                proc2 = subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", in_file,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-c:a", "aac", "-movflags", "+faststart", tmp_out,
                    ],
                    capture_output=True, text=True,
                )
                if proc2.returncode != 0 or not is_artifact_valid(tmp_out):
                    raise RuntimeError(f"FFmpeg 轉碼過渡影片失敗：{(proc2.stderr or proc.stderr or '')[-300:]}")
            os.replace(tmp_out, dest_path)
            tmp_out = None
    finally:
        for p in (tmp_in, tmp_out):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    probed = get_video_duration(dest_path)
    total_dur = max(1, int(round(probed))) if probed else 10
    start_val = max(0, min(int(start or 0), max(0, total_dur - 1)))
    dur_val = max(1, int(duration)) if duration else min(10, total_dur - start_val)
    dur_val = max(1, min(dur_val, max(1, total_dur - start_val))) if probed else max(1, dur_val)

    return {
        "id": clip_id,
        "clip_id": clip_id,
        "song_name": (title or "").strip() or f"過渡影片 ({os.path.basename(raw_name)})",
        "artist": "過渡片段",
        "level_cn": None,
        "level_jp": None,
        "level_int": None,
        "level": 0.0,
        "level_next": 0.0,
        "level_index": 3,
        "score": 0,
        "rating": 0,
        "full_combo": None,
        "full_chain": None,
        "main_image": "",
        "full_image": None,
        "video": dest_path,
        "duration": dur_val,
        "start": start_val,
        "end": start_val + dur_val,
        "text": "",
        "is_transition": True,
        "no_sound": bool(no_sound),
    }


def _load_song_db_context() -> dict:
    """載入三服曲庫索引與定數覆蓋表（供 B30 模版卡解析重複使用）。"""
    def _safe_load(path: str):
        if not path or not os.path.exists(path):
            return []
        try:
            return load_config(path, use_cache=False) or []
        except Exception:
            return []

    song_db = _safe_load(music_info_path)
    jp_song_db = _safe_load(jp_music_info_path)
    intl_song_db = _safe_load(intl_music_info_path)
    indexes = build_song_indexes(song_db, jp_song_db, intl_song_db)

    override = {}
    ov_path = os.path.join("music_datasets", "level_override.json")
    if os.path.exists(ov_path):
        try:
            with open(ov_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    override = loaded
        except Exception:
            override = {}

    return {"indexes": indexes, "override": override}


def _enrich_record_from_song_dbs(
    rec: dict,
    region: str = "INT",
    db_ctx: Optional[dict] = None,
    has_explicit_level: bool = False,
    has_explicit_rating: bool = False,
) -> dict:
    """依三服曲庫與定數覆蓋表補全 id、曲師、三服定數與 Rating。"""
    ctx = db_ctx or _load_song_db_context()
    indexes = ctx.get("indexes") or {}
    override = ctx.get("override") or {}

    song_name = str(rec.get("song_name") or "").strip()
    level_index = int(rec.get("level_index", 3))
    diff_label = REVERSE_LEVEL_LABELS.get(level_index, "MASTER")
    region_upper = str(region or "INT").upper()

    cn_info = (indexes.get("CN_TITLE") or {}).get(song_name)
    if not cn_info and region_upper == "CN" and rec.get("id") not in (None, ""):
        cn_info = (indexes.get("CN") or {}).get(str(rec.get("id")))
    jp_info = (indexes.get("JP") or {}).get(song_name)
    intl_info = (indexes.get("INT") or {}).get(song_name)

    # 規範化歌曲 ID：優先用國服曲庫 id（對應落雪封面 CDN 與 downloads/{id}-{DIFF}.mp4）
    if cn_info and cn_info.get("id") not in (None, ""):
        rec["id"] = cn_info["id"]
    elif intl_info and intl_info.get("id") not in (None, "") and str(rec.get("id") or "").startswith("Custom_"):
        rec["id"] = intl_info["id"]
    elif jp_info and (jp_info.get("meta") or {}).get("id") not in (None, "") and str(rec.get("id") or "").startswith("Custom_"):
        rec["id"] = jp_info["meta"]["id"]

    if not rec.get("artist"):
        if cn_info and cn_info.get("artist"):
            rec["artist"] = str(cn_info["artist"])
        elif jp_info and (jp_info.get("meta") or {}).get("artist"):
            rec["artist"] = str(jp_info["meta"]["artist"])
        elif intl_info and intl_info.get("artist"):
            rec["artist"] = str(intl_info["artist"])

    def _flt(v):
        try:
            x = float(v)
            return x if x > 0 else None
        except (TypeError, ValueError):
            return None

    l_cn = _flt(rec.get("level_cn"))
    l_jp = _flt(rec.get("level_jp"))
    l_int = _flt(rec.get("level_int"))

    if l_cn is None and cn_info:
        for d in cn_info.get("difficulties", []):
            if d.get("difficulty") == level_index:
                l_cn = _flt(d.get("level_value"))
                break

    if l_jp is None and jp_info and diff_label in (jp_info.get("data") or {}):
        l_jp = _flt(jp_info["data"][diff_label].get("const"))

    if l_int is None and intl_info and diff_label in (intl_info.get("difficulty") or {}):
        l_int = _flt(intl_info["difficulty"][diff_label])

    ov_val = None
    if region_upper != "CN":
        ov_val = _flt((override.get(song_name) or {}).get(diff_label))

    if region_upper == "JP":
        order_vals = (l_jp, l_int, l_cn, ov_val)
    elif region_upper == "INT":
        order_vals = (l_int, l_jp, l_cn, ov_val)
    else:
        order_vals = (l_cn, l_jp, l_int)

    db_lvl = next((v for v in order_vals if v is not None), None)
    raw_lvl = _flt(rec.get("level"))

    if has_explicit_level and raw_lvl is not None:
        base_lvl = raw_lvl
    else:
        base_lvl = db_lvl if db_lvl is not None else (raw_lvl or 0.0)

    next_lvl = _flt(rec.get("level_next")) or l_jp or l_cn or l_int or base_lvl

    rec["level_cn"] = l_cn if l_cn is not None else base_lvl
    rec["level_jp"] = l_jp if l_jp is not None else base_lvl
    rec["level_int"] = l_int if l_int is not None else base_lvl
    rec["level"] = base_lvl
    rec["level_next"] = next_lvl

    score = int(rec.get("score") or 0)
    cur_rating = float(rec.get("rating") or 0.0)
    if (not has_explicit_rating or cur_rating <= 0) and score > 0 and base_lvl > 0:
        rec["rating"] = round(float(calculate_rating(score, base_lvl)), 4)

    return rec


def _normalize_raw_score_record(raw: dict, region: str = "INT", db_ctx: Optional[dict] = None) -> dict:
    """將各來源（水魚／落雪／油猴／手動字典）的單筆成績正規化為建圖通用欄位。"""
    song_name = str(raw.get("song_name") or raw.get("title") or "").strip()
    if not song_name:
        raise ValueError("成績資料缺少曲名（song_name / title）")

    raw_li = raw.get("level_index")
    if raw_li is None and raw.get("level_name"):
        ln_key = str(raw["level_name"]).strip().upper()
        raw_li = LEVEL_LABELS.get(DIFFICULTY_MAP.get(ln_key, ln_key))
    if raw_li is None and isinstance(raw.get("difficulty"), str):
        d_key = raw["difficulty"].strip().upper()
        raw_li = LEVEL_LABELS.get(DIFFICULTY_MAP.get(d_key, d_key))
    elif raw_li is None and isinstance(raw.get("difficulty"), int):
        raw_li = raw["difficulty"]
    level_index = max(0, min(4, int(raw_li if raw_li is not None else 3)))

    def _flt(v):
        try:
            x = float(v)
            return x if x > 0 else None
        except (TypeError, ValueError):
            return None

    ds = _flt(raw.get("ds")) or _flt(raw.get("level_value")) or _flt(raw.get("const"))
    l_cn = _flt(raw.get("level_cn")) or ds
    l_jp = _flt(raw.get("level_jp")) or ds
    l_int = _flt(raw.get("level_int")) or ds
    raw_explicit_lvl = _flt(raw.get("level")) or ds
    has_explicit_level = raw_explicit_lvl is not None
    base_lvl = raw_explicit_lvl or l_cn or l_jp or l_int or 0.0
    next_lvl = _flt(raw.get("level_next")) or l_jp or l_cn or base_lvl

    score = int(str(raw.get("score") or 0).replace(",", ""))
    ra = raw.get("ra") if raw.get("ra") is not None else raw.get("rating")
    has_explicit_rating = False
    try:
        if ra is not None and float(ra) > 0:
            rating_val = float(ra)
            has_explicit_rating = True
        else:
            rating_val = calculate_rating(score, base_lvl) if (score > 0 and base_lvl > 0) else 0.0
    except (TypeError, ValueError):
        rating_val = calculate_rating(score, base_lvl) if (score > 0 and base_lvl > 0) else 0.0

    fc = raw.get("full_combo") or raw.get("fc") or None
    if not fc:
        if raw.get("isAllJustice"):
            fc = "alljustice"
        elif raw.get("isFullCombo"):
            fc = "fullcombo"
    if isinstance(fc, str):
        fc_low = fc.strip().lower()
        if fc_low in ("", "none"):
            fc = None
        elif fc_low in ("fc", "fullcombo"):
            fc = "fullcombo"
        elif fc_low in ("aj", "alljustice"):
            fc = "alljustice"
        elif fc_low in ("ajc", "alljusticecritical"):
            fc = "alljustice"
            if score <= 0:
                score = 1010000

    fchain = raw.get("full_chain") or raw.get("fullchain") or None
    if not fchain and raw.get("fullChainLv") not in (None, "", 0, "0"):
        try:
            chain_lv = int(raw["fullChainLv"])
            if 0 <= chain_lv < len(CHUNI_CHAIN_TYPES):
                fchain = CHUNI_CHAIN_TYPES[chain_lv]
        except (TypeError, ValueError):
            fchain = None
    if fchain in ("", "none", "None"):
        fchain = None

    play_count = raw.get("play_count")
    if play_count in ("", None):
        play_count = None
    else:
        try:
            play_count = int(play_count)
        except (TypeError, ValueError):
            play_count = None

    song_id = (
        raw.get("id")
        or raw.get("song_id")
        or raw.get("mid")
        or raw.get("idx")
        or f"Custom_{abs(hash(song_name)) % 100000}"
    )
    rec = {
        "id": song_id,
        "clip_id": raw.get("clip_id"),
        "song_name": song_name,
        "artist": str(raw.get("artist") or ""),
        "level_index": level_index,
        "level_cn": l_cn,
        "level_jp": l_jp,
        "level_int": l_int,
        "level": base_lvl,
        "level_next": next_lvl,
        "score": score,
        "rating": round(float(rating_val), 4),
        "full_combo": fc,
        "full_chain": fchain,
        "play_count": play_count,
    }
    return _enrich_record_from_song_dbs(
        rec,
        region=region,
        db_ctx=db_ctx,
        has_explicit_level=has_explicit_level,
        has_explicit_rating=has_explicit_rating,
    )


def parse_b30_json_records(raw_obj, region: str = "INT") -> list[dict]:
    """解析單筆字典、成績陣列、b30_raw、或水魚／落雪／油猴匯出 JSON，回傳正規化成績清單。"""
    candidates = []
    if isinstance(raw_obj, list):
        candidates = raw_obj
    elif isinstance(raw_obj, dict):
        if any(k in raw_obj for k in ("song_name", "title")):
            candidates = [raw_obj]
        elif isinstance(raw_obj.get("records"), dict):
            recs = raw_obj["records"]
            candidates = list(recs.get("b30") or []) + list(recs.get("n20") or []) + list(recs.get("best") or [])
        elif isinstance(raw_obj.get("records"), list):
            candidates = raw_obj["records"]
        elif isinstance(raw_obj.get("data"), dict):
            d = raw_obj["data"]
            candidates = list(d.get("bests") or []) + list(d.get("new_bests") or []) + list(d.get("selections") or [])
        elif isinstance(raw_obj.get("best"), list) or isinstance(raw_obj.get("new"), list):
            candidates = list(raw_obj.get("best") or []) + list(raw_obj.get("new") or [])
        elif isinstance(raw_obj.get("bests"), list) or isinstance(raw_obj.get("new_bests"), list):
            candidates = list(raw_obj.get("bests") or []) + list(raw_obj.get("new_bests") or [])

    db_ctx = _load_song_db_context()
    out = []
    for item in candidates:
        if isinstance(item, dict) and (item.get("song_name") or item.get("title")):
            out.append(_normalize_raw_score_record(item, region=region, db_ctx=db_ctx))
    if not out:
        raise ValueError("未在 JSON 中找到包含 song_name / title 的有效成績記錄")
    out.sort(key=lambda r: (float(r.get("rating") or 0.0), int(r.get("score") or 0)), reverse=True)
    return out


def load_save_score_pool(save_dir: str, region: str = "INT") -> tuple[list[dict], str]:
    """自動從當前存檔目錄讀取可用的成績 JSON（優先完整抓包檔，其次 b30_raw / b30_config）。"""
    if not save_dir or not os.path.isdir(save_dir):
        return ([], "")
    candidates = (
        ("all_records_raw.json", "存檔完整成績 JSON (all_records_raw.json)"),
        ("b30_raw.json", "當前存檔原始成績 (b30_raw.json)"),
        ("b30_config.json", "當前存檔 B50 成績 (b30_config.json)"),
    )
    for fname, label in candidates:
        fpath = os.path.join(save_dir, fname)
        if not os.path.isfile(fpath):
            continue
        try:
            raw_obj = load_config(fpath, use_cache=False)
            records = parse_b30_json_records(raw_obj, region=region)
            if records:
                return (records, label)
        except Exception:
            continue
    return ([], "")


def create_b30_template_clip(
    record_detail: dict,
    style_cfg: dict,
    images_dir: str,
    videos_dir: str,
    existing_clips: Optional[list] = None,
    video_path: str = "",
    duration: int = 10,
    region: str = "INT",
    is_other_card: bool = True,
) -> dict:
    """P2 待遷移：依成績欄位用當前 B30 模版生成成績底圖，並組裝為可插入時間軸的 main 片段。

    依賴已刪除的 `utils.ImageUtils.generate_single_image`（卡片渲染整條鏈還沒搬進 core）。
    函式名與簽名保留，P2 把卡片生成搬進 core 後接回；現在丟 NotReady，讓呼叫方顯示
    「圖還沒生成」的提示而不是紅色錯誤。
    """
    raise NotReady(
        "B30 模版卡生成還沒遷移（依賴已刪除的 utils.ImageUtils.generate_single_image）",
        hint="P2 把卡片渲染搬進 core 後，這條路才能建片段",
    )


def start_background_clip_download(
    save_id: str,
    clip_id: str,
    song_record: dict,
    video_config_path: str,
    videos_dir: str,
    g_config: dict,
) -> dict:
    """P2 待遷移：在背景執行緒搜尋並下載插入卡片對應的譜面確認影片。

    依賴已刪除的 `utils.DataUtils` / `utils.fetch_settings` / `utils.video_crawler`
    整套抓片鏈。函式名與簽名保留，P2 把抓片搬進 core 後接回；現在丟 NotReady。
    """
    raise NotReady(
        "背景下載還沒遷移（依賴已刪除的 utils.DataUtils / fetch_settings / video_crawler）",
        hint="P2 把抓片鏈搬進 core 後，才會有背景下載任務",
    )


def get_background_download_jobs(save_id: str) -> list[dict]:
    """P2 待遷移：回傳指定存檔目前所有背景下載任務快照。

    任務表由 `start_background_clip_download` 產生，該功能依賴已刪除的抓片模組；
    P2 遷移前沒有任何任務可讀。刻意丟 NotReady 而不是回空清單——空清單會被誤讀成
    「下載都結束了」，與事實相反。
    """
    raise NotReady(
        "背景下載還沒遷移，沒有任務表可查",
        hint="P2 把抓片鏈搬進 core 後，這裡才有任務快照",
    )


def mark_background_download_synced(save_id: str, clip_id: str) -> None:
    """P2 待遷移：標記某筆背景下載任務已同步回剪輯配置。"""
    raise NotReady(
        "背景下載還沒遷移，沒有任務可標記為已同步",
        hint="P2 把抓片鏈搬進 core 後，這裡才有任務可同步",
    )


def dismiss_background_download_job(save_id: str, clip_id: str) -> None:
    """P2 待遷移：關閉（移除）某筆背景下載任務。"""
    raise NotReady(
        "背景下載還沒遷移，沒有任務可以關閉",
        hint="P2 把抓片鏈搬進 core 後，這裡才有任務可關閉",
    )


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


# ============================================================================
# CLI 入口用：讀寫 video_configs.json、改單段入出點／時長
# ============================================================================


def load_video_config(config_path) -> VideoConfig:
    """讀剪輯配置（video_configs.json），補齊 intro / ending / main 三個鍵後回傳。

    檔案不存在或讀不出來都是真錯誤（存檔不完整），丟 CoreError 讓 cli 報紅；
    前置資料不足（例如圖還沒生成）走的是 NotReady，不是這裡。
    回傳前跑 `core.schema.parse_video_config`：結構錯在這裡就擋下，不讓壞資料漂到 UI／渲染。
    """
    path = str(config_path or "").strip()
    if not path or not os.path.isfile(path):
        raise CoreError(
            "video_config_missing",
            f"找不到剪輯配置檔：{path or '（未給路徑）'}。請先確認存檔目錄與 --save 參數。",
        )
    try:
        data = load_config(path, use_cache=False)
    except (OSError, ValueError) as exc:
        raise CoreError(
            "video_config_invalid",
            f"剪輯配置檔讀不出來（{path}）：{exc}",
        ) from exc
    if not isinstance(data, dict):
        raise CoreError(
            "video_config_invalid",
            f"剪輯配置檔格式不對（{path}）：最外層應該是物件，讀到 {type(data).__name__}。",
        )
    # 缺段可以補（舊存檔），但「段存在卻是錯型別」要當場擋：ensure_oped_sections 會把
    # 非 list 的段換成空 list，那會靜默吃掉使用者的資料。
    for section in SECTIONS:
        if section in data and not isinstance(data[section], list):
            raise CoreError(
                "video_config_invalid",
                f"剪輯配置檔格式不對（{path}）：{section} 應該是陣列，"
                f"讀到 {type(data[section]).__name__}。",
            )
    return parse_video_config(ensure_oped_sections(data))


def save_video_config(config_path, video_config: VideoConfig) -> None:
    """原子寫回剪輯配置（走 core.paths.save_config：臨時檔 + os.replace，不自己開檔寫）。"""
    path = str(config_path or "").strip()
    if not path:
        raise CoreError("video_config_missing", "沒有給剪輯配置檔路徑，無法儲存。")
    if not isinstance(video_config, dict):
        raise CoreError(
            "video_config_invalid",
            f"要寫回的剪輯配置不是物件（讀到 {type(video_config).__name__}）。",
        )
    parse_video_config(video_config)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        save_config(path, video_config)
    except OSError as exc:
        raise CoreError(
            "video_config_write_failed",
            f"剪輯配置寫回失敗（{path}）：{exc}",
        ) from exc


def set_clip_range(video_config, section, idx, start=None, end=None, duration=None) -> dict:
    """改一段的入出點／時長，回傳改後的那個 clip dict。

    cli `timeline set` 的唯一入口，規則由 video_configs.json 的資料格式決定：
    - 索引超界丟 CoreError("index_out_of_range")；索引不是整數也走同一條。
    - start / end / duration 三個都沒給丟 CoreError("no_change")：呼叫方搞錯，不靜默通過。
    - 只給 duration 就只改 duration；main 段的 start / end 不動。
    - 給 start/end 時驗 0 <= start < end，否則 CoreError("invalid_range")；
      main 段的 duration 由 end-start 推，同時給 duration 則以 duration 為準。
      只給 start 或只給 end 時，缺的那一端沿用該段現有值。
    - intro/ending 沒有 start/end 欄位（資料格式如此），只改 duration；
      只給 start/end 不給 duration 等於沒有可改的欄位，丟 CoreError("no_change")。
    - 時間軸資料格式是整數秒：浮點輸入四捨五入成 int；duration < 1 丟
      CoreError("invalid_duration")（不接受 0 秒或負時長寫進存檔）。
    """
    items = video_config.get(section) if isinstance(video_config, dict) else None
    items = items if isinstance(items, list) else []

    def _as_int(value, code, label):
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            raise CoreError(code, f"{label}不是有效數字：{value!r}") from None

    idx_val = _as_int(idx, "index_out_of_range", "索引")
    if not (0 <= idx_val < len(items)):
        raise CoreError(
            "index_out_of_range",
            f"{section} 只有 {len(items)} 段，索引 {idx_val} 超界。",
        )
    if start is None and end is None and duration is None:
        raise CoreError("no_change", "start／end／duration 都沒給，時間軸不會有任何改變。")

    item = items[idx_val]
    dur_val = None if duration is None else _as_int(duration, "invalid_duration", "duration")

    if section in ("intro", "ending"):
        if dur_val is None:
            raise CoreError(
                "no_change",
                f"{section} 段只有 duration 欄位（沒有 start/end），請給 duration。",
            )
        if dur_val < 1:
            raise CoreError("invalid_duration", f"duration 必須 >= 1 秒（收到 {dur_val}）。")
        item["duration"] = dur_val
        return item

    if start is None and end is None:
        if dur_val < 1:
            raise CoreError("invalid_duration", f"duration 必須 >= 1 秒（收到 {dur_val}）。")
        item["duration"] = dur_val
        return item

    cur_start = _as_int(item.get("start") or 0, "invalid_range", "現有 start")
    if item.get("end") is not None:
        cur_end = _as_int(item.get("end"), "invalid_range", "現有 end")
    else:
        cur_dur = _as_int(item.get("duration") or 1, "invalid_range", "現有 duration")
        cur_end = cur_start + max(1, cur_dur)
    new_start = cur_start if start is None else _as_int(start, "invalid_range", "start")
    new_end = cur_end if end is None else _as_int(end, "invalid_range", "end")
    if not (0 <= new_start < new_end):
        raise CoreError(
            "invalid_range",
            f"入出點不合法：start={new_start}、end={new_end}（要求 0 <= start < end）。",
        )
    item["start"] = new_start
    item["end"] = new_end
    if dur_val is None:
        item["duration"] = new_end - new_start
    else:
        if dur_val < 1:
            raise CoreError("invalid_duration", f"duration 必須 >= 1 秒（收到 {dur_val}）。")
        item["duration"] = dur_val
    return item


# ---------------------------------------------------------------- clip_id 入口
# 為什麼要有這一組：時間軸拖曳的事件軸沿用舊版 JS，用「索引」指片段；但列表順序一變、
# 或畫面重新載入後，同一個索引可能已經不是同一段。對外（UI 清單、CLI、之後的自動化）
# 應該用穩定的 clip_id 指同一段，索引只在 core 內部解析。
# 這裡只做「clip_id → 目前索引」的解析，其餘規則全走既有的索引版函式，不重寫第二套。


def get_clip_by_id(video_config, section, clip_id) -> dict:
    """依 clip_id 取某段（回傳存檔裡那個 dict，不是副本）；找不到丟 CoreError。"""
    index = find_clip_index(video_config, section, clip_id)
    return video_config[section][index]


def _clip_key(item) -> str:
    """一段的穩定識別碼：main 用 `clip_id`，intro／ending 只有 `id`（見 schema.OpEdClip）。"""
    value = item if isinstance(item, dict) else {}
    return str(value.get("clip_id") or value.get("id") or "").strip()


def find_clip_index(video_config, section, clip_id) -> int:
    """依 clip_id 找目前索引；軌道或 clip_id 不合法、找不到都丟 CoreError。

    識別碼解析統一走 `_clip_key`：main 段讀 `clip_id`，intro／ending 段讀 `id`
    （片頭片尾的資料格式本來就沒有 clip_id，硬塞新鍵會破舊存檔相容性）。
    """
    name = str(section or "").strip()
    if name not in SECTIONS:
        raise CoreError("section_invalid",
                        f"軌道只接受 {'／'.join(SECTIONS)}（收到 {section!r}）")
    wanted = str(clip_id or "").strip()
    if not wanted:
        raise CoreError("clip_id_invalid", "缺少 clip_id（要用哪一段？）")
    ensure_oped_sections(video_config)
    for index, item in enumerate(video_config.get(name) or []):
        if _clip_key(item) == wanted:
            return index
    raise CoreError("clip_not_found", f"{name} 軌道找不到 clip_id【{wanted}】")


def move_clip_by_id(video_config, section, clip_id, delta) -> int:
    """依 clip_id 上下移動一段（delta 負數往上），回傳移動後索引；到邊界就原地不動。

    實際搬動仍走 `reorder_section_clip`（含 intro/ending 重新編號的規則）。
    """
    index = find_clip_index(video_config, section, clip_id)
    try:
        step = int(delta)
    except (TypeError, ValueError):
        raise CoreError("invalid_delta", f"delta 必須是整數（收到 {delta!r}）") from None
    items = video_config.get(section) or []
    target = max(0, min(index + step, len(items) - 1))
    return reorder_section_clip(video_config, section, index, target)


def set_clip_range_by_id(video_config, section, clip_id, *, start=None, end=None,
                         duration=None) -> dict:
    """依 clip_id 改一段的入出點／時長（規則全走 `set_clip_range`，回傳改後的 clip）。"""
    index = find_clip_index(video_config, section, clip_id)
    return set_clip_range(video_config, section, index,
                          start=start, end=end, duration=duration)


def set_clip_video(video_config, section, clip_id, path) -> dict:
    """把某段要用的影片換成本機檔案（只寫絕對路徑，不搬檔、不下載）。

    寫入的是 preview／player／render 實際讀的 `video` 欄位，不是下載器的
    `video_info_match`；手動指定來源與「自動配源」是兩件事，不互相覆蓋。
    檔案不存在就擋（否則要等渲染到一半才發現）。
    """
    index = find_clip_index(video_config, section, clip_id)
    raw = str(path or "").strip().strip('"')
    if not raw:
        raise CoreError("video_path_invalid", "請填本機影片檔路徑")
    absolute = os.path.abspath(raw)
    if not os.path.isfile(absolute):
        raise CoreError("video_path_missing", f"找不到影片檔：{absolute}")
    item = video_config[section][index]
    item["video"] = absolute
    return item
