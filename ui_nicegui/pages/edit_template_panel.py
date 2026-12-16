"""③ 剪輯右側檢查器：片頭／片尾版型模板面板。

只在 `state['section'] in ('intro', 'ending')` 時顯示，掛於「文案／分段」tab 頂部。
套用後呼叫 `core.clip_edit_ops.set_oped_template` 寫回 `video_configs.json`，
並用 `_refresh_preview()` 就地重繪左側監視器畫面（不重載時間軸 DOM）。
"""
from __future__ import annotations

import copy

from nicegui import ui

from core import clip_edit_ops, oped_templates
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


def template_section(session, state: dict, clip_id: str) -> None:
    """片頭／片尾模板設定區塊；主軌（main）直接跳過。"""
    if state.get("section") not in ("intro", "ending"):
        return

    lang = session.language
    detail = _load_detail(session, state, clip_id) or {}
    saved_tpl = detail.get("oped_template")
    holder = {
        "kind": str((saved_tpl or {}).get("kind") or "none"),
        "draft": copy.deepcopy(saved_tpl) if isinstance(saved_tpl, dict) else {},
    }

    @ui.refreshable
    def body() -> None:
        opts = {k: i18n.t(lbl, lang) for k, lbl in TEMPLATE_OPTIONS}

        def on_kind_change(event) -> None:
            new_kind = str(event.value or "none")
            holder["kind"] = new_kind
            if new_kind == "none":
                holder["draft"] = {}
            elif holder["draft"].get("kind") != new_kind:
                holder["draft"] = oped_templates.default_template_data(
                    new_kind, dict(session.paths() or {}),
                )
            body.refresh()

        async def on_apply() -> None:
            payload = None if holder["kind"] == "none" else holder["draft"]
            res = await widgets.run_task(
                session, i18n.t("edit.tpl.task_save", lang),
                clip_edit_ops.set_oped_template,
                dict(session.paths() or {}), state["section"], clip_id, payload,
            )
            if not res["ok"]:
                return
            widgets.notify_success(i18n.t("edit.tpl.saved", lang))
            _refresh_preview()

        def on_reset_preset() -> None:
            if holder["kind"] != "none":
                holder["draft"] = oped_templates.default_template_data(
                    holder["kind"], dict(session.paths() or {}),
                )
                body.refresh()

        ui.select(
            opts, value=holder["kind"],
            label=i18n.t("edit.tpl.select_label", lang),
            on_change=on_kind_change,
        ).props("dense options-dense outlined").classes("w-full")

        if holder["kind"] != "none":
            ui.label(i18n.t("edit.tpl.active_hint", lang)).classes("text-[11px] wb-muted")
            edit_template_forms.render_kind_form(session, holder["draft"], body.refresh, lang)

        with ui.row().classes("w-full items-center gap-2 pt-1"):
            ui.button(
                i18n.t("edit.tpl.apply", lang), icon="check", on_click=on_apply,
            ).props("dense size=sm color=primary")
            if holder["kind"] != "none":
                ui.button(
                    i18n.t("edit.tpl.load_preset", lang), on_click=on_reset_preset,
                ).props("flat dense size=sm")

    with ui.expansion(
        i18n.t("edit.tpl.section_title", lang),
        value=(holder["kind"] != "none"),
    ).classes("w-full mb-2 rounded border border-gray-500/25"):
        body()
