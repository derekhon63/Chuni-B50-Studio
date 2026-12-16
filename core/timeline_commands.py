"""時間軸事件 → video_config 的變更（core 業務層；不碰 HTTP、不碰 UI）。

`app_ui/edit_api.py` 只做「解析請求 → 載入 config → 呼叫這裡 → 需要時存檔 → 回 payload」。
事件語義與舊 Streamlit 頁面一致（12 種：select／select_text_seg／move_left／move_right／
delete／resize／reorder／add_intro／add_ending／sort_countdown／split_clip／set_trim）。
`set_trim` 是 V2 新增的播放器設點事件：只動 `main` 的 `start`/`end`，整數秒寫回。

失敗語義：這裡只拋 `CoreError`；呼叫端（app_ui）負責「失敗＝選取不變」的快照還原與存檔。
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional

from core.card_library import card_to_clip, list_cards
from core.contracts import CoreError, NotReady
from core.paths import (
    DATA_ROOT,
    DOWNLOADS_DIR,
    TRANSITIONS_DIR,
    read_global_config,
    resolve_data_path,
)
from core.schema import SECTIONS, VideoConfig
from core.timeline_ops import (
    add_main_clip,
    add_oped_page,
    build_custom_main_clip,
    build_main_clip_from_b30,
    create_b30_template_clip,
    delete_main_clip,
    delete_oped_page,
    find_clip_index,
    import_transition_video,
    list_inserted_clips,
    load_video_config,
    move_main_clip,
    move_oped_page,
    reorder_section_clip,
    resize_section_clip,
    resolve_insert_index,
    save_video_config,
    sort_main_clips_countdown,
    split_timeline_clip,
    start_background_clip_download,
    restart_inserted_clip_download,
)

MUTATING_EVENTS = (
    "move_left", "move_right", "delete", "resize", "reorder",
    "add_intro", "add_ending", "sort_countdown", "split_clip", "set_trim",
)
SELECT_EVENTS = ("select", "select_text_seg")

# T11～T14 的統一插入入口支援的片段類型
INSERT_KINDS = ("b30_song", "custom_clip", "transition", "b30_template", "old_card")


@dataclass(frozen=True)
class EditSelection:
    """時間軸目前選取（UI 輕狀態；核心只當參數收）。"""

    section: str = "main"
    idx: int = 0
    text_seg_idx: int = 0


@dataclass(frozen=True)
class EditResult:
    """一次事件的結果：改完之後的選取，以及是否動了檔案。"""

    selection: EditSelection
    changed: bool
    message: str = ""


# --------------------------------------------------------------------- 參數解析
def _as_int(value, label: str) -> int:
    if isinstance(value, bool) or value is None:
        raise CoreError("invalid_argument", f"{label}必須是整數（收到 {value!r}）")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise CoreError("invalid_argument", f"{label}必須是整數（收到 {value!r}）") from None


def _require_section(value) -> str:
    section = str(value or "").strip()
    if section not in SECTIONS:
        raise CoreError("unknown_section", f"未知區段: {section or '（空）'}")
    return section


def _items(video_config: VideoConfig, section: str) -> list:
    items = video_config.get(section)
    return items if isinstance(items, list) else []


def _require_index(items: list, idx: int, section: str) -> None:
    if not (0 <= idx < len(items)):
        raise CoreError("index_out_of_range",
                        f"{section} 只有 {len(items)} 段，索引 {idx} 超界。")


def _shift_index(idx: int, from_idx: int, to_idx: int) -> int:
    """拖放重排後，被選中的索引要跟著移動（與被拖那塊無關時也可能被擠位）。"""
    if idx == from_idx:
        return to_idx
    if from_idx < to_idx and from_idx < idx <= to_idx:
        return idx - 1
    if to_idx < from_idx and to_idx <= idx < from_idx:
        return idx + 1
    return idx


def _selection_key(items: list, idx: int) -> Optional[tuple]:
    if 0 <= idx < len(items):
        item = items[idx]
        return (str(item.get("clip_id") or ""), str(item.get("id") or ""))
    return None


def _find_selection(items: list, key: Optional[tuple]) -> Optional[int]:
    if not key:
        return None
    for i, item in enumerate(items):
        if (str(item.get("clip_id") or ""), str(item.get("id") or "")) == key:
            return i
    return None


def _event_target(selection: EditSelection, event: dict) -> tuple[str, int]:
    """本次操作要動的 (section, idx)：事件帶的參數優先，否則用目前選取。

    前端只送 `{type}` 時，操作對象就是目前選取；保留事件可覆寫的寫法，讓離線腳本
    不必先送一次 select。
    """
    has_section = event.get("section") is not None
    has_idx = event.get("idx") is not None
    if not (has_section or has_idx):
        return selection.section, selection.idx
    section = _require_section(event.get("section")) if has_section else selection.section
    idx = _as_int(event.get("idx"), "索引") if has_idx else selection.idx
    if idx < 0:
        raise CoreError("index_out_of_range", f"索引不能是負數（收到 {idx}）")
    return section, idx


# --------------------------------------------------------------- set_trim 參數
def _as_time(value, label: str) -> float:
    """時間參數：只收有限非負數；bool／None／非數字／負數一律 invalid_argument。"""
    if isinstance(value, bool) or value is None:
        raise CoreError("invalid_argument", f"{label}必須是有限數字（收到 {value!r}）")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise CoreError("invalid_argument",
                        f"{label}必須是有限數字（收到 {value!r}）") from None
    if not math.isfinite(seconds) or seconds < 0:
        raise CoreError("invalid_argument",
                        f"{label}必須是有限非負數（收到 {value!r}）")
    return seconds


def _optional_video_duration(value) -> Optional[float]:
    """只採信「有限正數」的 video_duration；缺值／非數字／<= 0 視同未提供。"""
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _stored_seconds(value, fallback: float) -> float:
    """存檔欄位轉數字；缺值或壞值用 fallback（不讓既有老存檔卡住設點）。"""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return fallback
    return seconds if math.isfinite(seconds) else fallback


def _current_range(item: dict) -> tuple[int, int]:
    """現存整數秒 (start, end)；缺 end 時用 start＋duration 補，並保證 start < end。"""
    start = max(0, int(round(_stored_seconds(item.get("start"), 0.0))))
    if item.get("end") is None:
        end = start + max(1, int(round(_stored_seconds(item.get("duration"), 1.0))))
    else:
        end = int(round(_stored_seconds(item.get("end"), float(start + 1))))
    return start, max(start + 1, end)


# --------------------------------------------------------------------- 事件
def select_event(selection: EditSelection, event: dict) -> EditResult:
    """純選取：只改 UI 選取，不動檔案。"""
    section = _require_section(event.get("section"))
    idx = _as_int(event.get("idx"), "索引")
    if idx < 0:
        raise CoreError("index_out_of_range", f"索引不能是負數（收到 {idx}）")
    text_seg_idx = 0
    if event.get("type") == "select_text_seg":
        text_seg_idx = max(0, _as_int(event.get("seg_idx", 0), "文字段索引"))
    return EditResult(EditSelection(section, idx, text_seg_idx), changed=False)


def set_trim_event(video_config: VideoConfig, selection: EditSelection,
                   event: dict) -> EditResult:
    """設定 `main` 段的入點／出點（播放器「設入點／設出點」按鈕的後端）。

    為什麼另成一條事件而不是重用 `resize`：`resize` 只改 duration 並把 `end` 往後推，
    播放器要的是「把此刻的 currentTime 定成 in 或 out」。存檔契約仍是整數秒
    （`start`／`end`／`duration`），浮點時間四捨五入後才寫回。

    邊界（見 DSH_PLAYER_SOP 第四節 P1）：
    - `which` 只收 `in`／`out`；`time` 必須是有限非負數，否則 invalid_argument。
    - 有合法正數 `video_duration` 時先夾上界，否則下限 0。
    - 整數秒上界 `max_sec = max(1, floor(video_duration))`：寫回的 `end` 一定不超過它，
      所以四捨五入不會把出點寫到實際片長之外（片長 119.699 → `end` 最大 119）。
    - 設入點推過原出點 → 出點讓到 `new_start + 1`；影片不夠長時退回片尾前 1 秒。
    - 設出點推過原入點 → 入點退到 `new_end - 1`。
    - `intro`／`ending` 沒有 start/end，丟 trim_unsupported_section。
    """
    which = str(event.get("which") or "").strip()
    if which not in ("in", "out"):
        raise CoreError("invalid_argument",
                        f"which 只接受 in／out（收到 {which or '（空）'}）")
    seconds = _as_time(event.get("time"), "time")
    section, idx = _event_target(selection, event)
    if section != "main":
        raise CoreError(
            "trim_unsupported_section",
            f"{section} 段只有 duration 欄位（沒有 start／end），不能設出入點。",
        )
    items = _items(video_config, section)
    _require_index(items, idx, section)

    video_duration = _optional_video_duration(event.get("video_duration"))
    max_sec = None
    if video_duration is not None:
        max_sec = max(1, int(math.floor(video_duration)))
        seconds = min(seconds, video_duration)

    item = items[idx]
    start, end = _current_range(item)
    if which == "in":
        new_start = max(0, int(round(seconds)))
        new_end = end
        if new_end <= new_start:
            new_end = new_start + 1
            if max_sec is not None and new_end > max_sec:
                new_end = max_sec
                new_start = max(0, new_end - 1)
    else:
        new_start = start
        new_end = max(1, int(round(seconds)))
        if max_sec is not None:
            new_end = min(max_sec, new_end)
        if new_start >= new_end:
            new_start = max(0, new_end - 1)

    item["start"] = new_start
    item["end"] = new_end
    item["duration"] = max(1, new_end - new_start)
    return EditResult(EditSelection(section, idx, selection.text_seg_idx), changed=True)


def apply_event(video_config: VideoConfig, selection: EditSelection, event: dict) -> EditResult:
    """依 event["type"] 改 video_config；成功回新的選取，失敗丟 CoreError（不改檔案）。"""
    event_type = str(event.get("type") or "").strip()
    if event_type in SELECT_EVENTS:
        return select_event(selection, event)
    if event_type not in MUTATING_EVENTS:
        raise CoreError("unknown_event", f"未知事件: {event_type}")

    section = selection.section
    idx = selection.idx
    text_seg_idx = selection.text_seg_idx

    if event_type in ("move_left", "move_right"):
        delta = -1 if event_type == "move_left" else 1
        section, target_idx = _event_target(selection, event)
        _require_index(_items(video_config, section), target_idx, section)
        if section == "main":
            idx = move_main_clip(video_config, target_idx, delta)
        else:
            idx = move_oped_page(video_config, section, target_idx, delta)
        text_seg_idx = 0

    elif event_type == "delete":
        section, target_idx = _event_target(selection, event)
        _require_index(_items(video_config, section), target_idx, section)
        if section == "main":
            idx = delete_main_clip(video_config, target_idx)
        else:
            idx = delete_oped_page(video_config, section, target_idx)
        text_seg_idx = 0

    elif event_type == "resize":
        section = _require_section(event.get("section"))
        idx = _as_int(event.get("idx"), "索引")
        duration = _as_int(event.get("duration"), "時長")
        _require_index(_items(video_config, section), idx, section)
        applied = resize_section_clip(video_config, section, idx, duration)
        if applied < 1:
            raise CoreError("invalid_duration", f"時長不合法：{duration}")

    elif event_type == "reorder":
        section = _require_section(event.get("section"))
        from_idx = _as_int(event.get("from_idx"), "來源索引")
        to_idx = _as_int(event.get("to_idx"), "目標索引")
        items = _items(video_config, section)
        _require_index(items, from_idx, section)
        _require_index(items, to_idx, section)
        reorder_section_clip(video_config, section, from_idx, to_idx)
        if selection.section == section:
            idx = _shift_index(selection.idx, from_idx, to_idx)

    elif event_type in ("add_intro", "add_ending"):
        section = "intro" if event_type == "add_intro" else "ending"
        idx = add_oped_page(video_config, section)
        text_seg_idx = 0

    elif event_type == "sort_countdown":
        main_items = _items(video_config, "main")
        old_key = _selection_key(main_items, selection.idx) if selection.section == "main" else None
        sorted_items = sort_main_clips_countdown(main_items)
        video_config["main"] = sorted_items
        if selection.section == "main":
            found = _find_selection(sorted_items, old_key)
            idx = found if found is not None else 0
            idx = max(0, min(idx, len(sorted_items) - 1))

    elif event_type == "split_clip":
        section, target_idx = _event_target(selection, event)
        _require_index(_items(video_config, section), target_idx, section)
        raw_offset = event.get("offset_sec")
        split_offset = None if raw_offset in (None, "") else _as_int(raw_offset, "切點")
        idx = split_timeline_clip(video_config, section, target_idx, split_offset=split_offset)
        text_seg_idx = 0

    elif event_type == "set_trim":
        return set_trim_event(video_config, selection, event)

    return EditResult(EditSelection(section, idx, text_seg_idx), changed=True)


# ------------------------------------------------- T11～T14 統一插入入口
def _insert_error_result() -> dict:
    """插入結果的固定形狀；失敗時 index=-1、clip_id=""，error 為人話。"""
    return {
        "ok": False,
        "index": -1,
        "clip_id": "",
        "download_job_id": None,
        "error": "",
        "error_code": "",
        "message": "",
    }


def _as_insert_int(value, default: int, label: str = "數值") -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise CoreError("invalid_argument", f"{label}必須是整數（收到 {value!r}）") from None


def _as_insert_float(value, default: float, label: str = "數值") -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        raise CoreError("invalid_argument", f"{label}必須是數字（收到 {value!r}）") from None


def _payload_record(payload: dict) -> dict:
    """payload 裡取成績記錄：支援 `record`／`song`／`record_detail`，或整份 payload 就是記錄。"""
    for key in ("record", "song", "record_detail"):
        value = payload.get(key)
        if isinstance(value, dict):
            return dict(value)
    return dict(payload)


def _resolve_dir(value, default) -> str:
    """目錄參數：顯式值優先；相對路徑一律錨到 DATA_ROOT（寫檔前才不會寫錯地方）。"""
    raw = str(value or default or "").strip()
    return raw if os.path.isabs(raw) else resolve_data_path(raw)


def _relative_to_data_root(path: str) -> str:
    """把 DATA_ROOT 內的絕對路徑寫回存檔慣用的相對形式；不在其下就原樣保留。"""
    raw = str(path or "").strip()
    if not raw:
        return ""
    absolute = os.path.abspath(raw)
    root = os.path.abspath(DATA_ROOT)
    try:
        relative = os.path.relpath(absolute, root)
    except ValueError:
        return raw
    if relative == os.pardir or relative.startswith(os.pardir + os.sep) or os.path.isabs(relative):
        return raw
    return relative


# 存檔路徑組裡「是檔案／目錄路徑」的鍵（與 `core.schema.SavePaths` 一致）；做 I/O 前要
# 經 resolve_data_path 錨到 DATA_ROOT，否則 GUI 沒 chdir 時相對路徑會落在地一條錯路。
_SAVE_PATH_KEYS = (
    "raw_file", "data_file", "meta_file", "config_yt", "config_bi", "custom_style",
    "video_config", "old_video_config", "exported_b30_search_config",
    "image_dir", "output_video_dir",
)


def _resolved_save_paths(save_paths: dict) -> dict:
    resolved = dict(save_paths)
    for key in _SAVE_PATH_KEYS:
        value = str(resolved.get(key) or "").strip()
        if value:
            resolved[key] = resolve_data_path(value)
    return resolved


def _store_relative_assets(clip: dict) -> dict:
    """插入前把片段素材路徑轉回存檔慣用的相對形式（絕對路徑下游也吃，但格式要一致）。"""
    for key in ("main_image", "full_image", "video"):
        value = str(clip.get(key) or "").strip()
        if value:
            clip[key] = _relative_to_data_root(value)
    return clip


def _transition_duration(value):
    """時長參數：0／空＝自動（回 None 給 import_transition_video 自己探）。"""
    if value is None or value == "":
        return None
    seconds = _as_insert_int(value, 0, "影片時長")
    return seconds if seconds > 0 else None


def _global_config_or_empty() -> dict:
    try:
        return read_global_config() or {}
    except Exception:  # noqa: BLE001 - 全局配置缺失只讓背景下載失敗，不該擋住插入
        return {}


def _build_transition_clip(payload: dict) -> dict:
    """過渡影片：本機路徑或上傳位元組 → 匯入 TRANSITIONS_DIR 並回 main 片段。"""
    src_path = str(payload.get("src_path") or "").strip()
    uploaded = payload.get("uploaded_bytes")
    if isinstance(uploaded, bytearray):
        uploaded = bytes(uploaded)
    if uploaded is not None and not isinstance(uploaded, bytes):
        raise CoreError("invalid_argument", "uploaded_bytes 必須是影片的二進位內容")
    if not src_path and uploaded is None:
        raise CoreError("invalid_payload", "請上傳過渡影片，或填入有效的本機影片路徑")
    transitions_dir = _resolve_dir(payload.get("transitions_dir"), TRANSITIONS_DIR)
    clip = import_transition_video(
        str(payload.get("title") or payload.get("song_name") or ""),
        transitions_dir,
        src_path=src_path or None,
        uploaded_bytes=uploaded,
        original_name=str(payload.get("original_name") or "") or None,
        duration=_transition_duration(payload.get("duration")),
        start=_as_insert_int(payload.get("start"), 0, "入點"),
        no_sound=bool(payload.get("no_sound", False)),
    )
    # 落盤用絕對目錄（DATA_ROOT 錨定），存檔欄位仍寫相對路徑（既有存檔格式）。
    clip["video"] = _relative_to_data_root(clip.get("video") or "")
    return clip


def insert_main_clip(save_paths, kind, payload, *, section="main", current_idx=0) -> dict:
    """T11～T14 的統一「插入 main 片段」命令：讀配置→建片段→插到定位→落盤。

    `kind`：`b30_song`／`custom_clip`／`transition`／`b30_template`／`old_card`。
    `payload` 支援的共同鍵：`insert_mode`（after_current／n1_b30_boundary／end，
    預設 after_current）、`videos_dir`（本地影片目錄覆寫）、`transitions_dir`（過渡落盤
    目錄覆寫）。其餘鍵依 kind：b30_song 收成績記錄（record／song／整份 payload）＋可選
    start／duration／text；custom_clip 收 song_name（必填）／artist／level_index／score／
    level／video_path／start／duration／text；transition 收 src_path／uploaded_bytes／
    original_name／title／duration／no_sound；b30_template 收成績記錄＋region／video_path／
    is_other_card；old_card 收 card（完整小卡）或 card_id＋default_duration。

    失敗不拋：一律回 `{ok: False, error: 人話, error_code}`，且不落盤（CoreError／NotReady
    都轉成文字）；成功回新片段 index、最終 clip_id，b30_template 缺片時另有
    `download_job_id`（背景下載任務 id）。`section` 目前只支援 main。
    """
    result = _insert_error_result()
    try:
        if not isinstance(save_paths, dict):
            raise CoreError("invalid_argument", "缺少存檔路徑組（save_paths）")
        kind = str(kind or "").strip()
        if kind not in INSERT_KINDS:
            raise CoreError(
                "invalid_argument",
                f"未知的插入類型：{kind or '（空）'}（只支援 {'／'.join(INSERT_KINDS)}）",
            )
        if str(section or "main").strip() != "main":
            raise CoreError("unsupported_section", "插入片段目前只支援主軌（main）")
        payload = payload if isinstance(payload, dict) else {}

        resolved_paths = _resolved_save_paths(save_paths)
        config_path = str(resolved_paths.get("video_config") or "").strip()
        if not config_path:
            raise CoreError("video_config_missing", "存檔路徑組缺少 video_config，無法插入片段")
        video_config = load_video_config(config_path)

        insert_mode = str(payload.get("insert_mode") or "after_current").strip().lower()
        insert_at = resolve_insert_index(video_config.get("main") or [], insert_mode, current_idx)
        current_ids = [c.get("clip_id") for c in (video_config.get("main") or [])
                       if isinstance(c, dict)]
        videos_dir = str(payload.get("videos_dir") or DOWNLOADS_DIR)

        if kind == "b30_song":
            song = _payload_record(payload)
            if not str(song.get("song_name") or song.get("title") or "").strip():
                raise CoreError("invalid_payload", "缺少曲目資料（song_name），無法插入 B30 曲目")
            # 卡片底圖在 <save>/images/background（與 core.save_ops 建存檔時同一條路徑）；
            # 只傳 images 根目錄會讓「圖其實在」被誤判成缺圖。
            from core.card_jobs import CARD_SUBDIR

            image_dir = os.path.join(str(resolved_paths.get("image_dir") or ""), CARD_SUBDIR)
            new_clip = build_main_clip_from_b30(
                song,
                image_dir,
                videos_dir,
                start=_as_insert_int(payload.get("start"), 5, "入點"),
                duration=_as_insert_int(payload.get("duration"), 10, "時長"),
                text=str(payload.get("text") or ""),
            )
        elif kind == "custom_clip":
            song_name = str(payload.get("song_name") or payload.get("title") or "").strip()
            if not song_name:
                raise CoreError("invalid_payload", "請先填曲名（自訂片段的曲名必填）")
            new_clip = build_custom_main_clip(
                song_name,
                artist=str(payload.get("artist") or ""),
                level_index=_as_insert_int(payload.get("level_index"), 3, "難度索引"),
                score=_as_insert_int(payload.get("score"), 1009000, "分數"),
                level=_as_insert_float(payload.get("level"), 14.0, "定數"),
                clip_id=str(payload.get("clip_id") or ""),
                main_image=str(payload.get("main_image") or ""),
                video_path=str(payload.get("video_path") or payload.get("src_path") or ""),
                start=_as_insert_int(payload.get("start"), 0, "入點"),
                duration=_as_insert_int(payload.get("duration"), 10, "時長"),
                text=str(payload.get("text") or ""),
                song_id=str(payload.get("song_id") or payload.get("id") or ""),
            )
        elif kind == "transition":
            new_clip = _build_transition_clip(payload)
        elif kind == "b30_template":
            record = _payload_record(payload)
            if not str(record.get("song_name") or record.get("title") or "").strip():
                raise CoreError("invalid_payload", "缺少成績資料（至少要有曲名），無法插入 B30 模版卡")
            new_clip = create_b30_template_clip(
                record,
                {},
                str(resolved_paths.get("image_dir") or ""),
                videos_dir,
                existing_clips=list(video_config.get("main") or []),
                video_path=str(payload.get("video_path") or record.get("video_path") or ""),
                duration=_as_insert_int(payload.get("duration"), 10, "時長"),
                region=str(payload.get("region") or ""),
                is_other_card=bool(payload.get("is_other_card", True)),
                save_paths=resolved_paths,
            )
        else:  # old_card
            card = payload.get("card") if isinstance(payload.get("card"), dict) else None
            if card is None:
                card_id = str(payload.get("card_id") or "").strip()
                if not card_id:
                    raise CoreError("invalid_payload", "缺少 card_id（或 card 資料），無法插入舊卡")
                card = next((c for c in list_cards(resolved_paths)
                             if str(c.get("card_id") or "") == card_id), None)
                if card is None:
                    raise CoreError("card_not_found", f"小卡庫找不到這張卡：{card_id}")
            new_clip = card_to_clip(
                card,
                current_ids,
                default_duration=_as_insert_int(payload.get("default_duration"), 10, "預設時長"),
            )

        _store_relative_assets(new_clip)
        new_clip["inserted"] = True
        new_clip["insert_kind"] = kind
        index = add_main_clip(video_config, new_clip, insert_at=insert_at)
        save_video_config(config_path, video_config)

        clip_id = str(new_clip.get("clip_id") or "")
        song_label = str(new_clip.get("song_name") or "")
        download_job_id = None
        message = f"已插入 {clip_id} · {song_label}"
        if kind == "b30_template" and not new_clip.get("video"):
            try:
                g_config = payload.get("g_config")
                if not isinstance(g_config, dict):
                    g_config = _global_config_or_empty()
                save_id = os.path.basename(os.path.dirname(os.path.abspath(config_path)))
                job = start_background_clip_download(
                    save_id, clip_id, new_clip, config_path, videos_dir, g_config)
                download_job_id = str(job.get("job_id") or "") or None
                message += "，背景下載已啟動"
            except Exception as exc:  # noqa: BLE001 - 插入已成功，背景啟動失敗只回報不翻盤
                message += f"，但背景下載啟動失敗：{exc}"
        elif kind == "b30_template":
            message += "（已匹配本地影片）"

        result.update({
            "ok": True,
            "index": index,
            "clip_id": clip_id,
            "download_job_id": download_job_id,
            "message": message,
        })
    except NotReady as exc:
        result.update(error=str(exc) or "前置資料不足，暫時不能插入", error_code="not_ready")
    except CoreError as exc:
        result.update(error=exc.message, error_code=exc.code)
    except FileNotFoundError as exc:
        result.update(error=str(exc), error_code="file_not_found")
    except ValueError as exc:
        result.update(error=str(exc) or "參數不合法", error_code="invalid_argument")
    except OSError as exc:
        result.update(error=f"寫入剪輯配置時出錯：{exc}", error_code="io_failed")
    except Exception as exc:  # noqa: BLE001 - 插入入口對 UI 保證不拋，錯誤一律轉文字
        result.update(error=f"插入片段失敗：{exc}", error_code="insert_failed")
    return result


def delete_clip_by_id(save_paths, clip_id, *, section="main") -> dict:
    """依 clip_id 刪除一段並寫回；實際刪除走既有 `apply_event({"type": "delete"})`。

    回傳 `{"clip_id", "section", "index", "deleted_index", "remaining"}`：
    `index` 是刪除後 core 建議的選取索引。
    """
    config_path = str((save_paths or {}).get("video_config") or "").strip()
    if not config_path:
        raise CoreError("video_config_missing", "存檔路徑組缺少 video_config，無法刪除片段")
    name = str(section or "main").strip() or "main"
    video_config = load_video_config(config_path)
    deleted_index = find_clip_index(video_config, name, clip_id)
    result = apply_event(
        video_config, EditSelection(name, deleted_index, 0), {"type": "delete"})
    save_video_config(config_path, video_config)
    remaining = len(video_config.get(name) or [])
    return {
        "clip_id": str(clip_id or ""),
        "section": name,
        "index": int(result.selection.idx),
        "deleted_index": deleted_index,
        "remaining": remaining,
    }


# 與 timeline_ops 的別名對齊，避免兩個入口各寫一套。
delete_clip = delete_clip_by_id


__all__ = [
    "INSERT_KINDS",
    "MUTATING_EVENTS",
    "SELECT_EVENTS",
    "EditSelection",
    "EditResult",
    "apply_event",
    "delete_clip",
    "delete_clip_by_id",
    "insert_main_clip",
    "list_inserted_clips",
    "restart_inserted_clip_download",
    "select_event",
    "set_trim_event",
]
