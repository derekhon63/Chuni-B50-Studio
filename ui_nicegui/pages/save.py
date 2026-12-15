"""① 存檔：左邊讀檔管理（加載／資料夾／刪除），右邊按區服分流的新建入口。

流程照舊版（`st_pages/1_Setup_Achivments.py`）而交互照 NiceGUI 重做：
- 左：存檔清單（玩家／存檔號／區服／查分器／建立時間），點一下就切換，不必再按「加載」；
      另有「打開資料夾」與「刪除」（危險色，二次確認後走 `core.danger_ops.delete_save`）。
- 右：先選區服（國服 CN／國際服 INT／日服 JP／其他），選了才出現對應的取得方式，
      互斥參數不再平鋪成一排下拉框：
        CN    → 面板在 `save_cn_panel`（水魚／落雪 OAuth ＋ 抓取條件 ＋ 建檔）
        INT/JP→ 上傳 CHUNITHM-NET 匯出的 JSON
        其他  → 上傳 CSV 或直接貼成績（rating 按日服定數算）
- 建檔成功後自動切到新存檔並重畫清單（不必再「單擊其他存檔刷新」）。

國服那一支（授權列、取池 chip、用候選池建檔）整支放在 `save_cn_panel.py`：本檔已貼著
400 行的頁面守門線，再塞就是為了行數把線撐破。本檔只負責委託與建檔後的切換。

紅線：這裡不讀寫檔案、不算 rating、不呼叫下載器；上傳內容只做 `core.data_utils.safe_decode`
解碼後交給 `core.save_ops`。
"""
from __future__ import annotations

from nicegui import ui

from core import danger_ops, data_utils, page_utils, save_index, save_ops
from core.contracts import CoreError, NotReady
from core.paths import get_user_version_dir, is_artifact_valid, open_file_explorer
from ui_nicegui import confirm_dialog, i18n, shell, status, widgets
from ui_nicegui.pages import save_cn_panel, save_library
from ui_nicegui.pages.save_cn_panel import DATA_TYPES, SERVERS

REGIONS = {
    "CN": ("save.region.cn", "save.region.cn_hint"),
    "INT": ("save.region.int", "save.region.upload_hint"),
    "JP": ("save.region.jp", "save.region.upload_hint"),
    "OTHER": ("save.region.other", "save.region.other_hint"),
}
PREVIEW_COLUMNS = (("song", "save.col.song"), ("difficulty", "save.col.difficulty"),
                   ("score", "save.col.score"))


