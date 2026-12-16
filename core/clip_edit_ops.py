"""剪輯清單的存檔層入口：按穩定 `clip_id` 列片段、換順序、改起止秒、換影片來源，
以及單段剪輯的文案／分段拆刪／貼圖圖層／單段評論圖。

為什麼要有這一層：`timeline_ops` 的 ID 版函式只動記憶體裡的 `video_config`；UI／CLI 需要
「讀檔 → 改 → 原子寫回」的單一入口，否則每個回呼都要自己拼 load/save（兩個入口同時寫
同一個檔就等著壞）。所有函式回傳的是給畫面用的純 dict，不含 UI 物件。

「畫一張評論圖」與「存一份時間軸」刻意放在同一層：兩者都要按同一套 id／分段規則定位同一個
clip，分成兩個入口只會讓「UI 顯示第 2 段、檔案卻寫第 1 段」這種錯有機會發生。

區段代號沿用存檔格式：`main`／`intro`／`ending`。
"""
from __future__ import annotations

import copy
import os
import uuid

from core import oped_templates, page_utils, paths, preview, text_render, timeline_ops, variables, video_source_ops
from core.contracts import CoreError, NotReady
from core.schema import SECTIONS


def _config_file(save_paths) -> str:
    path = str((save_paths or {}).get("video_config") or "")
    if not path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 video_configs.json）")
    return path


def _section(section) -> str:
    name = str(section or "").strip() or "main"
    if name not in SECTIONS:
        raise CoreError("section_invalid",
                        f"軌道只接受 {'／'.join(SECTIONS)}（收到 {section!r}）")
    return name


def _load(save_paths) -> dict:
    return dict(timeline_ops.load_video_config(_config_file(save_paths)))


def _save(save_paths, config: dict) -> None:
    timeline_ops.save_video_config(_config_file(save_paths), config)


def _clip_key(item: dict) -> str:
    """一段的穩定識別碼：main 用 `clip_id`，intro／ending 只有 `id`（見 schema.OpEdClip）。

    刻意只轉呼叫 `timeline_ops._clip_key`，不在這裡抄第二份實作：識別碼規則（含 `.strip()`
    的去空白口徑）只能有一個真源。兩邊各寫一份時，只要一邊漏了 strip，就會出現「清單列得
    出來、依同一個 id 卻找不到」的分歧——那種 bug 只會在跨模組組合時才炸，最難查。
    """
    return timeline_ops._clip_key(item)


def _name_of(item: dict, index: int) -> str:
    for key in ("song_name", "text", "clip_id", "id"):
        value = str((item or {}).get(key) or "").strip()
        if value:
            return value[:24]
    return f"片段 {index + 1}"


def _video_exists(video) -> bool:
    """該段引用的影片檔是否真的可用（存在且非零位元組）。

    UI 紅線不准自己 `os.path.exists`，所以存在性由 core 回報。存檔裡的 `video` 可能是
    `videos\\downloads\\...` 這種相對 `DATA_ROOT` 的格式，也可能是使用者挑的絕對路徑，
    一律先 `paths.resolve_data_path` 再判；空字串（沒有指定來源）直接 False。
    """
    raw = str(video or "").strip()
    if not raw:
        return False
    return paths.is_artifact_valid(paths.resolve_data_path(raw))


def list_clips(save_paths, section="main") -> list[dict]:
    """列出一條軌道的片段（依目前順序），給清單式編輯器畫表用。"""
    name = _section(section)
    config = _load(save_paths)
    clips = []
    for index, item in enumerate(config.get(name) or []):
        item = item if isinstance(item, dict) else {}
        video = str(item.get("video") or "")
        clips.append({
            "index": index,
            "clip_id": _clip_key(item),
            "name": _name_of(item, index),
            "start": item.get("start"),
            "end": item.get("end"),
            "duration": item.get("duration"),
            "video": video,
            # T10：UI 判斷「刪除本地視頻」是否可點，不准自己碰檔案系統
            "video_exists": _video_exists(video),
            "is_transition": bool(item.get("is_transition")),
        })
    return clips


