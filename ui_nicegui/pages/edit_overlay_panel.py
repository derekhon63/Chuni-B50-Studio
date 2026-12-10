"""③ 剪輯「素材庫」面板：貼圖圖層（新增／改 x,y,scale,opacity／刪除）＋新增片段的類型選擇。

為什麼獨立一支：`edit_inspector.py` 承載文案／分段／評論圖後已 300 行上下，貼圖清單（每張
四個數值控件＋兩個動作）再放進去就撞 350 行預算，所以按職責切開；共用的小工具（讀單段快照、
把控件值轉 float、重抓 Program 預覽幀）借自 `edit_inspector`，不複製第二份。

新增片段（存檔曲目／過渡影片／B30 模版卡／舊卡）的類型 chip 留在這裡，選中後把表單委託
`edit_insert_panel`（表單本體在 `edit_insert_forms`，這裡不持有插入邏輯）。

紅線：
- 路徑只當字串送進 `core.clip_edit_ops.upsert_overlay_image`，UI 不驗檔、不碰磁碟
  （路徑不存在由 core 丟 `overlay_path_missing`，這裡照訊息顯示）；
- 數值一律轉 float 才丟 core：core 的 `_as_number` 只收 int/float，字串會丟 `overlay_invalid`；
- 每次操作成功後用回傳的 `overlay_images` **就地重繪清單**（`@ui.refreshable`），
  只另外重抓左側 Program 預覽幀，不整頁重畫（時間軸 DOM 完全沒動）。
"""
from __future__ import annotations

from nicegui import ui

from core import clip_edit_ops, paths
from ui_nicegui import widgets
from ui_nicegui.pages import edit_insert_panel
from ui_nicegui.pages.edit_inspector import (
    _as_float,
    _file_name,
    _load_detail,
    _refresh_preview,
)

# 新增片段類型：chip 文案 → `edit_insert_panel.insert_form` 的 kind。
INSERT_MODES = (
    ("b30_song", "存檔曲目"),
    ("transition", "過渡影片"),
    ("b30_template", "B30 模版卡"),
    ("old_card", "舊卡"),
)

# 貼圖數值控件的 (鍵, 步進, 下界, 上界)：座標是 0–1 比例，scale 契約是 (0.01, 2.0]。
OVERLAY_FIELDS = (
    ("x", 0.01, 0.0, 1.0),
    ("y", 0.01, 0.0, 1.0),
    ("scale", 0.01, 0.01, 2.0),
    ("opacity", 0.05, 0.0, 1.0),
)


def media_tab(session, state: dict, clip_id: str, refresh) -> None:
    """素材庫：上面是貼圖圖層，下面是新增片段（類型 chip＋對應表單）。

    主軌 0 段（`clip_id` 為空）時只掛「新增片段」：貼圖要有片段才有意義，
    但第一段必須能從這裡插進來，否則 T11～T14 在空主軌上等於死路。
    """
    if not clip_id:
        edit_insert_panel.sync_insert_state(session, state)
        edit_insert_panel.background_status_block(session, state, refresh)
        insert_area(session, state, refresh)
        return

    cache = {"items": None}

    @ui.refreshable
    def lists() -> None:
        items = cache.pop("items", None)
        if items is None:
            detail = _load_detail(session, state, clip_id) or {}
            items = list(detail.get("overlay_images") or [])
        ui.label(f"目前貼圖圖層：{len(items)} 張" if items else "目前貼圖圖層：—").classes(
            "text-[11px] wb-muted")
        for overlay in items:
            _overlay_row(session, state, clip_id, overlay, cache, lists)

    ui.label("插入圖片圖層（座標是 0–1 比例，scale 0.01–2.0，opacity 0–1）").classes(
        "text-xs wb-muted")
    path_input = ui.input(
        "本機圖片路徑／data 內相對路徑",
        placeholder="例如 b30_datas\\overlay\\logo.png 或 D:\\pics\\a.png",
    ).props("dense outlined").classes("w-full")
    new_fields = _overlay_controls({"x": 0.5, "y": 0.5, "scale": 0.25, "opacity": 1.0})
    with ui.row().classes("gap-2 items-center flex-wrap"):
        ui.button(
            "新增貼圖圖層",
            on_click=_add_overlay(session, state, clip_id, path_input, new_fields, cache, lists),
        ).props("dense no-caps")
        ui.label("UI 不驗檔；路徑不存在時 core 會擋（overlay_path_missing）。").classes(
            "text-[11px] wb-muted")
    lists()
    ui.separator()
    edit_insert_panel.sync_insert_state(session, state)
    edit_insert_panel.background_status_block(session, state, refresh)
    insert_area(session, state, refresh)


