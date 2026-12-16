"""③ 剪輯右側檢查器：「模板」獨立頁籤（PR 風格視覺預覽縮圖卡片＋表單）。

點擊任一張模板縮圖卡片即可切換並立即寫入 `video_configs.json`、同步刷新左側監視器；
下方展開該模板的細部欄位表單，修改後點「套用模板並預覽」即時更新畫面。
嚴守 UI 結構守門規範：無直接檔案 I/O、回呼 ≤30 行、無內聯 lambda。
"""
from __future__ import annotations

import copy

from nicegui import ui

from core import clip_edit_ops, oped_templates, preview
from ui_nicegui import i18n, widgets
from ui_nicegui.pages import edit_template_forms
from ui_nicegui.pages.edit_inspector import _load_detail, _refresh_preview

TEMPLATE_OPTIONS = (
    ("none", "edit.tpl.kind_none"),
    ("two_col_showcase", "edit.tpl.kind_two_col"),
    ("jacket_grid", "edit.tpl.kind_jacket_grid"),
    ("player_overview", "edit.tpl.kind_player_overview"),
    ("credits_list", "edit.tpl.kind_credits_list"),
    ("inline_richtext", "edit.tpl.kind_inline_richtext"),
)


async def _persist_template(session, state: dict, clip_id: str, holder: dict, lang: str) -> bool:
    payload = None if holder["kind"] == "none" else holder["draft"]
    res = await widgets.run_task(
        session, i18n.t("edit.tpl.task_save", lang),
        clip_edit_ops.set_oped_template,
        dict(session.paths() or {}), state["section"], clip_id, payload,
    )
    if not res["ok"]:
        return False
    if not widgets.notify_safe(i18n.t("edit.tpl.saved", lang), type="positive"):
        return False
    _refresh_preview()
    return True


def _render_gallery(session, state: dict, clip_id: str, holder: dict, style_cfg: dict, rerender, lang: str) -> None:
    """PR 風格 2 欄視覺預覽縮圖網格，點卡片即時切換並套用。"""
    with ui.element("div").classes("grid grid-cols-2 gap-2 w-full"):
        for kind, label_key in TEMPLATE_OPTIONS:
            selected = holder["kind"] == kind
            border = (
                "border-2 border-blue-500 bg-blue-500/10"
                if selected
                else "border border-gray-500/30 hover:border-blue-400/70"
            )
            thumb_url = oped_templates.get_template_preview_data_url(kind, style_cfg, width=320)

            def make_pick(target_kind: str):
                async def on_pick_card() -> None:
                    holder["kind"] = target_kind
                    if target_kind == "none":
                        holder["draft"] = {}
                    elif holder["draft"].get("kind") != target_kind:
                        holder["draft"] = oped_templates.default_template_data(
                            target_kind, dict(session.paths() or {}),
                        )
                    rerender()
                    await _persist_template(session, state, clip_id, holder, lang)
                return on_pick_card

            with ui.column().classes(
                f"w-full gap-1 p-1.5 rounded cursor-pointer transition {border}"
            ).on("click", make_pick(kind)):
                ui.image(thumb_url).classes("w-full aspect-video rounded object-cover")
                ui.label(i18n.t(label_key, lang)).classes(
                    "text-[11px] font-medium text-center w-full truncate"
                )


def template_tab(session, state: dict, item: dict | None, clip_id: str) -> None:
    """片頭／片尾模板獨立頁籤入口；未選中或主軌片段顯示提示。"""
    lang = session.language
    if item is None or not clip_id or state.get("section") not in ("intro", "ending"):
        ui.label(i18n.t("edit.tpl.only_oped_hint", lang)).classes("text-xs wb-muted")
        return

    detail = _load_detail(session, state, clip_id) or {}
    saved_tpl = detail.get("oped_template")
    holder = {
        "kind": str((saved_tpl or {}).get("kind") or "none"),
        "draft": copy.deepcopy(saved_tpl) if isinstance(saved_tpl, dict) else {},
    }
    style_cfg = preview.load_style_config((session.paths() or {}).get("custom_style"))

    @ui.refreshable
    def body() -> None:
        async def on_apply() -> None:
            await _persist_template(session, state, clip_id, holder, lang)

        async def on_reset_preset() -> None:
            if holder["kind"] != "none":
                holder["draft"] = oped_templates.default_template_data(
                    holder["kind"], dict(session.paths() or {}),
                )
                body.refresh()
                await _persist_template(session, state, clip_id, holder, lang)

        _render_gallery(session, state, clip_id, holder, style_cfg, body.refresh, lang)

        if holder["kind"] != "none":
            ui.separator().classes("my-2")
            ui.label(i18n.t("edit.tpl.active_hint", lang)).classes("text-[11px] wb-muted")
            edit_template_forms.render_kind_form(session, holder["draft"], body.refresh, lang)
            with ui.row().classes("w-full items-center gap-2 pt-2"):
                ui.button(
                    i18n.t("edit.tpl.apply", lang), icon="check", on_click=on_apply,
                ).props("dense size=sm color=primary")
                ui.button(
                    i18n.t("edit.tpl.load_preset", lang), on_click=on_reset_preset,
                ).props("flat dense size=sm")

    body()