def register(session) -> None:
    @ui.page("/save")
    async def save_page():
        lang = session.language
        with shell.frame(i18n.t("save.title", lang), session=session, active="/save"):
            ui.label(i18n.t("save.intro", lang)).classes("text-xs wb-muted")
            view = {"region": "", "server": "fish", "data_type": "全都要",
                    "pool": data_utils.POOL_BRIEF, "grouped": True, "text": "",
                    "records": [], "filename": "", "note": ""}

            with ui.element("div").classes("wb-save-grid"):
                left = ui.column().classes("gap-2")
                right = ui.column().classes("gap-2")

            # 確認彈窗在頁面級建一次：清單重建時只 `.open()`，不重複建 DOM。
            delete_dialog = confirm_dialog.create()

            @ui.refreshable
            async def save_list() -> None:
                rows = status.save_rows(session)
                with widgets.card():
                    with ui.row().classes("w-full items-center gap-2"):
                        ui.label(i18n.t("save.my_saves", lang, count=len(rows))).classes(
                            "text-sm font-bold")
                        ui.button(i18n.t("common.refresh", lang), on_click=save_list.refresh,
                                  color=None).props("dense flat no-caps")
                    if not rows:
                        who = session.username or i18n.t("save.this_player", lang)
                        widgets.empty(i18n.t("save.empty_title", lang, username=who),
                                      i18n.t("save.empty_hint", lang))
                        return
                    metas = await widgets.run_task(
                        session, i18n.t("save.read_meta_task", lang), _metas_of, rows,
                        session.root)
                    if not widgets.ui_alive():
                        return
                    infos = metas["result"] if metas["ok"] else {}
                    for row in rows:
                        await _save_row(session, row, infos.get(row["text"], {}),
                                        save_list, delete_dialog)

            async def _save_row(sess, row: dict, info: dict, refresher, dialog) -> None:
                row_lang = sess.language
                server_key = str(info.get("server") or "")
                server = (i18n.t(SERVERS[server_key], row_lang) if server_key in SERVERS
                          else (server_key or "—"))
                created = str(info.get("created") or "").replace("T", " ")[:16] or row["save_id"]
                with ui.row().classes("w-full items-center gap-2 py-1" +
                                     (" wb-row-on" if row["active"] else "")):
                    with ui.column().classes("gap-0 flex-1"):
                        ui.label(f"{row['username']}／{row['save_id']}").classes("text-sm")
                        suffix = "" if row["has_config"] else "·" + i18n.t(
                            "save.no_clip_config", row_lang)
                        ui.label(f"{info.get('region') or '—'}·{server}·{created}" + suffix
                                 ).classes("text-[11px] wb-muted")

                    async def on_load() -> None:
                        _select(sess, row["username"], row["save_id"])
                        await refresher.refresh()

                    def on_open() -> None:
                        open_file_explorer(
                            get_user_version_dir(row["username"], row["save_id"], sess.root))

                    if row["active"]:
                        ui.label(i18n.t("save.active_pill", row_lang)).classes(
                            "wb-save-auth-pill wb-muted")
                    else:
                        ui.button(i18n.t("save.switch", row_lang), on_click=on_load,
                                  color=None).props("dense outline no-caps")
                    ui.button(i18n.t("common.folder", row_lang), on_click=on_open,
                              color=None).props("dense flat no-caps")
                    ui.button(i18n.t("common.delete", row_lang), on_click=_delete_picker(
                        sess, row, dialog, refresher)).props(
                        "dense flat no-caps color=negative")

            with left:
                await save_list()
                save_library.library_card(session)

            with right:
                with widgets.card():
                    with ui.row().classes("w-full items-baseline gap-3 flex-wrap"):
                        ui.label(i18n.t("save.new_or_fetch", lang)).classes("text-sm font-bold")
                        ui.label(i18n.t("save.pick_region_hint", lang)).classes("text-xs wb-muted")
                    ready = data_utils.music_data_state().get("core_ready")
                    if not ready:
                        ui.label(i18n.t("save.data_not_ready", lang)).classes(
                            "text-xs wb-warn")

                    async def on_created(created: dict) -> None:
                        """國服面板建檔成功後接手：切到新存檔並重畫左邊清單。"""
                        _select(session, created["username"], created["save_id"])
                        if widgets.ui_alive():
                            await save_list.refresh()

                    def refresh_all() -> None:
                        step1_panel.refresh()
                        footer_bar.refresh()

                    with ui.element("div").classes("wb-save-step-head"):
                        ui.label("1").classes("wb-save-step-num")
                        ui.label(i18n.t("save.step1_title", lang)).classes("text-xs font-medium")

                    @ui.refreshable
                    def step1_panel() -> None:
                        with ui.element("div").classes("wb-save-seg"):
                            for key, (label_key, _hint) in REGIONS.items():
                                widgets.chip(i18n.t(label_key, lang), view["region"] == key,
                                             _region_picker(view, key, refresh_all))
                        if not view["region"]:
                            ui.label(i18n.t("save.pick_region", lang)).classes("text-xs wb-muted")
                            return
                        if view["region"] == "CN":
                            save_cn_panel.cn_source_panel(session, view, refresh_all)
                            return
                        with ui.element("div").classes("wb-save-subpanel"):
                            _upload_form(session, view, step1_panel)

                    step1_panel()

                    with ui.element("div").classes("wb-save-step-head"):
                        ui.label("2").classes("wb-save-step-num")
                        ui.label(i18n.t("save.step2_title", lang)).classes("text-xs font-medium")
                    with ui.element("div").classes("wb-save-inputs-grid"):
                        username_input = ui.input(i18n.t("save.username_label", lang)).props(
                            "outlined dense").classes("w-full")
                        save_id_input = ui.input(i18n.t("save.save_id_label", lang)).props(
                            "outlined dense").classes("w-full")

                    @ui.refreshable
                    def footer_bar() -> None:
                        if not view["region"]:
                            return
                        if view["region"] == "CN":
                            save_cn_panel.cn_actions(
                                session, view, refresh_all, username_input, save_id_input,
                                on_created)
                            return
                        with ui.row().classes("w-full items-center gap-3 flex-wrap pt-1"):
                            ui.button(i18n.t("save.create", lang), on_click=_build_picker(
                                session, view, username_input, save_id_input, save_list,
                                refresh_all)).props(
                                "unelevated color=primary no-caps")
                            ui.label(i18n.t("save.auto_switch_hint", lang)).classes(
                                "text-xs wb-muted")

                    footer_bar()


