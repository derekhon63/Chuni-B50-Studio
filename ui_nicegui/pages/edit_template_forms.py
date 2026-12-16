"""片頭／片尾模板表單子元件（供 `edit_template_panel.py` 呼叫）。

按 5 套模板各自渲染簡潔表單；所有資料寫回由呼叫端「套用模板」觸發，
本檔只操作記憶體中的 draft dict 與呼叫 `core.oped_templates`／`core.clip_edit_ops`。
嚴守 UI 結構守門規範：無直接檔案 I/O、回呼 ≤30 行、無內聯 lambda。
"""
from __future__ import annotations

from nicegui import ui

from core import clip_edit_ops, oped_templates
from ui_nicegui import i18n, widgets


def _bind_str(target: dict, key: str):
    def on_change(event) -> None:
        target[key] = str(event.value or "")
    return on_change


def _bind_int(target: dict, key: str, default: int):
    def on_change(event) -> None:
        try:
            target[key] = int(event.value)
        except (TypeError, ValueError):
            target[key] = default
    return on_change


def _bind_badges(target: dict):
    def on_change(event) -> None:
        raw = str(event.value or "")
        target["badges"] = [p.strip() for p in raw.replace("，", ",").split(",") if p.strip()]
    return on_change


def _song_options(query: str) -> dict[str, str]:
    hits = oped_templates.search_songs_for_template(query, limit=25)
    return {f"{h['id']}|{h['title']}": f"{h['title']} ({h['artist']})" if h["artist"] else h["title"]
            for h in hits}


def _render_song_or_file_picker(session, item: dict, rerender, lang: str) -> None:
    """單個項目的圖片來源切換（曲庫曲繪／本機上傳圖片）。"""
    kind_opts = {
        "song": i18n.t("edit.tpl.src_song", lang),
        "file": i18n.t("edit.tpl.src_file", lang),
    }
    cur_kind = item.get("image_kind") if item.get("image_kind") in ("song", "file") else "song"

    def on_kind_change(event) -> None:
        item["image_kind"] = str(event.value or "song")
        rerender()

    ui.select(kind_opts, value=cur_kind, on_change=on_kind_change).props(
        "dense options-dense outlined").classes("w-full")

    if cur_kind == "song":
        q_holder = {"q": item.get("song_name") or ""}
        sel_ref = {"el": None}

        def on_search(event) -> None:
            q_holder["q"] = str(event.value or "")
            if sel_ref["el"] is not None:
                sel_ref["el"].set_options(_song_options(q_holder["q"]))

        def on_pick_song(event) -> None:
            val = str(event.value or "")
            if "|" in val:
                sid, title = val.split("|", 1)
                item["song_id"] = sid
                item["song_name"] = title
                if not item.get("label"):
                    item["label"] = title

        ui.input(
            value=q_holder["q"],
            label=i18n.t("edit.tpl.song_search", lang),
            on_change=on_search,
        ).props("dense outlined").classes("w-full")
        opts = _song_options(q_holder["q"])
        cur_val = f"{item.get('song_id') or ''}|{item.get('song_name') or ''}"
        if cur_val not in opts:
            cur_val = None
        sel_ref["el"] = ui.select(
            opts, value=cur_val, label=i18n.t("edit.tpl.song_pick", lang),
            on_change=on_pick_song,
        ).props("dense options-dense outlined").classes("w-full")
    else:
        cur_path = item.get("image_path") or ""
        if cur_path:
            ui.label(cur_path).classes("text-[11px] wb-muted truncate w-full")

        async def on_upload(event) -> None:
            up = getattr(event, "file", None)
            raw = await up.read() if up is not None else event.content.read()
            name = str(getattr(up, "name", None) or getattr(event, "name", "") or "tpl.png")
            res = await widgets.run_task(
                session, i18n.t("edit.task.upload_overlay", lang),
                clip_edit_ops.save_overlay_upload, dict(session.paths() or {}), name, raw,
            )
            if res["ok"] and (res["result"] or {}).get("path"):
                item["image_path"] = str(res["result"]["path"])
                rerender()

        ui.upload(
            on_upload=on_upload, auto_upload=True, max_file_size=16 * 1024 * 1024,
            label=i18n.t("edit.tpl.upload_img", lang),
        ).props("flat dense accept=image/png,image/jpeg,image/webp,image/gif").classes("w-full")