def move_clip(save_paths, section, clip_id, delta) -> dict:
    """依 clip_id 上下移動一段並寫回；回 `{"clip_id","index"}`。"""
    name = _section(section)
    config = _load(save_paths)
    index = timeline_ops.move_clip_by_id(config, name, clip_id, delta)
    _save(save_paths, config)
    return {"clip_id": str(clip_id or ""), "index": index}


def set_range(save_paths, section, clip_id, *, start=None, end=None,
              duration=None) -> dict:
    """依 clip_id 改入出點／時長並寫回；回改後的 `{"clip_id","start","end","duration"}`。"""
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.set_clip_range_by_id(
        config, name, clip_id, start=start, end=end, duration=duration)
    _save(save_paths, config)
    return {"clip_id": _clip_key(item) or str(clip_id or ""),
            "start": item.get("start"), "end": item.get("end"),
            "duration": item.get("duration")}


def set_video_file(save_paths, section, clip_id, path) -> dict:
    """把某段換成本機檔案並寫回；回 `{"clip_id","video"}`（絕對路徑）。"""
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.set_clip_video(config, name, clip_id, path)
    _save(save_paths, config)
    return {"clip_id": str(item.get("clip_id") or clip_id),
            "video": str(item.get("video") or "")}


def set_video_url(save_paths, section, clip_id, url) -> dict:
    """下載一條 YouTube／Bilibili 連結並把某段換成它；回 `{"clip_id","video",...}`。

    先確認 clip 真的存在才下載（不然白等幾分鐘才發現 clip_id 打錯）。
    """
    name = _section(section)
    config = _load(save_paths)
    timeline_ops.get_clip_by_id(config, name, clip_id)
    downloaded = video_source_ops.download_url(url)
    item = timeline_ops.set_clip_video(config, name, clip_id, downloaded["path"])
    _save(save_paths, config)
    return {"clip_id": str(item.get("clip_id") or clip_id),
            "video": str(item.get("video") or ""),
            "platform": downloaded.get("platform"),
            "video_id": downloaded.get("video_id"),
            "url": downloaded.get("url")}


# ---------------------------------------------------------------- 文案／分段／貼圖／評論圖
# 為什麼把「文案、分段、貼圖、評論圖」也收進這一層：它們動的是同一份 `video_configs.json`
# 裡同一段 clip 的不同欄位。若各自在 UI 或 CLI 拼 load/save，兩個入口只要有一個晚寫回，
# 就會把另一個剛存的欄位整段蓋掉。這裡一律「讀檔 → 改 → 原子寫回」，且只碰自己那個欄位。

# 缺省值與 `core/nle_payload.py:_overlays_payload` 讀取時用的預設完全一致：那支是畫面端
# 的口徑，這裡是寫入端，兩邊給不同預設就會出現「存進去 0.5、畫面上卻在 0」的假象。
_OVERLAY_DEFAULTS = {"x": 0.5, "y": 0.5, "scale": 0.25, "opacity": 1.0}
# scale 的合法區間是 (0.01, 2.0]：下界刻意留一個「嚴格大於 0.01」的最小值，
# 否則夾到 0.01 本身就落在開區間外，貼圖會縮成 0 寬。
_OVERLAY_SCALE_MIN = 0.0101
_OVERLAY_SCALE_MAX = 2.0


