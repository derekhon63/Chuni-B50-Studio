"""`/api/edit/*` 路由：時間軸事件的 FastAPI 端點（NiceGUI 頁面與純前端 JS 之間的橋）。

三層拆分的最後一段：前端 `web/components/timeline.js` 只按 `{type: ...}` 發事件，
業務規則全部走 `core.timeline_ops`，回應固定 `{ok, payload}` 讓 JS 直接重掛。

硬規則：
- 這個檔不准 import nicegui（只 import fastapi / starlette 與 core），
  所以 tests/test_edit_api.py 用 `TestClient` 就能驗整條事件 → 存檔 → 新 payload 的鏈路。
- 事件處理只有一個入口（`_apply_event` 內 dispatch），不為每個 type 開路由。
- 失敗一律 HTTP 200 + `{ok: False, message}`：沒有 rerun 了，4xx 只會讓前端炸掉。
- 失敗時原檔不動：所有變更先在記憶體做，全部成功才 `save_video_config`（原子寫）。

設計取捨：`EditSession` 只存 UI 輕狀態（選了哪份存檔、選了哪一段），業務資料每次從
`video_configs.json` 重新讀；這樣多個前端事件不會看到過期快照。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body

from core import save_index
from core.contracts import CoreError, NotReady
from core.paths import DEFAULT_SAVE_ROOT
from core.timeline_ops import (
    add_oped_page,
    delete_main_clip,
    delete_oped_page,
    load_video_config,
    move_main_clip,
    move_oped_page,
    reorder_section_clip,
    resize_section_clip,
    save_video_config,
    sort_main_clips_countdown,
    split_timeline_clip,
)
from core.timeline_payload import build_timeline_payload

_SECTIONS = ("intro", "main", "ending")
_STATE_EVENTS = ("select", "select_text_seg")
_MUTATING_EVENTS = (
    "move_left",
    "move_right",
    "delete",
    "resize",
    "reorder",
    "add_intro",
    "add_ending",
    "sort_countdown",
    "split_clip",
)


class EditSession:
    """時間軸頁的 UI 輕狀態：哪份存檔 + 目前選中哪一段；不存 video_config。

    `root` 可注入：預設跟正式環境一樣是 core.paths.DEFAULT_SAVE_ROOT（`b30_datas`），
    測試傳暫存目錄，不動真實存檔。
    """

    def __init__(
        self,
        root: str = DEFAULT_SAVE_ROOT,
        username: str = "",
        save_id: str = "",
    ) -> None:
        self.root = root or DEFAULT_SAVE_ROOT
        self.username = str(username or "")
        self.save_id = str(save_id or "")
        self.section = "main"
        self.idx = 0
        self.text_seg_idx = 0

    def select_save(self, username: str, save_id: str) -> bool:
        """設定目前存檔；換了存檔就把選取重置回 main[0]。回傳該存檔是否真的存在。"""
        new_username = str(username or "")
        new_save_id = str(save_id or "")
        changed = (new_username != self.username) or (new_save_id != self.save_id)
        self.username = new_username
        self.save_id = new_save_id
        if changed:
            self.section = "main"
            self.idx = 0
            self.text_seg_idx = 0
        return self.paths() is not None

    def paths(self) -> Optional[dict]:
        """目前存檔的 paths（core.save_index.entry_for）；沒選或目錄不存在回 None。"""
        if not (self.username and self.save_id):
            return None
        entry = save_index.entry_for(self.username, self.save_id, root=self.root)
        return dict(entry["paths"]) if entry else None

    def payload(self) -> dict:
        """讀 video_configs.json 並轉成前端 payload；沒有可編輯存檔丟 NotReady。"""
        paths = self.paths()
        if not paths:
            raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
        video_config = load_video_config(paths["video_config"])
        return build_timeline_payload(
            video_config,
            self.section,
            self.idx,
            self.text_seg_idx,
        )


# ---------------------------------------------------------------------------
# 事件參數解析：前端來的東西一律當不可信輸入，壞掉要變成 {ok: False} 而不是 500。
# ---------------------------------------------------------------------------


def _as_int(value, label: str) -> int:
    if isinstance(value, bool) or value is None:
        raise CoreError("invalid_argument", f"{label}必須是整數（收到 {value!r}）")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise CoreError("invalid_argument", f"{label}必須是整數（收到 {value!r}）") from None


def _require_section(value) -> str:
    section = str(value or "").strip()
    if section not in _SECTIONS:
        raise CoreError("unknown_section", f"未知區段: {section or '（空）'}")
    return section


def _items(video_config: dict, section: str) -> list:
    items = video_config.get(section)
    return items if isinstance(items, list) else []


def _require_index(items: list, idx: int, section: str) -> None:
    if not (0 <= idx < len(items)):
        raise CoreError(
            "index_out_of_range",
            f"{section} 只有 {len(items)} 段，索引 {idx} 超界。",
        )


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


def _ok_payload(session: EditSession) -> dict:
    return {"ok": True, "payload": session.payload()}


def _unknown_event(event_type: str) -> dict:
    # 刻意保留空 type 的原文，讓「前端送了什麼」在訊息裡看得出來。
    return {"ok": False, "message": f"未知事件: {event_type}"}


def _event_target(session: EditSession, event: dict) -> tuple:
    """取得本次操作要動的 (section, idx)：以事件帶的參數優先，否則用目前選取。

    timeline.js 的 move／delete／split 只送 `{type}`，操作對象就是目前選取；保留
    事件可覆寫的寫法，讓其他呼叫端（或離線腳本）不必先送一次 select。
    """
    has_section = event.get("section") is not None
    has_idx = event.get("idx") is not None
    if not (has_section or has_idx):
        return session.section, session.idx
    section = _require_section(event.get("section")) if has_section else session.section
    idx = _as_int(event.get("idx"), "索引") if has_idx else session.idx
    if idx < 0:
        raise CoreError("index_out_of_range", f"索引不能是負數（收到 {idx}）")
    return section, idx


def _apply_event(session: EditSession, event: dict) -> dict:
    """單一入口：依 event["type"] dispatch。變更類事件成功後存檔並回新 payload。"""
    event_type = str(event.get("type") or "").strip()

    # --- 純選取（不碰檔案） ---------------------------------------------------
    if event_type == "select":
        session.section = _require_section(event.get("section"))
        session.idx = _as_int(event.get("idx"), "索引")
        if session.idx < 0:
            raise CoreError("index_out_of_range", f"索引不能是負數（收到 {session.idx}）")
        session.text_seg_idx = 0
        return _ok_payload(session)

    if event_type == "select_text_seg":
        session.section = _require_section(event.get("section"))
        session.idx = _as_int(event.get("idx"), "索引")
        if session.idx < 0:
            raise CoreError("index_out_of_range", f"索引不能是負數（收到 {session.idx}）")
        session.text_seg_idx = max(0, _as_int(event.get("seg_idx", 0), "文字段索引"))
        return _ok_payload(session)

    if event_type not in _MUTATING_EVENTS:
        return _unknown_event(event_type)

    # --- 變更類：先拿存檔與最新 video_config，全部成功才寫回 -------------------
    paths = session.paths()
    if not paths:
        raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
    video_config = load_video_config(paths["video_config"])

    if event_type in ("move_left", "move_right"):
        delta = -1 if event_type == "move_left" else 1
        section, target_idx = _event_target(session, event)
        items = _items(video_config, section)
        _require_index(items, target_idx, section)
        if section == "main":
            new_idx = move_main_clip(video_config, target_idx, delta)
        else:
            new_idx = move_oped_page(video_config, section, target_idx, delta)
        session.section = section
        session.idx = new_idx
        session.text_seg_idx = 0

    elif event_type == "delete":
        section, target_idx = _event_target(session, event)
        items = _items(video_config, section)
        _require_index(items, target_idx, section)
        if section == "main":
            new_idx = delete_main_clip(video_config, target_idx)
        else:
            new_idx = delete_oped_page(video_config, section, target_idx)
        session.section = section
        session.idx = new_idx
        session.text_seg_idx = 0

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
        if session.section == section:
            session.idx = _shift_index(session.idx, from_idx, to_idx)

    elif event_type in ("add_intro", "add_ending"):
        section = "intro" if event_type == "add_intro" else "ending"
        new_idx = add_oped_page(video_config, section)
        session.section = section
        session.idx = new_idx
        session.text_seg_idx = 0

    elif event_type == "sort_countdown":
        main_items = _items(video_config, "main")
        old_key = _selection_key(main_items, session.idx) if session.section == "main" else None
        sorted_items = sort_main_clips_countdown(main_items)
        video_config["main"] = sorted_items
        if session.section == "main":
            found = _find_selection(sorted_items, old_key)
            session.idx = found if found is not None else 0
            session.idx = max(0, min(session.idx, len(sorted_items) - 1))

    elif event_type == "split_clip":
        section, target_idx = _event_target(session, event)
        items = _items(video_config, section)
        _require_index(items, target_idx, section)
        raw_offset = event.get("offset_sec")
        split_offset = None if raw_offset in (None, "") else _as_int(raw_offset, "切點")
        new_idx = split_timeline_clip(
            video_config,
            section,
            target_idx,
            split_offset=split_offset,
        )
        session.section = section
        session.idx = new_idx
        session.text_seg_idx = 0

    save_video_config(paths["video_config"], video_config)
    return _ok_payload(session)


def _dispatch(session: EditSession, event: dict) -> dict:
    """呼叫 _apply_event；任何失敗都把 UI 選取還原，保證「失敗＝狀態不變」。"""
    snapshot = (session.section, session.idx, session.text_seg_idx)
    try:
        return _apply_event(session, event)
    except Exception:
        session.section, session.idx, session.text_seg_idx = snapshot
        raise


def build_edit_router(session: EditSession) -> APIRouter:
    """建立 `/api/edit/state` 與 `/api/edit/event` 兩條路由。"""
    router = APIRouter()

    @router.get("/api/edit/state")
    def read_state() -> dict:
        """目前選取狀態 + 時間軸 payload；沒有可編輯存檔回 HTTP 200 + ok=false。"""
        try:
            return {"ok": True, "payload": session.payload()}
        except NotReady as exc:
            return {"ok": False, "ready": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "ready": False, "message": exc.message}

    @router.post("/api/edit/event")
    def post_event(event: dict = Body(default=None)) -> dict:
        """JS 事件唯一入口（body 必須是含 type 的 JSON 物件）。"""
        if not isinstance(event, dict) or not event:
            return {"ok": False, "message": "事件格式錯誤：body 必須是 JSON 物件"}
        try:
            return _dispatch(session, event)
        except NotReady as exc:
            return {"ok": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "message": exc.message}
        except (TypeError, ValueError) as exc:
            return {"ok": False, "message": f"參數不合法：{exc}"}
        except Exception as exc:  # noqa: BLE001 - UI 端點不能把 500 丟給前端
            return {"ok": False, "message": f"事件處理失敗：{exc}"}

    return router
