"""時間軸事件 → video_config 的變更（core 業務層；不碰 HTTP、不碰 UI）。

`app_ui/edit_api.py` 只做「解析請求 → 載入 config → 呼叫這裡 → 需要時存檔 → 回 payload」。
事件語義與舊 Streamlit 頁面一致（12 種：select／select_text_seg／move_left／move_right／
delete／resize／reorder／add_intro／add_ending／sort_countdown／split_clip／set_trim）。
`set_trim` 是 V2 新增的播放器設點事件：只動 `main` 的 `start`/`end`，整數秒寫回。

失敗語義：這裡只拋 `CoreError`；呼叫端（app_ui）負責「失敗＝選取不變」的快照還原與存檔。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from core.contracts import CoreError
from core.schema import SECTIONS, VideoConfig
from core.timeline_ops import (
    add_oped_page,
    delete_main_clip,
    delete_oped_page,
    move_main_clip,
    move_oped_page,
    reorder_section_clip,
    resize_section_clip,
    sort_main_clips_countdown,
    split_timeline_clip,
)

MUTATING_EVENTS = (
    "move_left", "move_right", "delete", "resize", "reorder",
    "add_intro", "add_ending", "sort_countdown", "split_clip", "set_trim",
)
SELECT_EVENTS = ("select", "select_text_seg")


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


__all__ = [
    "MUTATING_EVENTS",
    "SELECT_EVENTS",
    "EditSelection",
    "EditResult",
    "apply_event",
    "select_event",
    "set_trim_event",
]
