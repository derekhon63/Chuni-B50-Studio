"""時間軸 API（薄轉接層）：HTTP → core → 存檔 → payload。

（自舊包 app_ui 過渡複製：純 HTTP 轉接、零業務邏輯；app_ui 驗收後刪除，屆時此份為唯一份。）


業務在 `core.timeline_commands.apply_event`；這裡不判斷事件語義、不碰 video_config 細節，
也不做檔案 I/O（一律經 `core.timeline_ops`／`core.save_index`）。
"""
from __future__ import annotations

import math
from typing import Any, Optional

from fastapi import APIRouter, Body

from core import clip_edit_ops, save_index, settings_ops, timeline_commands
from core.audio_waveform import extract_timeline_waveforms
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
        self.overlay_rev = 0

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
    """失敗＝狀態不變：先快照選取，任何異常都還原後再往上丟。

    播放器事件（Step 1）在進 core 之前先分流：`update_overlay` 由 `_update_overlay`
    翻譯成 `clip_edit_ops.upsert_overlay_image`；`select_overlay`／`select_step` 在 core
    還沒有入口，一律回 `todo=true`（不假裝成功）。其餘 type 照舊交給
    `timeline_commands.apply_event`（未知 type 仍是 core 的 unknown_event）。
    """
    snapshot = session.selection()
    try:
        event_type = str(event.get("type") or "").strip()
        todo = TODO_EVENTS.get(event_type)
        if todo:
            return {"ok": False, "todo": True, "message": todo}
        if event_type == "update_overlay":
            return _update_overlay(session, event)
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


# ---------------------------------------------------------------- 播放器事件（Step 1）
#
# 舊倉播放器（`utils/NlePlayerComponent.py` 的 `_PLAYER_JS`）所有 emit 都經
# `setTriggerValue('action', ...)` 送出，共五種 type：`update_overlay`／`select_overlay`／
# `sync_clip`／`set_trim`／`select_step`。v2 現況與本步處置：
#   - `sync_clip`＝換選取的語義，core 已有 `SELECT_EVENTS`；Step 2 前端直接改送 `select`。
#   - `set_trim`：core 已實作，端點已通（見 `timeline_commands.set_trim_event`）。
#   - `update_overlay`：core 只有 upsert（要完整六鍵），由下面 `_update_overlay` 合併原值。
#   - `select_overlay`／`select_step`：core 沒有對應入口，回 `todo=true` 說清楚缺什麼。
TODO_EVENTS = {
    "select_overlay": (
        "core 尚未提供「伺服器端選取貼圖 id」的入口；"
        "本版由 player.js 端自行換算後送 select"
    ),
    "select_step": (
        "core 尚未提供「選取下一個／上一個片段」的入口；"
        "本版由 player.js 端自行換算後送 select"
    ),
}

_OVERLAY_NUMBER_FIELDS = ("x", "y", "scale", "opacity")


def _checked_overlay_body(event: Any) -> tuple:
    """驗 `update_overlay` 的 body，回 `(section, clip_id, overlay_id, patch)`。

    只在這裡擋型別與形狀（非空字串 id、有限數字、至少一個數值欄位）；section／clip 是否
    存在、數值要不要夾邊界交給 core（`get_clip_detail`／`_normalize_overlay`），避免同一套
    規則在 UI 再抄一份、兩邊口徑分岔。
    """
    clip_id = event.get("clip_id")
    if not isinstance(clip_id, str) or not clip_id.strip():
        raise _BadRequest("缺少片段：clip_id 必須是非空字串（要改哪一段的貼圖）")
    overlay_id = event.get("overlay_id")
    if not isinstance(overlay_id, str) or not overlay_id.strip():
        raise _BadRequest("缺少貼圖 id：overlay_id 必須是非空字串（要改哪一張貼圖）")
    patch = {}
    for key in _OVERLAY_NUMBER_FIELDS:
        if key not in event:
            continue
        value = event[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _BadRequest(f"貼圖 {key} 必須是數字（收到 {value!r}）")
        if not math.isfinite(float(value)):
            raise _BadRequest(f"貼圖 {key} 必須是有限數字（收到 {value!r}）")
        patch[key] = float(value)
    if not patch:
        raise _BadRequest("缺少要改的數值：x／y／scale／opacity 至少要給一個")
    return str(event.get("section") or "main"), clip_id.strip(), overlay_id.strip(), patch


def _update_overlay(session: EditSession, event: dict) -> dict:
    """播放器拖曳／縮放一次貼圖 → core upsert 落盤。

    為什麼不能把 body 直接丟給 core：`upsert_overlay_image` 要完整六鍵（尤其 `path`），
    而播放器只送被拖動的欄位。合併用的原值一律取自 `get_clip_detail` 的存檔副本，不從
    body 補（body 的 path 是畫面用的路徑，寫回會改壞存檔慣例）。本模組不碰檔案。
    """
    section, clip_id, overlay_id, patch = _checked_overlay_body(event)
    paths = session.paths()
    if not paths:
        raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
    detail = clip_edit_ops.get_clip_detail(dict(paths), section, clip_id)
    target = None
    for overlay in detail.get("overlay_images") or []:
        if str(overlay.get("id") or "") == overlay_id:
            target = overlay
            break
    if target is None:
        raise _BadRequest(f"這一段找不到貼圖 id【{overlay_id}】")
    merged = dict(target)
    merged.update(patch)
    merged["id"] = overlay_id
    merged["path"] = str(target.get("path") or "")
    result = clip_edit_ops.upsert_overlay_image(dict(paths), section, clip_id, merged)
    session.overlay_rev += 1
    return {"ok": True, "result": result}


def build_edit_router(session: EditSession) -> APIRouter:
    """建立 `/api/edit/state`、`/api/edit/event`、`/api/edit/text`、`/api/edit/style`、
    `/api/edit/waveforms` 五條路由。"""
    router = APIRouter()

    @router.get("/api/edit/state")
    def read_state() -> dict:
        try:
            return {"ok": True, "payload": session.payload()}
        except NotReady as exc:
            return {"ok": False, "ready": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "ready": False, "message": exc.message}

    @router.get("/api/edit/waveforms")
    def read_waveforms() -> dict:
        """A1 軌波形：FFmpeg 抽 dB 峰值（落盤快取），前端在時間軸首屏後背景抓。

        端點只轉接：解析目前存檔 → `core.audio_waveform.extract_timeline_waveforms`。
        抽不到音軌／缺片是資料狀態（`status` 欄位），不是 HTTP 錯誤；只有讀不到存檔或
        未預期例外才回 `ok=false`。
        """
        try:
            paths = session.paths()
            if not paths:
                raise NotReady("尚未選擇存檔", hint="先到「存檔」頁選一份存檔，再回到時間軸")
            video_config = load_video_config(paths["video_config"])
            waveforms = extract_timeline_waveforms(dict(paths), video_config)
            return {"ok": True, "waveforms": waveforms}
        except NotReady as exc:
            return {"ok": False, "message": str(exc)}
        except CoreError as exc:
            return {"ok": False, "message": exc.message}
        except Exception as exc:  # noqa: BLE001 - UI 端點不把 500 丟給前端
            return {"ok": False, "message": f"波形抽取失敗：{exc}"}

    @router.post("/api/edit/event")
    def post_event(event: dict = Body(default=None)) -> dict:
        if not isinstance(event, dict) or not event:
            return {"ok": False, "message": "事件格式錯誤：body 必須是 JSON 物件"}
        try:
            return _dispatch(session, event)
        except _BadRequest as exc:
            return {"ok": False, "message": str(exc)}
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