def _safe_int(value, default: int) -> int:
    """把存檔裡的數字欄位轉成 int；壞值退回預設（讀舊存檔不能因為一個爛欄位就整個炸）。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value, default: float) -> float:
    """同上，for 貼圖的 x／y／scale／opacity（舊存檔可能缺鍵或存成字串）。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_number(value, label: str) -> float:
    """寫入前的嚴格數字校驗：貼圖參數不是數字就擋，不猜、不靜默轉 0。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CoreError("overlay_invalid", f"貼圖 {label} 必須是數字（收到 {value!r}）")
    return float(value)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _segment_index(seg_idx, length: int) -> int:
    """把 seg_idx 轉成合法分段索引；非整數或越界一律丟 segment_out_of_range。"""
    try:
        index = int(seg_idx)
    except (TypeError, ValueError):
        raise CoreError("segment_out_of_range",
                        f"分段索引必須是整數（收到 {seg_idx!r}）") from None
    if not (0 <= index < length):
        raise CoreError("segment_out_of_range",
                        f"分段索引超出範圍：{index}（這一段共 {length} 段）")
    return index


def _segments_of(item: dict) -> list:
    """回多段模式的 text_segments；單段（或壞值）回空 list。

    多段判定必須跟 `core/image_utils.py` 的 `render_all_images` 完全一致：
    `isinstance(segs, list) and len(segs) >= 2`（那支決定要不要生成 `{id}__seg{j}.png`）。
    這裡若改成 `len>=1`，兩邊對「這是不是多段」的看法就會分歧。
    """
    segs = item.get("text_segments")
    return segs if isinstance(segs, list) and len(segs) >= 2 else []


def _normalized_segments(item: dict) -> list[dict]:
    """正規化分段列表：每項固定 `{"start": int, "end": int, "text": str}`。

    單段模式沒有 `text_segments`，仍回一項（區間取整段、文字取 `item["text"]`），
    形狀與 `timeline_ops.split_clip_text_segment` 在沒有分段時自己補的那一項一致；
    這樣 UI 不必為單段／多段各寫一套渲染邏輯。
    """
    segs = _segments_of(item)
    if not segs:
        duration = max(1, _safe_int(item.get("duration"), 10))
        return [{"start": 0, "end": duration, "text": str(item.get("text") or "")}]
    out = []
    for seg in segs:
        seg = seg if isinstance(seg, dict) else {}
        start = max(0, _safe_int(seg.get("start"), 0))
        end = _safe_int(seg.get("end"), start + 1)
        out.append({"start": start, "end": max(start + 1, end),
                    "text": str(seg.get("text") or "")})
    return out


def _stored_overlay(overlay: dict) -> dict:
    """存檔裡的貼圖記錄只保留 `OverlayImage` 的六個鍵（丟掉 UI 塞進來的暫存欄位）。"""
    return {
        "id": str(overlay.get("id") or ""),
        "path": str(overlay.get("path") or ""),
        "x": _safe_float(overlay.get("x"), _OVERLAY_DEFAULTS["x"]),
        "y": _safe_float(overlay.get("y"), _OVERLAY_DEFAULTS["y"]),
        "scale": _safe_float(overlay.get("scale"), _OVERLAY_DEFAULTS["scale"]),
        "opacity": _safe_float(overlay.get("opacity"), _OVERLAY_DEFAULTS["opacity"]),
    }


def _overlays_of(item: dict) -> list[dict]:
    """列出某段的貼圖（六鍵副本；非物件的髒資料直接略過，不讓它漂到 UI）。"""
    return [_stored_overlay(ov) for ov in (item.get("overlay_images") or [])
            if isinstance(ov, dict)]


def _stored_overlay_path(resolved: str) -> str:
    """貼圖路徑的存檔慣例：落在 DATA_ROOT 之下就存相對路徑。

    存檔內其他素材（`b30_datas\\...`、`videos\\downloads\\...`）都是相對 DATA_ROOT 的形式，
    貼圖跟著同一套，別人才不用為了這一個欄位多寫一條解析規則；DATA_ROOT 外的檔案
    （使用者自己挑的圖）只能存絕對路徑，否則換台機器就指到不存在的相對位置。
    """
    absolute = os.path.abspath(resolved)
    root = os.path.abspath(paths.data_root())
    try:
        if os.path.commonpath([absolute, root]) == root:
            return os.path.relpath(absolute, root)
    except ValueError:  # 不同磁碟（Windows 上 commonpath 會丟這個）
        pass
    return absolute


def _new_overlay_id(existing_ids) -> str:
    """生成短唯一貼圖 id：`ov_<8 位 hex>`；碰撞就重抽。"""
    for _ in range(64):
        candidate = f"ov_{uuid.uuid4().hex[:8]}"
        if candidate not in existing_ids:
            return candidate
    raise CoreError("overlay_invalid", "無法產生不重複的貼圖 id（雜湊碰撞 64 次）")


def _normalize_overlay(overlay: dict, existing_ids) -> dict:
    """校驗＋夾取一張貼圖，回傳可直接寫進存檔的六鍵 dict。

    夾取而非報錯的欄位（x／y／opacity／scale）是「拖曳超出邊界」的正常操作結果：
    使用者把圖拖出畫布時，存 0／1 比擋下來好用。型別錯才是真錯，一律 `overlay_invalid`。
    """
    if not isinstance(overlay, dict):
        raise CoreError("overlay_invalid", f"貼圖必須是物件（收到 {type(overlay).__name__}）")
    raw_path = str(overlay.get("path") or "").strip().strip('"')
    if not raw_path:
        raise CoreError("overlay_path_missing", "請先指定貼圖圖片路徑")
    resolved = paths.resolve_data_path(raw_path)
    if not os.path.isfile(resolved):
        raise CoreError("overlay_path_missing", f"找不到貼圖檔：{resolved}")

    x = _clamp(_as_number(overlay.get("x", _OVERLAY_DEFAULTS["x"]), "x"), 0.0, 1.0)
    y = _clamp(_as_number(overlay.get("y", _OVERLAY_DEFAULTS["y"]), "y"), 0.0, 1.0)
    opacity = _clamp(_as_number(overlay.get("opacity", _OVERLAY_DEFAULTS["opacity"]),
                                "opacity"), 0.0, 1.0)
    scale = _clamp(_as_number(overlay.get("scale", _OVERLAY_DEFAULTS["scale"]), "scale"),
                   _OVERLAY_SCALE_MIN, _OVERLAY_SCALE_MAX)

    overlay_id = str(overlay.get("id") or "").strip()
    if not overlay_id:
        overlay_id = _new_overlay_id(existing_ids)
    return {"id": overlay_id, "path": _stored_overlay_path(resolved),
            "x": x, "y": y, "scale": scale, "opacity": opacity}


def _oped_markers(item: dict, section: str) -> None:
    """intro／ending 的文案改完要同步 `[静音]`／`[无底图]` 開關（main 沒有這些鍵）。"""
    if section in ("intro", "ending"):
        timeline_ops.apply_oped_markers(item)


def get_clip_detail(save_paths, section, clip_id) -> dict:
    """單段剪輯所需的純資料快照（文字、正規化分段、貼圖、時間、影片）。

    回的是副本不是存檔裡的 dict：UI 拿去做暫存編輯，若直接給原物件，未按「保存」的改動
    會透過共用參考漏回存檔（下一次 `_save` 就把它寫進去了）。
    """
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.get_clip_by_id(config, name, clip_id)
    return {
        "clip_id": _clip_key(item),
        "section": name,
        "text": str(item.get("text") or ""),
        "text_segments": _normalized_segments(item),
        "overlay_images": _overlays_of(item),
        "oped_template": copy.deepcopy(oped_templates.normalize_oped_template(item.get("oped_template"))),
        "start": item.get("start"),
        "end": item.get("end"),
        "duration": item.get("duration"),
        "video": str(item.get("video") or ""),
    }


def set_clip_text(save_paths, section, clip_id, text, *, seg_idx=None) -> dict:
    """寫某段的評論文案（單段或多段模式）並回寫存檔。

    單段模式（沒有多段 `text_segments`）一律寫 `item["text"]`；多段模式寫
    `text_segments[seg_idx].text`，並同步把 `item["text"]` 保持為第一段文字——存檔的
    `text` 是「這段的一句話摘要」，預覽／清單都讀它，兩邊一旦不同步就會顯示舊文案。
    單段模式下 `seg_idx=0` 視同寫整段（不憑空把一段升級成多段）；`seg_idx>0` 直接擋。
    """
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.get_clip_by_id(config, name, clip_id)
    new_text = str(text or "")

    segs = _segments_of(item)
    if not segs:
        if seg_idx is not None:
            # 長度 1：只有 0 合法，其餘（含非整數）由 _segment_index 擋成 segment_out_of_range
            _segment_index(seg_idx, 1)
        item["text"] = new_text
        _oped_markers(item, name)
    else:
        index = 0 if seg_idx is None else _segment_index(seg_idx, len(segs))
        seg = segs[index]
        if not isinstance(seg, dict):
            seg = {}
            segs[index] = seg
        seg["text"] = new_text
        item["text_segments"] = segs
        head = segs[0] if isinstance(segs[0], dict) else {}
        item["text"] = str(head.get("text") or "")
        _oped_markers(item, name)

    _save(save_paths, config)
    return {"clip_id": _clip_key(item), "section": name,
            "text": str(item.get("text") or ""),
            "text_segments": _normalized_segments(item)}


def split_text_segment(save_paths, section, clip_id, seg_idx: int = 0) -> dict:
    """把一段評論文字在中點拆成兩段並回寫存檔；回傳新的選中分段索引。

    真正的中點／時長重分配規則全在 `timeline_ops.split_clip_text_segment`（索引版），
    這裡只做「clip_id → 索引 → 寫檔」，不重寫第二套區間演算法。
    """
    name = _section(section)
    config = _load(save_paths)
    index = timeline_ops.find_clip_index(config, name, clip_id)
    try:
        wanted = int(seg_idx)
    except (TypeError, ValueError):
        raise CoreError("segment_out_of_range",
                        f"分段索引必須是整數（收到 {seg_idx!r}）") from None
    new_index = timeline_ops.split_clip_text_segment(config, name, index, wanted)
    item = config[name][index]
    _save(save_paths, config)
    return {"clip_id": _clip_key(item), "seg_idx": new_index,
            "text_segments": _normalized_segments(item)}


def delete_text_segment(save_paths, section, clip_id, seg_idx: int) -> dict:
    """刪掉一段評論文字並把它的時間併回相鄰分段；回傳新的選中分段索引。

    併回規則全走 `timeline_ops.delete_clip_text_segment`：時間軸不能出現空洞，
    否則那一段會變成「沒有文字但仍在播」的黑畫面。
    """
    name = _section(section)
    config = _load(save_paths)
    index = timeline_ops.find_clip_index(config, name, clip_id)
    try:
        wanted = int(seg_idx)
    except (TypeError, ValueError):
        raise CoreError("segment_out_of_range",
                        f"分段索引必須是整數（收到 {seg_idx!r}）") from None
    new_index = timeline_ops.delete_clip_text_segment(config, name, index, wanted)
    item = config[name][index]
    _save(save_paths, config)
    return {"clip_id": _clip_key(item), "seg_idx": new_index,
            "text_segments": _normalized_segments(item)}


def upsert_overlay_image(save_paths, section, clip_id, overlay: dict) -> dict:
    """新增／覆蓋一張貼圖並回寫存檔（同 `id` 覆蓋，否則追加）。

    座標是 0–1 的比例（與 `OverlayImage` 契約一致），不是像素：換解析度時比例才不用重算。
    寫進存檔的只有 `id/path/x/y/scale/opacity`——UI 的暫存欄位（選中狀態、原始檔名…）
    一旦混進去，下一次 `parse_video_config` 就會把未知鍵當成資料帶下去。
    """
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.get_clip_by_id(config, name, clip_id)
    existing = _overlays_of(item)
    merged = _normalize_overlay(overlay, {ov["id"] for ov in existing})

    result = list(existing)
    for i, ov in enumerate(result):
        if ov["id"] == merged["id"]:
            result[i] = merged
            break
    else:
        result.append(merged)
    item["overlay_images"] = result
    _save(save_paths, config)
    return {"clip_id": _clip_key(item), "overlay_id": merged["id"],
            "overlay_images": [dict(ov) for ov in result]}


ALLOWED_OVERLAY_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def save_overlay_upload(save_paths, filename: str, raw_bytes: bytes) -> dict:
    """把使用者上傳的貼圖圖片落檔到存檔目錄的 `overlays/`，回傳可存入設定檔的路徑。"""
    if not raw_bytes:
        raise CoreError("overlay_invalid", "上傳的圖片內容為空")
    base = os.path.basename(str(filename or "overlay.png")).strip()
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if ext not in ALLOWED_OVERLAY_EXTS:
        raise CoreError("overlay_invalid", "僅支援 PNG／JPG／WebP／GIF 圖片")
    image_dir = str((save_paths or {}).get("image_dir") or "")
    if not image_dir:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 image_dir）")
    overlay_dir = os.path.join(paths.resolve_data_path(image_dir), "overlays")
    os.makedirs(overlay_dir, exist_ok=True)
    safe_stem = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in stem).strip("_") or "overlay"
    saved_name = f"{safe_stem[:48]}_{uuid.uuid4().hex[:8]}{ext}"
    abs_path = os.path.abspath(os.path.join(overlay_dir, saved_name))
    with open(abs_path, "wb") as handle:
        handle.write(raw_bytes)
    root = os.path.abspath(paths.data_root())
    try:
        stored = os.path.relpath(abs_path, root) if os.path.commonpath([abs_path, root]) == root else abs_path
    except ValueError:
        stored = abs_path
    return {"path": stored, "filename": saved_name}


def delete_overlay_image(save_paths, section, clip_id, overlay_id: str) -> dict:
    """依 overlay id 刪掉一張貼圖並回寫存檔；找不到就丟 overlay_not_found。"""
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.get_clip_by_id(config, name, clip_id)
    wanted = str(overlay_id or "").strip()
    if not wanted:
        raise CoreError("overlay_not_found", "缺少貼圖 id（要刪哪一張？）")
    existing = _overlays_of(item)
    remaining = [ov for ov in existing if ov["id"] != wanted]
    if len(remaining) == len(existing):
        raise CoreError("overlay_not_found",
                        f"這一段找不到貼圖 id【{wanted}】")
    item["overlay_images"] = remaining
    _save(save_paths, config)
    return {"clip_id": _clip_key(item), "overlay_id": wanted,
            "overlay_images": [dict(ov) for ov in remaining]}


def render_clip_comment_image(save_paths, section, clip_id, *, seg_idx: int = 0) -> dict:
    """只渲染某一段的評論文字透明 PNG（不合成底圖），回傳實際落檔路徑與尺寸。

    為什麼要這個入口：③ 剪輯改完一句話要立刻看到「這張字卡長什麼樣」，而
    `image_utils.render_all_images` 是整份存檔全量重畫（含底圖、指紋快取、寫回
    `full_image`），拿它做單段預覽既慢又會把別的段一起寫。這裡只出「文字圖」那一張，
    設定檔完全不寫（`full_image` 仍由 `render_all_images` 統一寫回，避免兩處各寫一套）。

    落檔目錄／檔名刻意與 `core/image_utils.py:render_all_images` 逐字對齊（已核對
    1874-1879、1978、1988-2011 行）：
      - 目錄：`<image_dir>/text/`（該函式在 1874-1879 行建的就是 `image_root/text`）；
      - 檔名：單段 `{base_id}.png`、多段 `{base_id}__seg{j}.png`；
      - `base_id`：main 用 `seg['clip_id']`，intro／ending 用 `seg['id']`（1978 行）；
      - 回傳路徑是絕對路徑（該函式回傳的 `text_files` 也是解析後的絕對路徑）。
    這樣手動生成的預覽圖就是正式出圖那一張，不會出現「預覽看得到、出片卻沒有」的分歧。
    """
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.get_clip_by_id(config, name, clip_id)

    base_id = str(item.get("clip_id") or "") if name == "main" else str(item.get("id") or "")
    base_id = base_id.strip() or _clip_key(item)
    if not base_id:
        raise CoreError("clip_id_invalid", "這一段沒有可用的 id，無法決定評論圖檔名")

    segs = _segments_of(item)
    if segs:
        index = _segment_index(seg_idx, len(segs))
        seg = segs[index] if isinstance(segs[index], dict) else {}
        raw_text = str(seg.get("text") or "")
        file_name = f"{base_id}__seg{index}.png"
    else:
        # 單段模式只有一個「分段」：seg_idx 給 1 以上就是選錯段，擋下來而不是靜默出同張圖
        index = _segment_index(seg_idx, 1)
        raw_text = str(item.get("text") or "")
        file_name = f"{base_id}.png"

    clean_text = raw_text
    if name in ("intro", "ending"):
        # 片頭／片尾的 [静音]／[无底图] 是給渲染管線讀的開關，不是圖上的字，判空前要先剝掉
        clean_text, _ = page_utils.parse_oped_text_markers(raw_text)
    clean_text = (clean_text or "").strip()
    if not clean_text:
        raise NotReady("本段尚未填寫評論文案")

    cfg = preview.load_style_config((save_paths or {}).get("custom_style"))
    base_params, _position = preview.base_render_config(cfg, name)
    fonts_dir = paths.resolve_app_path(variables.font_path)
    eff = text_render.resolve_text_style_params(base_params, item.get("text_style"), fonts_dir)

    image_dir = str((save_paths or {}).get("image_dir") or "")
    if not image_dir:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 image_dir）")
    text_dir = os.path.join(paths.resolve_data_path(image_dir), "text")
    os.makedirs(text_dir, exist_ok=True)
    output_path = os.path.join(text_dir, file_name)

    rendered = text_render.render_text_to_image(text=clean_text, output_path=output_path, **eff)
    image, saved_path = rendered if isinstance(rendered, tuple) else (rendered, output_path)
    return {"clip_id": _clip_key(item), "section": name, "seg_idx": index,
            "path": os.path.abspath(saved_path),
            "width": int(image.width), "height": int(image.height)}


def set_oped_template(save_paths, section, clip_id, template: dict | None) -> dict:
    """設定或清除片頭／片尾片段的結構化模板（`oped_template`）。"""
    name = _section(section)
    if name not in ("intro", "ending"):
        raise CoreError("oped_template_section_invalid", "僅片頭（intro）與片尾（ending）支援版型模板")
    config = _load(save_paths)
    item = timeline_ops.get_clip_by_id(config, name, clip_id)
    normalized = oped_templates.normalize_oped_template(template)
    if normalized is None:
        item.pop("oped_template", None)
    else:
        item["oped_template"] = normalized
    _save(save_paths, config)
    return {
        "clip_id": _clip_key(item),
        "section": name,
        "oped_template": copy.deepcopy(normalized),
    }


__all__ = [
    "list_clips", "move_clip", "set_range", "set_video_file", "set_video_url",
    "get_clip_detail", "set_clip_text", "split_text_segment", "delete_text_segment",
    "upsert_overlay_image", "save_overlay_upload", "delete_overlay_image", "render_clip_comment_image",
    "set_oped_template",
]
