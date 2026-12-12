"""③ 剪輯「素材庫」面板：貼圖圖層（新增／改 x,y,scale,opacity／刪除）＋新增片段的類型選擇。

為什麼獨立一支：`edit_inspector.py` 承載文案／分段後再塞貼圖清單（每張四個數值控件＋兩個
動作）就撞 350 行預算，所以按職責切開；共用的小工具（讀單段快照、把控件值轉 float、重抓
Program 預覽幀）借自 `edit_inspector`，不複製第二份。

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
from ui_nicegui import i18n, widgets
from ui_nicegui.pages import edit_insert_panel
from ui_nicegui.pages.edit_inspector import (
    _as_float,
    _file_name,
    _load_detail,
    _refresh_preview,
)

# 新增片段類型：chip 文案 key → `edit_insert_panel.insert_form` 的 kind。
INSERT_MODES = (
    ("b30_song", "edit.kind.b30_song"),
    ("transition", "edit.kind.transition"),
    ("b30_template", "edit.kind.b30_template"),
    ("old_card", "edit.kind.old_card"),
)

# 貼圖數值控件的 (鍵, 步進, 下界, 上界)：座標是 0–1 比例，scale 契約是 (0.01, 2.0]。
OVERLAY_FIELDS = (
    ("x", 0.01, 0.0, 1.0),
    ("y", 0.01, 0.0, 1.0),
    ("scale", 0.01, 0.01, 2.0),
    ("opacity", 0.05, 0.0, 1.0),
)


def media_tab(session, state: dict, clip_id: str, refresh) -> None:
    """素材庫：只留新增片段（類型 chip＋對應表單）。

    貼圖圖層已移到「评论 & 贴图」tab 的編輯器下方（`overlay_section`）；`clip_id` 保留在
    簽名裡給既有呼叫端相容，這裡不再使用。
    """
    edit_insert_panel.sync_insert_state(session, state)
    edit_insert_panel.background_status_block(session, state, refresh)
    insert_area(session, state, refresh)


def overlay_section(session, state: dict, clip_id: str) -> None:
    """貼圖圖層：圖片路徑、x／y／scale／opacity、新增鈕與現有清單（掛在評論區編輯器下方）。"""
    cache = {"items": None}

    @ui.refreshable
    def lists() -> None:
        items = cache.pop("items", None)
        if items is None:
            detail = _load_detail(session, state, clip_id) or {}
            items = list(detail.get("overlay_images") or [])
        if items:
            ui.label(i18n.t("edit.overlay.current", session.language,
                            count=len(items))).classes("text-[11px] wb-muted")
        else:
            ui.label(i18n.t("edit.overlay.current_empty", session.language)).classes(
                "text-[11px] wb-muted")
        for overlay in items:
            _overlay_row(session, state, clip_id, overlay, cache, lists)

    ui.label(i18n.t("edit.overlay.hint", session.language)).classes("text-xs wb-muted")
    holder = {"path": "", "name": ""}
    picked_label = ui.label("").classes("text-[11px] wb-muted")
    picked_label.visible = False

    async def on_upload(event) -> None:
        raw = event.content.read()
        name = str(getattr(event, "name", "") or "overlay.png")
        result = await widgets.run_task(
            session, i18n.t("edit.task.upload_overlay", session.language),
            clip_edit_ops.save_overlay_upload,
            dict(session.paths() or {}), name, raw)
        if not result["ok"]:
            return
        data = result["result"] or {}
        holder["path"] = str(data.get("path") or "")
        holder["name"] = str(data.get("filename") or name)
        picked_label.text = i18n.t("edit.overlay.uploaded", session.language, name=holder["name"])
        picked_label.visible = True
        widgets.notify_safe(picked_label.text, type="positive")

    ui.upload(
        on_upload=on_upload,
        auto_upload=True,
        max_file_size=16 * 1024 * 1024,
        label=i18n.t("edit.overlay.upload_label", session.language),
    ).props("flat dense accept=image/png,image/jpeg,image/webp,image/gif").classes("w-full")
    new_fields = _overlay_controls({"x": 0.5, "y": 0.5, "scale": 0.25, "opacity": 1.0})
    with ui.row().classes("gap-2 items-center flex-wrap"):
        ui.button(
            i18n.t("edit.overlay.add", session.language),
            on_click=_add_overlay(session, state, clip_id, holder, picked_label, new_fields, cache, lists),
        ).props("dense no-caps")
    lists()


def insert_area(session, state: dict, refresh) -> None:
    """新增片段：4 個類型 chip，選中後在下方掛 `edit_insert_panel` 的對應表單。

    公開入口：素材庫 tab 用它；Phase 3 若要「主軌 0 段時也能插入第一段」，可在檢查器之外
    單獨 mount 這一塊（不需要選中 clip_id）。
    """

    @ui.refreshable
    def area() -> None:
        current = state.get("insert_kind") or "b30_song"
        with ui.row().classes("gap-1 flex-wrap items-center"):
            ui.label(i18n.t("edit.insert.kind_label", session.language)).classes(
                "text-xs wb-muted")
            for kind, label_key in INSERT_MODES:
                widgets.chip(i18n.t(label_key, session.language), current == kind,
                             _pick_insert_kind(state, kind, area))
        edit_insert_panel.insert_form(current, session, state, refresh)

    area()


def _pick_insert_kind(state: dict, kind: str, area):
    def on_pick() -> None:
        state["insert_kind"] = kind
        area.refresh()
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
                i18n.t("edit.overlay.save", session.language),
                on_click=_save_overlay(session, state, clip_id, overlay, fields, cache, lists),
            ).props("dense no-caps")
            ui.button(
                i18n.t("edit.overlay.delete", session.language),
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


def _add_overlay(session, state: dict, clip_id: str, holder: dict, picked_label,
                 fields: dict, cache: dict, lists):
    async def on_add() -> None:
        overlay = _overlay_payload({}, fields)
        overlay["path"] = str(holder.get("path") or "").strip()
        if not overlay["path"]:
            widgets.notify_safe(i18n.t("edit.overlay.path_required", session.language),
                                type="warning")
            return
        await _apply_overlay(session, state, clip_id, overlay, cache, lists,
                             i18n.t("edit.overlay.added", session.language))
        holder["path"] = ""
        holder["name"] = ""
        picked_label.text = ""
        picked_label.visible = False
    return on_add


def _save_overlay(session, state: dict, clip_id: str, overlay: dict, fields: dict,
                  cache: dict, lists):
    async def on_save() -> None:
        await _apply_overlay(session, state, clip_id, _overlay_payload(overlay, fields),
                             cache, lists, i18n.t("edit.overlay.saved", session.language))
    return on_save


async def _apply_overlay(session, state: dict, clip_id: str, overlay: dict,
                         cache: dict, lists, done: str) -> None:
    """新增／覆蓋一張貼圖；成功後用回傳的 `overlay_images` 就地重繪清單（不整頁重來）。"""
    result = await widgets.run_task(
        session, i18n.t("edit.task.save_overlay", session.language),
        clip_edit_ops.upsert_overlay_image,
        dict(session.paths() or {}), state["section"], clip_id, overlay)
    if not result["ok"] or not widgets.notify_safe(done, type="positive"):
        return
    cache["items"] = list((result["result"] or {}).get("overlay_images") or [])
    lists.refresh()
    _refresh_preview()


def _delete_overlay(session, state: dict, clip_id: str, overlay: dict, cache: dict, lists):
    async def on_delete() -> None:
        result = await widgets.run_task(
            session, i18n.t("edit.task.delete_overlay", session.language),
            clip_edit_ops.delete_overlay_image,
            dict(session.paths() or {}), state["section"], clip_id,
            str(overlay.get("id") or ""))
        if not result["ok"] or not widgets.notify_safe(
                i18n.t("edit.overlay.deleted", session.language), type="positive"):
            return
        cache["items"] = list((result["result"] or {}).get("overlay_images") or [])
        lists.refresh()
        _refresh_preview()
    return on_delete


__all__ = ["insert_area", "media_tab", "overlay_section"]
