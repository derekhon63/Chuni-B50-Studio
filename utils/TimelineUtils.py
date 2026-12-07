"""
TimelineUtils.py - Step 4-1 時間軸編輯器純資料操作輔助函式
（片頭/片尾頁增刪改、主曲目片段增刪排序、總時長統計）
"""

import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Optional

from utils.PageUtils import calculate_rating, parse_oped_text_markers, record_levels
from utils.PathUtils import get_video_duration, is_artifact_valid
from utils.Variables import DIFFICULTY_MAP, REVERSE_LEVEL_LABELS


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


def sort_main_clips_countdown(clips: list) -> list:
    """依 N20 → N1 → B30 → B1 倒序重排主曲目列表，自訂／過渡片段保持相對順序置於對應位置後方。"""
    new_items = []
    best_items = []
    other_items = []
    for orig_idx, clip in enumerate(clips or []):
        cid = str(clip.get("clip_id") or "")
        m_new = re.match(r"^New_(\d+)$", cid, re.I)
        m_best = re.match(r"^Best_(\d+)$", cid, re.I)
        if m_new and not clip.get("is_transition"):
            new_items.append((int(m_new.group(1)), orig_idx, clip))
        elif m_best and not clip.get("is_transition"):
            best_items.append((int(m_best.group(1)), orig_idx, clip))
        else:
            other_items.append((orig_idx, clip))

    new_items.sort(key=lambda x: (-x[0], x[1]))
    best_items.sort(key=lambda x: (-x[0], x[1]))
    return [x[2] for x in new_items] + [x[2] for x in best_items] + [x[1] for x in other_items]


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


def _normalize_raw_score_record(raw: dict) -> dict:
    """將各來源（水魚／落雪／油猴／手動字典）的單筆成績正規化為建圖通用欄位。"""
    song_name = str(raw.get("song_name") or raw.get("title") or "").strip()
    if not song_name:
        raise ValueError("成績資料缺少曲名（song_name / title）")

    raw_li = raw.get("level_index")
    if raw_li is None and raw.get("level_name"):
        raw_li = DIFFICULTY_MAP.get(str(raw["level_name"]).upper())
    if raw_li is None and isinstance(raw.get("difficulty"), str):
        raw_li = DIFFICULTY_MAP.get(raw["difficulty"].upper())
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
    base_lvl = _flt(raw.get("level")) or l_cn or l_jp or l_int or 14.0
    next_lvl = _flt(raw.get("level_next")) or l_jp or l_cn or base_lvl

    score = int(raw.get("score") or 0)
    ra = raw.get("ra") if raw.get("ra") is not None else raw.get("rating")
    try:
        rating_val = float(ra) if ra is not None else calculate_rating(score, base_lvl)
    except (TypeError, ValueError):
        rating_val = calculate_rating(score, base_lvl)

    fc = raw.get("full_combo") or raw.get("fc") or None
    if fc in ("", "none", "None"):
        fc = None
    elif fc == "ajc":
        fc = "alljustice"
        if score <= 0:
            score = 1010000
    fchain = raw.get("full_chain") or raw.get("fullchain") or None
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

    song_id = raw.get("id") or raw.get("song_id") or raw.get("mid") or f"Custom_{abs(hash(song_name)) % 100000}"
    return {
        "id": song_id,
        "clip_id": raw.get("clip_id"),
        "song_name": song_name,
        "artist": str(raw.get("artist") or ""),
        "level_index": level_index,
        "level_cn": l_cn or base_lvl,
        "level_jp": l_jp or base_lvl,
        "level_int": l_int or base_lvl,
        "level": base_lvl,
        "level_next": next_lvl,
        "score": score,
        "rating": round(float(rating_val), 4),
        "full_combo": fc,
        "full_chain": fchain,
        "play_count": play_count,
    }


def parse_b30_json_records(raw_obj) -> list[dict]:
    """解析單筆字典、成績陣列、或水魚／落雪／油猴匯出 JSON，回傳正規化成績清單。"""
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
        elif isinstance(raw_obj.get("bests"), list) or isinstance(raw_obj.get("new_bests"), list):
            candidates = list(raw_obj.get("bests") or []) + list(raw_obj.get("new_bests") or [])
    out = []
    for item in candidates:
        if isinstance(item, dict) and (item.get("song_name") or item.get("title")):
            out.append(_normalize_raw_score_record(item))
    if not out:
        raise ValueError("未在 JSON 中找到包含 song_name / title 的有效成績記錄")
    return out


def create_b30_template_clip(
    record_detail: dict,
    style_cfg: dict,
    images_dir: str,
    videos_dir: str,
    existing_clips: Optional[list] = None,
    video_path: str = "",
    duration: int = 10,
) -> dict:
    """依成績欄位用當前 B30 模版生成成績底圖，並組裝為可插入時間軸的 main 片段。"""
    from utils.ImageUtils import generate_single_image

    rec = _normalize_raw_score_record(record_detail)
    existing_ids = {str(c.get("clip_id") or "") for c in (existing_clips or [])}
    raw_cid = str(rec.get("clip_id") or "").strip()
    if not raw_cid or "_" not in raw_cid:
        n = 31
        while f"Best_{n}" in existing_ids:
            n += 1
        raw_cid = f"Best_{n}"
    elif raw_cid in existing_ids:
        prefix, num_part = raw_cid.split("_", 1)
        n = int(num_part) + 1 if num_part.isdigit() else 31
        while f"{prefix}_{n}" in existing_ids:
            n += 1
        raw_cid = f"{prefix}_{n}"
    rec["clip_id"] = raw_cid

    bg_dir = os.path.join(images_dir, "background")
    os.makedirs(bg_dir, exist_ok=True)
    generate_single_image(rec, style_cfg, bg_dir)

    prefix, idx_str = raw_cid.split("_", 1)
    card_path = os.path.normpath(os.path.join(bg_dir, f"{prefix}_{idx_str}.png"))

    diff_lbl = REVERSE_LEVEL_LABELS.get(rec["level_index"], "MASTER")
    cand_vid = (video_path or "").strip()
    if not cand_vid:
        auto_vid = os.path.normpath(os.path.join(videos_dir, f"{rec['id']}-{diff_lbl}.mp4"))
        if is_artifact_valid(auto_vid):
            cand_vid = auto_vid

    dur_val = max(1, int(duration or 10))
    return {
        "id": rec["id"],
        "clip_id": raw_cid,
        "song_name": rec["song_name"],
        "artist": rec["artist"],
        "level_cn": rec["level_cn"],
        "level_jp": rec["level_jp"],
        "level_int": rec["level_int"],
        "level": rec["level"],
        "level_next": rec["level_next"],
        "level_index": rec["level_index"],
        "score": rec["score"],
        "rating": rec["rating"],
        "full_combo": rec["full_combo"],
        "full_chain": rec["full_chain"],
        "play_count": rec.get("play_count"),
        "main_image": card_path,
        "full_image": None,
        "video": cand_vid,
        "duration": dur_val,
        "start": 0,
        "end": dur_val,
        "text": "",
    }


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