def _metas_of(rows: list, root: str) -> dict:
    """一次讀完所有存檔的 save_meta（IO 走執行緒池，不逐列打一次 log）。"""
    out = {}
    for row in rows:
        entry = save_index.entry_for(row["username"], row["save_id"], root=root) or {}
        meta_file = str((entry.get("paths") or {}).get("meta_file") or "")
        info = {}
        if meta_file and is_artifact_valid(meta_file):
            try:
                info = page_utils.read_save_meta(meta_file)
            except Exception:  # noqa: BLE001 - 壞掉的 meta 不該擋清單
                info = {}
        out[f"{row['username']}/{row['save_id']}"] = info or {}
    return out


def _select(session, username: str, save_id: str) -> None:
    session.select_save(username, save_id)
    save_index.remember_last_save(username, save_id, root=session.root)
    status.forget(session)
    session.log(i18n.t("save.log_switch", session.language,
                       username=username, save_id=save_id))


def _delete_picker(session, row: dict, dialog, refresher):
    """回一個具名點擊回呼：開確認彈窗，確認後才真的刪（IO 全走 core）。"""
    username, save_id = row["username"], row["save_id"]
    lang = session.language

    async def on_confirm():
        result = await widgets.run_task(
            session, i18n.t("save.delete_task", lang, username=username, save_id=save_id),
            danger_ops.delete_save, username, save_id, root=session.root)
        if not result["ok"]:
            return result["error"] or False
        await _after_delete(session, row, refresher)
        return True

    def on_delete() -> None:
        dialog.open(
            title=i18n.t("save.delete_title", lang, username=username, save_id=save_id),
            body=i18n.t("save.delete_body", lang),
            confirm_text=i18n.t("save.delete_confirm", lang),
            on_confirm=on_confirm)

    return on_delete


async def _after_delete(session, row: dict, refresher) -> None:
    """刪檔成功後收尾：刪的是目前存檔才改錨點（最新一份），再重畫清單。"""
    lang = session.language
    label = f"{row['username']}／{row['save_id']}"
    if row["active"]:
        latest = save_index.latest_entry(root=session.root)
        if latest:
            _select(session, latest["username"], latest["save_id"])
        else:
            session.select_save("", "")
            save_index.clear_last_save(root=session.root)
        status.forget(session)
    session.log(i18n.t("save.log_deleted", lang, label=label), "ok")
    if widgets.ui_alive():
        await refresher.refresh()
    widgets.notify_safe(i18n.t("save.deleted_notify", lang, label=label), type="positive")


def _region_picker(view: dict, key: str, refresh) -> None:
    def on_pick() -> None:
        view["region"] = key
        view["records"] = []
        view["text"] = ""
        refresh()
    return on_pick


def _build_picker(session, view: dict, name_input, id_input, list_refresher, form_refresher):
    async def on_build() -> None:
        lang = session.language
        username = (name_input.value or "").strip()
        if not username:
            ui.notify(i18n.t("save.need_username", lang), type="warning")
            return
        region = "JP" if view["region"] == "OTHER" else view["region"]
        if not (view["text"] or "").strip():
            ui.notify(i18n.t("save.need_records", lang), type="warning")
            return
        source = "csv" if view["region"] == "OTHER" else "monkey"
        result = await widgets.run_task(
            session, i18n.t("save.create_task", lang), _create, username, source,
            view["text"], region, view["server"],
            (id_input.value or "").strip() or None, session.root)
        alive = widgets.ui_alive()
        if not result["ok"]:
            view["note"] = i18n.t("save.create_failed", lang, error=result["error"])
            if alive:
                form_refresher.refresh()
            return
        created = result["result"]
        _select(session, created["username"], created["save_id"])
        view["note"] = i18n.t("save.created_note", lang, save_id=created["save_id"],
                              count=created["count"], region=created["region"])
        session.log(view["note"], "ok")
        if alive:
            await list_refresher.refresh()
            form_refresher.refresh()
    return on_build


