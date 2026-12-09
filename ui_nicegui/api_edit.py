"""時間軸 API（薄轉接層）：HTTP → core → 存檔 → payload。

（自舊包 app_ui 過渡複製：純 HTTP 轉接、零業務邏輯；app_ui 驗收後刪除，屆時此份為唯一份。）


業務在 `core.timeline_commands.apply_event`；這裡不判斷事件語義、不碰 video_config 細節，
也不做檔案 I/O（一律經 `core.timeline_ops`／`core.save_index`）。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body

from core import save_index, timeline_commands
from core.contracts import CoreError, NotReady
from core.paths import DEFAULT_SAVE_ROOT
from core.timeline_ops import load_video_config, save_video_config
from core.timeline_payload import build_timeline_payload


class EditSession:
    """時間軸頁的 UI 輕狀態：哪份存檔 + 目前選中哪一段；不存 video_config。"""

    def __init__(self, root: str = DEFAULT_SAVE_ROOT,
                 username: str = "", save_id: str = "") -> None:
        self.root = root or DEFAULT_SAVE_ROOT
        self.username = str(username or "")
        self.save_id = str(save_id or "")
        self.section = "main"
        self.idx = 0
        self.text_seg_idx = 0

    def select_save(self, username: str, save_id: str) -> bool:
        """設定目前存檔；換了存檔就把選取重置回 main[0]。回傳該存檔是否真的存在。"""
        new_username, new_save_id = str(username or ""), str(save_id or "")
        changed = (new_username != self.username) or (new_save_id != self.save_id)
        self.username, self.save_id = new_username, new_save_id
        if changed:
            self.section, self.idx, self.text_seg_idx = "main", 0, 0
        return self.paths() is not None

    def paths(self) -> Optional[dict]:
        if not (self.username and self.save_id):
            return None
        entry = save_index.entry_for(self.username, self.save_id, root=self.root)
        return dict(entry["paths"]) if entry else None

    def payload(self) -> dict:
        paths = self.paths()
        if not paths:
            raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
        video_config = load_video_config(paths["video_config"])
        return build_timeline_payload(video_config, self.section, self.idx, self.text_seg_idx)

    # ---- 選取（給 core 的 EditSelection 用） ------------------------------
    def selection(self) -> timeline_commands.EditSelection:
        return timeline_commands.EditSelection(self.section, self.idx, self.text_seg_idx)

    def apply(self, selection: timeline_commands.EditSelection) -> None:
        self.section = selection.section
        self.idx = selection.idx
        self.text_seg_idx = selection.text_seg_idx


def _dispatch(session: EditSession, event: dict) -> dict:
    """失敗＝狀態不變：先快照選取，任何異常都還原後再往上丟。"""
    snapshot = session.selection()
    try:
        event_type = str(event.get("type") or "").strip()
        result = timeline_commands.apply_event(
            # 純選取不需要 config：先處理，避免為了點一下去讀檔。
            {}, snapshot, event,
        ) if event_type in timeline_commands.SELECT_EVENTS else None

        if result is None:
            paths = session.paths()
            if not paths:
                raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
            video_config = load_video_config(paths["video_config"])
            result = timeline_commands.apply_event(video_config, snapshot, event)
            if result.changed:
                save_video_config(paths["video_config"], video_config)
        session.apply(result.selection)
        return {"ok": True, "payload": session.payload()}
    except Exception:
        session.apply(snapshot)
        raise


def build_edit_router(session: EditSession) -> APIRouter:
    """建立 `/api/edit/state` 與 `/api/edit/event` 兩條路由。"""
    router = APIRouter()

    @router.get("/api/edit/state")
    def read_state() -> dict:
        try:
            return {"ok": True, "payload": session.payload()}
        except NotReady as exc:
            return {"ok": False, "ready": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "ready": False, "message": exc.message}

    @router.post("/api/edit/event")
    def post_event(event: dict = Body(default=None)) -> dict:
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
