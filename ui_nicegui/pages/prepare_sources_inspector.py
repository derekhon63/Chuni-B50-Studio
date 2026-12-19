"""準備頁逐首來源的檢視器與換源動作：候選套用、貼連結、指定本機檔、重畫卡片。

換源一律經 `core.settings_ops` / `core.clip_edit_ops`（保持模組物件呼叫，測試可 patch）；
清單與篩選在 `prepare_sources_list` / `prepare_sources_data`。
"""
from __future__ import annotations

from nicegui import ui

from core import card_jobs, clip_edit_ops, prepare_ops, settings_ops
from ui_nicegui import i18n, status, widgets


async def _inspector(session, state: dict, refresher) -> None:
    lang = session.language
    row = next((r for r in state["rows"] if r["clip_id"] == state["clip_id"]), None)
    if row is None:
        ui.label(i18n.t("prepare.sources.pick_hint", lang)).classes("text-xs wb-muted")
        return
    with widgets.card(padding="px-3 py-2"):
        ui.label(f"{row.get('song_name') or ''}（{row.get('level_label') or ''}）").classes(
            "text-sm font-bold")
        image = session.media_url(row.get("card_path") or "")
        if image:
            ui.image(image).classes("w-full max-h-[180px] object-contain rounded")
        else:
            ui.label(i18n.t("prepare.sources.no_card_image", lang)).classes(
                "text-[11px] wb-warn")
        current = row.get("current_label") or i18n.t("prepare.sources.no_source", lang)
        ui.label(i18n.t("prepare.sources.current_source", lang, source=current)).classes(
            "text-[11px] wb-muted")
        if row.get("current_url"):
            ui.link(row["current_url"], row["current_url"]).classes("text-[11px]").props(
                "target=_blank")
        has_video = row.get("cache_status") in ("cached", "cached_other", "local_ok")
        if not has_video and row.get("video_reason"):
            ui.label(i18n.t("prepare.sources.video_failed", lang,
                            reason=row["video_reason"])).classes(
                "text-[11px] wb-err break-all")
        if not row.get("card_ok") and row.get("card_reason"):
            ui.label(i18n.t("prepare.sources.card_failed", lang,
                            reason=row["card_reason"])).classes(
                "text-[11px] wb-err break-all")

        candidates = list(row.get("candidates") or [])
        mode_state = {"mode": "candidates" if candidates else "url"}
        mode_labels = {
            "candidates": i18n.t("prepare.sources.mode_candidate", lang),
            "url": i18n.t("prepare.sources.mode_url", lang),
        }

        @ui.refreshable
        def replace_body() -> None:
            if mode_state["mode"] == "candidates":
                if not candidates:
                    ui.label(i18n.t("prepare.sources.no_candidates_hint", lang)).classes(
                        "text-xs wb-muted")
                    return
                options = {item["id"]: item["label"] for item in candidates}
                url_by_id = {item["id"]: item["url"] for item in candidates}
                pick = ui.select(options, value=candidates[0]["id"],
                                 label=i18n.t("prepare.sources.candidates", lang)
                                 ).classes("w-full").props("dense outlined")

                @ui.refreshable
                def preview_link() -> None:
                    href = url_by_id.get(str(pick.value or "")) or ""
                    if href:
                        ui.link(i18n.t("prepare.sources.preview_candidate", lang),
                                href).classes("text-xs").props("target=_blank")

                pick.on_value_change(lambda _e: preview_link.refresh())
                preview_link()

                async def on_candidate() -> None:
                    info = next((item for item in (row.get("video_info_list") or [])
                                 if str(item.get("id") or item.get("aid")) == str(pick.value)),
                                None)
                    if info is None:
                        ui.notify(i18n.t("prepare.sources.need_candidate", lang),
                                  type="warning")
                        return
                    await _apply_source(session, state, row,
                                        "prepare.sources.apply_candidate_task",
                                        _set_video_source, info, refresher)

                ui.button(i18n.t("prepare.sources.apply_candidate", lang),
                          on_click=on_candidate).props(
                    "dense unelevated color=primary no-caps").classes("w-full")
                return

            url_input = ui.input(i18n.t("prepare.sources.url_label", lang)
                                 ).props("dense outlined").classes("w-full")

            async def on_url() -> None:
                link = (url_input.value or "").strip()
                if not link:
                    ui.notify(i18n.t("prepare.sources.need_url", lang), type="warning")
                    return
                await _apply_source(session, state, row, "prepare.sources.download_task",
                                    _set_video_url, link, refresher)

            ui.button(i18n.t("prepare.sources.download", lang), on_click=on_url).props(
                "dense unelevated color=primary no-caps").classes("w-full")

        def on_mode_change(event) -> None:
            mode_state["mode"] = str(event.value or "candidates")
            replace_body.refresh()

        ui.toggle(mode_labels, value=mode_state["mode"],
                  on_change=on_mode_change).props("dense unelevated no-caps").classes(
            "wb-toggle")
        replace_body()

        with ui.expansion(i18n.t("prepare.sources.more_actions", lang)
                          ).props("dense").classes("w-full text-xs"):
            path_input = ui.input(i18n.t("prepare.sources.path_label", lang)
                                  ).props("dense outlined").classes("w-full")

            async def on_path() -> None:
                value = (path_input.value or "").strip()
                if not value:
                    ui.notify(i18n.t("prepare.sources.need_path", lang), type="warning")
                    return
                await _apply_source(session, state, row, "prepare.sources.local_task",
                                    _set_video_file, value, refresher)

            async def on_regen() -> None:
                song = state["songs"].get(row["clip_id"])
                if song is None:
                    ui.notify(i18n.t("prepare.sources.no_song", lang), type="warning")
                    return
                paths = session.paths()
                versions = prepare_ops.resolve_versions(dict(paths))
                result = await widgets.run_task(
                    session,
                    i18n.t("prepare.sources.regen_task", lang),
                    card_jobs.generate_one, dict(paths), song,
                    version_columns=versions, force=True,
                )
                if result["ok"]:
                    state["rows_loaded"] = False
                    state["rows"] = []
                    if widgets.notify_safe(i18n.t("prepare.sources.card_regenerated", lang),
                                           type="positive"):
                        await refresher.refresh()

            with ui.row().classes("gap-2 mt-1"):
                ui.button(i18n.t("prepare.sources.local", lang), on_click=on_path).props(
                    "dense flat no-caps")
                ui.button(i18n.t("prepare.sources.regen", lang), on_click=on_regen).props(
                    "dense flat no-caps")


def _set_video_source(paths, clip_id, value):
    return settings_ops.set_video_source(paths, clip_id, value)


def _set_video_url(paths, clip_id, value):
    return clip_edit_ops.set_video_url(paths, "main", clip_id, value)


def _set_video_file(paths, clip_id, value):
    return clip_edit_ops.set_video_file(paths, "main", clip_id, value)


async def _apply_source(session, state: dict, row: dict, label_key: str, fn, value,
                        refresher) -> None:
    lang = session.language
    paths = session.paths()
    if not paths:
        ui.notify(i18n.t("common.no_save", lang), type="warning")
        return
    label = i18n.t(label_key, lang)
    result = await widgets.run_task(session, label, fn, dict(paths), row["clip_id"], value)
    if not result["ok"]:
        return
    alive = widgets.notify_safe(i18n.t("prepare.sources.done", lang, label=label),
                                type="positive")
    state["rows_loaded"] = False
    state["rows"] = []
    status.forget(session)
    if not alive:
        return
    await refresher.refresh()
