"""時間軸 API（薄轉接層）：HTTP → core → 存檔 → payload。

（自舊包 app_ui 過渡複製：純 HTTP 轉接、零業務邏輯；app_ui 驗收後刪除，屆時此份為唯一份。）


業務在 `core.timeline_commands.apply_event`；這裡不判斷事件語義、不碰 video_config 細節，
也不做檔案 I/O（一律經 `core.timeline_ops`／`core.save_index`）。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body

from core import clip_edit_ops, save_index, settings_ops, timeline_commands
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


# ---------------------------------------------------------------- 文案／樣式（RTE 回寫）
#
# 富文本編輯器（`web/components/rich_text.js`）回寫兩種 payload：`change`（文字）與
# `style`（樣式）。這裡只做「payload → core 入口」的翻譯：驗 body、挑鍵、把 core 的人話
# 轉成 `ok=false`；寫檔一律走 `core.clip_edit_ops.set_clip_text`／
# `core.settings_ops.update_customization`，本模組不碰檔案。
#
# RTE 送的是底線式鍵（`font_name`／`font_size`…），core 收的是 flat patch 鍵
# （`font`／`size`…）。只有列在下表的鍵有寫入入口；`color`／`stroke_color`／
# `line_spacing` 等 core 目前沒有入口的鍵**不可靜默丟掉**，一律回報在 `ignored`。
STYLE_KEY_MAP = (
    ("font_name", "font"),
    ("font_size", "size"),
    ("stroke_enable", "stroke_enable"),
    ("stroke_width", "stroke_width"),
    ("horizontal_align", "horizontal"),
)
STYLE_SUPPORTED = tuple(src for src, _ in STYLE_KEY_MAP)


class _BadRequest(Exception):
    """body 驗證失敗（args[0] 是人話）；端點一律轉成 `ok=false`，不回 4xx／500。"""


def _checked_text_body(body: Any) -> tuple:
    """驗 `/api/edit/text` 的 body，回 `(section, clip_id, text, seg_idx)`。

    只在這裡擋「型別不對」；「section 不合法／clip 不存在／seg_idx 超界」交給 core，
    免得同一套規則在 UI 再抄一份、兩邊口徑分岔。
    """
    if not isinstance(body, dict):
        raise _BadRequest("文案請求格式錯誤：body 必須是 JSON 物件")
    clip_id = body.get("clip_id")
    if not isinstance(clip_id, str) or not clip_id.strip():
        raise _BadRequest("缺少片段：clip_id 必須是非空字串（要改哪一段的文案）")
    if "text" not in body:
        raise _BadRequest("缺少文字：text 必須是字串（要清空就給空字串）")
    text = body["text"]
    if not isinstance(text, str):
        raise _BadRequest(f"文字必須是字串（收到 {type(text).__name__}）")
    seg_idx = body.get("seg_idx")
    if "seg_idx" in body and (isinstance(seg_idx, bool) or not isinstance(seg_idx, int)):
        raise _BadRequest(f"分段索引必須是整數（收到 {seg_idx!r}）")
    return str(body.get("section") or "main"), clip_id.strip(), text, seg_idx


def _checked_style_body(body: Any) -> tuple:
    """驗 `/api/edit/style` 的 body，回 `(patch, ignored)`：patch 已翻成 core 的 flat 鍵。

    `ignored` 是「body 裡實際出現、但 core 沒有寫入入口」的鍵名（排序）；支援的鍵照寫。
    一個可支援的鍵都沒有＝不寫檔，直接回 `ok=false`（免得一次空 patch 被當成成功）。
    """
    if not isinstance(body, dict):
        raise _BadRequest("樣式請求格式錯誤：body 必須是 JSON 物件")
    patch = {"section": str(body.get("section") or "main")}
    for source, target in STYLE_KEY_MAP:
        if source in body:
            patch[target] = body[source]
    ignored = sorted(key for key in body
                     if key != "section" and key not in STYLE_SUPPORTED)
    if len(patch) == 1:
        detail = "、".join(sorted(key for key in body if key != "section")) or "（空的）"
        raise _BadRequest("沒有可支援的樣式參數要寫入：本版只支援 "
                          + "、".join(STYLE_SUPPORTED) + f"；收到的是 {detail}")
    return patch, ignored


def build_edit_router(session: EditSession) -> APIRouter:
    """建立 `/api/edit/state`、`/api/edit/event`、`/api/edit/text`、`/api/edit/style` 四條路由。"""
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

    @router.post("/api/edit/text")
    def post_text(body: Any = Body(default=None)) -> dict:
        """寫某一段的文案（單段寫 `text`、多段寫 `text_segments[seg_idx]`）。

        型別在這裡擋，其餘（section／clip 不存在／seg_idx 超界）交給 core 的人話；
        任何失敗都不得寫檔：驗證全部發生在 `set_clip_text` 之前。
        """
        try:
            section, clip_id, text, seg_idx = _checked_text_body(body)
            paths = session.paths()
            if not paths:
                raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
            result = clip_edit_ops.set_clip_text(
                dict(paths), section, clip_id, text, seg_idx=seg_idx)
            return {"ok": True, "result": result}
        except _BadRequest as exc:
            return {"ok": False, "message": str(exc)}
        except NotReady as exc:
            return {"ok": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "message": exc.message}
        except (TypeError, ValueError) as exc:
            return {"ok": False, "message": f"參數不合法：{exc}"}
        except Exception as exc:  # noqa: BLE001 - UI 端點不能把 500 丟給前端
            return {"ok": False, "message": f"文案保存失敗：{exc}"}

    @router.post("/api/edit/style")
    def post_style(body: Any = Body(default=None)) -> dict:
        """寫全片文本渲染樣式（`customization.json`），並回報 core 尚未支援的鍵。

        `update_customization` 會先讀既有檔再深度合併：缺檔／壞檔一律 CoreError，
        這裡照 core 的人話回 `ok=false`，不自己補一份預設檔（那會把使用者樣式洗掉）。
        """
        try:
            patch, ignored = _checked_style_body(body)
            paths = session.paths()
            if not paths:
                raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
            result = settings_ops.update_customization(dict(paths), patch)
            return {"ok": True, "result": result, "ignored": ignored}
        except _BadRequest as exc:
            return {"ok": False, "message": str(exc)}
        except NotReady as exc:
            return {"ok": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "message": exc.message}
        except (TypeError, ValueError) as exc:
            return {"ok": False, "message": f"參數不合法：{exc}"}
        except Exception as exc:  # noqa: BLE001 - UI 端點不能把 500 丟給前端
            return {"ok": False, "message": f"樣式保存失敗：{exc}"}

    return router