def _create(username, source, text, region, server, save_id, root) -> dict:
    created = save_ops.save_from_text(
        username, source, text, save_id=save_id, region=region, server=server,
        make_config=True, root=root)
    return {"username": created["username"], "save_id": created["save_id"],
            "count": created.get("record_count", 0), "region": region}


# ---------------------------------------------------------------- 其他區服（上傳）
def _upload_form(session, view: dict, form) -> None:
    lang = session.language
    is_json = view["region"] in ("INT", "JP")
    label = (i18n.t("save.upload_json", lang) if is_json
             else i18n.t("save.upload_csv", lang))

    async def on_upload(event) -> None:
        raw = event.content.read()
        view["filename"] = getattr(event, "name", "") or ""
        decoded = await widgets.run_task(
            session, i18n.t("save.decode_task", lang), data_utils.safe_decode, raw)
        view["text"] = (decoded["result"] if decoded["ok"] else "") or ""
        if not widgets.ui_alive():
            return
        await _parse(session, view, form)

    async def on_parse() -> None:
        await _parse(session, view, form)

    ui.upload(on_upload=on_upload, auto_upload=True, max_file_size=4 * 1024 * 1024,
              label=label).props("flat dense").classes("w-full")
    if view["region"] == "OTHER":
        area = ui.textarea(i18n.t("save.paste_label", lang), value=view["text"]
                           ).classes("w-full")

        async def on_paste() -> None:
            view["text"] = area.value or ""
            await _parse(session, view, form)

        ui.button(i18n.t("save.parse_paste", lang), on_click=on_paste).props("dense")
    else:
        area = None
    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.label(i18n.t("save.data_type_label", lang)).classes("text-xs wb-muted")
        for key in DATA_TYPES:
            widgets.chip(i18n.t(DATA_TYPES[key], lang), view["data_type"] == key,
                         _type_picker(view, key, form))
    if view["filename"]:
        ui.label(i18n.t("save.loaded_file", lang, filename=view["filename"])).classes(
            "text-[11px] wb-muted")
    if view["records"]:
        ui.label(i18n.t("save.preview_count", lang, count=len(view["records"]))).classes(
            "text-xs")
        rows = [{"song": r.get("song_name") or r.get("title") or "",
                 "difficulty": r.get("level_index") or r.get("difficulty") or "",
                 "score": r.get("score")} for r in view["records"][:8]]
        columns = [{"name": name, "label": i18n.t(label_key, lang), "field": name}
                   for name, label_key in PREVIEW_COLUMNS]
        ui.table(columns=columns, rows=rows, row_key="song").props(
            "dense flat").classes("w-full")
    if view.get("note"):
        ui.label(view["note"]).classes("text-[11px] wb-muted")


async def _parse(session, view: dict, form) -> None:
    lang = session.language
    source = "csv" if view["region"] == "OTHER" else "monkey"
    result = await widgets.run_task(session, i18n.t("save.parse_task", lang),
                                    save_ops.parse_records, source, view["text"])
    if not result["ok"]:
        view["records"] = []
        view["note"] = i18n.t("save.parse_failed", lang, error=result["error"])
    else:
        records = list(result["result"] or [])
        view["records"] = records
        view["note"] = (i18n.t("save.parsed_count", lang, count=len(records))
                        if records else i18n.t("save.parsed_none", lang))
    if widgets.ui_alive():
        form.refresh()


def _type_picker(view: dict, key: str, form):
    def on_pick() -> None:
        view["data_type"] = key
        form.refresh()
    return on_pick