def _render_item_list(
    session, items: list, rerender, lang: str, *, show_sublabel: bool = False
) -> None:
    for idx, item in enumerate(items):
        with ui.column().classes("w-full gap-1 p-2 rounded border border-gray-500/30"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(f"#{idx + 1}").classes("text-xs font-medium wb-muted")

                def make_del(i: int):
                    def on_del() -> None:
                        if 0 <= i < len(items):
                            items.pop(i)
                            rerender()
                    return on_del

                ui.button(
                    icon="delete", on_click=make_del(idx),
                ).props("flat dense size=xs color=negative")
            _render_song_or_file_picker(session, item, rerender, lang)
            ui.input(
                value=item.get("label") or "",
                label=i18n.t("edit.tpl.item_label", lang),
                on_change=_bind_str(item, "label"),
            ).props("dense outlined").classes("w-full")
            if show_sublabel:
                ui.input(
                    value=item.get("sublabel") or "",
                    label=i18n.t("edit.tpl.item_sublabel", lang),
                    on_change=_bind_str(item, "sublabel"),
                ).props("dense outlined").classes("w-full")

    def on_add() -> None:
        if len(items) < 12:
            items.append({
                "image_kind": "song", "song_id": "", "song_name": "",
                "image_path": "", "label": "", "sublabel": "",
            })
            rerender()

    ui.button(
        i18n.t("edit.tpl.add_item", lang), icon="add", on_click=on_add,
    ).props("flat dense size=sm color=primary")


def _form_two_col(session, draft: dict, rerender, lang: str) -> None:
    layout_opts = {
        "grid": i18n.t("edit.tpl.layout_grid", lang),
        "list": i18n.t("edit.tpl.layout_list", lang),
    }
    cols = (
        ("left_title", "left_layout", "left_items", "edit.tpl.left_col"),
        ("right_title", "right_layout", "right_items", "edit.tpl.right_col"),
    )
    for t_key, l_key, i_key, header_key in cols:
        with ui.expansion(i18n.t(header_key, lang), value=(t_key == "left_title")).classes("w-full"):
            ui.input(
                value=draft.get(t_key) or "",
                label=i18n.t("edit.tpl.col_title", lang),
                on_change=_bind_str(draft, t_key),
            ).props("dense outlined").classes("w-full")
            ui.select(
                layout_opts,
                value=draft.get(l_key) or "grid",
                label=i18n.t("edit.tpl.col_layout", lang),
                on_change=_bind_str(draft, l_key),
            ).props("dense options-dense outlined").classes("w-full")
            items = draft.setdefault(i_key, [])
            _render_item_list(session, items, rerender, lang)


def _form_jacket_grid(session, draft: dict, rerender, lang: str) -> None:
    ui.input(
        value=draft.get("title") or "", label=i18n.t("edit.tpl.title", lang),
        on_change=_bind_str(draft, "title"),
    ).props("dense outlined").classes("w-full")
    ui.input(
        value=draft.get("subtitle") or "", label=i18n.t("edit.tpl.subtitle", lang),
        on_change=_bind_str(draft, "subtitle"),
    ).props("dense outlined").classes("w-full")
    col_opts = {0: i18n.t("edit.tpl.cols_auto", lang), 2: "2", 3: "3", 4: "4"}
    ui.select(
        col_opts, value=int(draft.get("columns") or 0),
        label=i18n.t("edit.tpl.columns", lang),
        on_change=_bind_int(draft, "columns", 0),
    ).props("dense options-dense outlined").classes("w-full")
    items = draft.setdefault("items", [])
    _render_item_list(session, items, rerender, lang, show_sublabel=True)


def _form_player_overview(session, draft: dict, rerender, lang: str) -> None:
    def on_prefill() -> None:
        fresh = oped_templates.prefill_player_overview(dict(session.paths() or {}))
        draft.update(fresh)
        rerender()

    ui.button(
        i18n.t("edit.tpl.prefill_save", lang), icon="sync", on_click=on_prefill,
    ).props("flat dense size=sm color=primary")
    fields = (
        ("title", "edit.tpl.title"),
        ("player_name", "edit.tpl.player_name"),
        ("rating", "edit.tpl.rating"),
        ("b30_avg", "edit.tpl.b30_avg"),
        ("n20_avg", "edit.tpl.n20_avg"),
        ("region", "edit.tpl.region"),
        ("subtitle", "edit.tpl.subtitle"),
    )
    for k, label_key in fields:
        ui.input(
            value=draft.get(k) or "", label=i18n.t(label_key, lang),
            on_change=_bind_str(draft, k),
        ).props("dense outlined").classes("w-full")
    ui.input(
        value=", ".join(draft.get("badges") or []),
        label=i18n.t("edit.tpl.badges", lang),
        on_change=_bind_badges(draft),
    ).props("dense outlined").classes("w-full")


def _form_credits_list(session, draft: dict, rerender, lang: str) -> None:
    del session
    ui.input(
        value=draft.get("title") or "", label=i18n.t("edit.tpl.title", lang),
        on_change=_bind_str(draft, "title"),
    ).props("dense outlined").classes("w-full")
    ui.input(
        value=draft.get("subtitle") or "", label=i18n.t("edit.tpl.subtitle", lang),
        on_change=_bind_str(draft, "subtitle"),
    ).props("dense outlined").classes("w-full")
    ui.select(
        {1: "1", 2: "2"}, value=int(draft.get("columns") or 1),
        label=i18n.t("edit.tpl.columns", lang),
        on_change=_bind_int(draft, "columns", 1),
    ).props("dense options-dense outlined").classes("w-full")

    entries = draft.setdefault("entries", [])
    for idx, entry in enumerate(entries):
        with ui.row().classes("w-full items-center gap-1"):
            ui.input(
                value=entry.get("role") or "", label=i18n.t("edit.tpl.credit_role", lang),
                on_change=_bind_str(entry, "role"),
            ).props("dense outlined").classes("w-1/3")
            ui.input(
                value=entry.get("value") or "", label=i18n.t("edit.tpl.credit_value", lang),
                on_change=_bind_str(entry, "value"),
            ).props("dense outlined").classes("flex-1")

            def make_del(i: int):
                def on_del() -> None:
                    if 0 <= i < len(entries):
                        entries.pop(i)
                        rerender()
                return on_del

            ui.button(icon="delete", on_click=make_del(idx)).props("flat dense size=xs color=negative")

    def on_add_entry() -> None:
        if len(entries) < 20:
            entries.append({"role": "", "value": ""})
            rerender()

    ui.button(
        i18n.t("edit.tpl.add_entry", lang), icon="add", on_click=on_add_entry,
    ).props("flat dense size=sm color=primary")


def _form_inline_richtext(session, draft: dict, rerender, lang: str) -> None:
    del session
    ui.input(
        value=draft.get("title") or "", label=i18n.t("edit.tpl.title", lang),
        on_change=_bind_str(draft, "title"),
    ).props("dense outlined").classes("w-full")
    ui.number(
        value=int(draft.get("font_size") or 40), min=24, max=64, step=2,
        label=i18n.t("edit.tpl.font_size", lang),
        on_change=_bind_int(draft, "font_size", 40),
    ).props("dense outlined").classes("w-full")
    ui.label(i18n.t("edit.tpl.inline_hint", lang)).classes("text-[11px] wb-muted")

    pick_state = {"val": ""}
    sel_ref = {"el": None}

    def on_search(event) -> None:
        if sel_ref["el"] is not None:
            sel_ref["el"].set_options(_song_options(str(event.value or "")))

    def on_pick(event) -> None:
        pick_state["val"] = str(event.value or "")

    def on_insert_song() -> None:
        raw = pick_state["val"]
        title = raw.split("|", 1)[1] if "|" in raw else raw
        if title:
            body = str(draft.get("body") or "")
            draft["body"] = f"{body}[song:{title}]"
            rerender()

    ui.input(
        label=i18n.t("edit.tpl.song_search", lang), on_change=on_search,
    ).props("dense outlined").classes("w-full")
    with ui.row().classes("w-full items-center gap-1"):
        sel_ref["el"] = ui.select(
            _song_options(""), label=i18n.t("edit.tpl.song_pick", lang), on_change=on_pick,
        ).props("dense options-dense outlined").classes("flex-1")
        ui.button(
            i18n.t("edit.tpl.insert_tag", lang), on_click=on_insert_song,
        ).props("flat dense size=sm color=primary")

    ui.textarea(
        value=draft.get("body") or "",
        label=i18n.t("edit.tpl.inline_body", lang),
        on_change=_bind_str(draft, "body"),
    ).props("dense outlined rows=5").classes("w-full")


def render_kind_form(session, draft: dict, rerender, lang: str) -> None:
    """依 `draft['kind']` 分派對應的模板表單。"""
    kind = str(draft.get("kind") or "")
    if kind == "two_col_showcase":
        _form_two_col(session, draft, rerender, lang)
    elif kind == "jacket_grid":
        _form_jacket_grid(session, draft, rerender, lang)
    elif kind == "player_overview":
        _form_player_overview(session, draft, rerender, lang)
    elif kind == "credits_list":
        _form_credits_list(session, draft, rerender, lang)
    elif kind == "inline_richtext":
        _form_inline_richtext(session, draft, rerender, lang)