def insert_area(session, state: dict, refresh) -> None:
    """新增片段：4 個類型 chip，選中後在下方掛 `edit_insert_panel` 的對應表單。

    公開入口：素材庫 tab 用它；Phase 3 若要「主軌 0 段時也能插入第一段」，可在檢查器之外
    單獨 mount 這一塊（不需要選中 clip_id）。
    """

    @ui.refreshable
    def form_area() -> None:
        edit_insert_panel.insert_form(state.get("insert_kind") or "b30_song",
                                      session, state, refresh)

    with ui.row().classes("gap-1 flex-wrap items-center"):
        ui.label("新增類型").classes("text-xs wb-muted")
        for kind, label in INSERT_MODES:
            widgets.chip(label, state.get("insert_kind") == kind,
                         _pick_insert_kind(state, kind, form_area))
    form_area()


def _pick_insert_kind(state: dict, kind: str, form_area):
    def on_pick() -> None:
        state["insert_kind"] = kind
        form_area.refresh()
    return on_pick


def _overlay_row(session, state: dict, clip_id: str, overlay: dict, cache: dict, lists) -> None:
    with ui.card().classes("w-full gap-1 p-2"):
        with ui.row().classes("w-full items-center gap-2"):
            url = session.media_url(paths.resolve_data_path(str(overlay.get("path") or "")))
            if url:
                ui.image(url).classes("rounded").style(
                    "height:44px;width:44px;object-fit:contain")
            ui.label(f"{overlay.get('id') or '—'}｜{_file_name(overlay.get('path'))}").classes(
                "text-[11px] wb-muted break-all flex-1")
        fields = _overlay_controls(overlay)
        with ui.row().classes("gap-2"):
            ui.button(
                "保存這張",
                on_click=_save_overlay(session, state, clip_id, overlay, fields, cache, lists),
            ).props("dense no-caps")
            ui.button(
                "刪除圖層",
                on_click=_delete_overlay(session, state, clip_id, overlay, cache, lists),
            ).props("dense flat no-caps")


def _overlay_controls(values: dict) -> dict:
    """四個數值控件（value 一律給 float，用戶清空時靠 `_overlay_payload` 回退預設）。"""
    fields = {}
    with ui.row().classes("w-full items-center gap-1"):
        for key, step, low, high in OVERLAY_FIELDS:
            fields[key] = ui.number(key, value=float(values.get(key) or 0.0), step=step,
                                    min=low, max=high).props("dense").classes("w-20")
    return fields


def _overlay_payload(overlay: dict, fields: dict) -> dict:
    """控件值 → core 要的純 dict（一律 float；字串會讓 core 丟 overlay_invalid）。"""
    out = {"id": str(overlay.get("id") or ""), "path": str(overlay.get("path") or "")}
    for key, _step, _low, _high in OVERLAY_FIELDS:
        out[key] = _as_float(fields[key].value, float(overlay.get(key) or 0.0))
    return out


def _add_overlay(session, state: dict, clip_id: str, path_input, fields: dict,
                 cache: dict, lists):
    async def on_add() -> None:
        overlay = _overlay_payload({}, fields)
        overlay["path"] = str(path_input.value or "").strip()
        if not overlay["path"]:
            widgets.notify_safe("請先填入圖片路徑", type="warning")
            return
        await _apply_overlay(session, state, clip_id, overlay, cache, lists, "貼圖已新增")
    return on_add


def _save_overlay(session, state: dict, clip_id: str, overlay: dict, fields: dict,
                  cache: dict, lists):
    async def on_save() -> None:
        await _apply_overlay(session, state, clip_id, _overlay_payload(overlay, fields),
                             cache, lists, "貼圖已保存")
    return on_save


async def _apply_overlay(session, state: dict, clip_id: str, overlay: dict,
                         cache: dict, lists, done: str) -> None:
    """新增／覆蓋一張貼圖；成功後用回傳的 `overlay_images` 就地重繪清單（不整頁重來）。"""
    result = await widgets.run_task(
        session, "保存貼圖圖層", clip_edit_ops.upsert_overlay_image,
        dict(session.paths() or {}), state["section"], clip_id, overlay)
    if not result["ok"] or not widgets.notify_safe(done, type="positive"):
        return
    cache["items"] = list((result["result"] or {}).get("overlay_images") or [])
    lists.refresh()
    _refresh_preview()


def _delete_overlay(session, state: dict, clip_id: str, overlay: dict, cache: dict, lists):
    async def on_delete() -> None:
        result = await widgets.run_task(
            session, "刪除貼圖圖層", clip_edit_ops.delete_overlay_image,
            dict(session.paths() or {}), state["section"], clip_id,
            str(overlay.get("id") or ""))
        if not result["ok"] or not widgets.notify_safe("貼圖已刪除", type="positive"):
            return
        cache["items"] = list((result["result"] or {}).get("overlay_images") or [])
        lists.refresh()
        _refresh_preview()
    return on_delete


__all__ = ["insert_area", "media_tab"]
