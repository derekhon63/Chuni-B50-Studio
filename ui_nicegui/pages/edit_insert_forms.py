"""③ 剪輯「素材庫」四套新增片段表單：存檔曲目／過渡影片／B30 模版卡／舊卡。

`edit_overlay_panel.media_tab` 的模式 chip 選中後，由 `edit_insert_panel.insert_form` 掛這
裡的表單；插入命令、插入位置、成功收口與通用成績下拉都在 `edit_insert_panel`，這裡只做
「控件 → payload」。

紅線：不碰檔案；上傳的 JSON 文字只在記憶體轉成物件（欄位正規化仍回 core）；慢操作
（讀成績池／小卡庫／解析 JSON／出圖／ffmpeg 轉碼）一律 `widgets.run_task`；事件回呼具名。
"""
from __future__ import annotations

import json

from nicegui import ui

from core import card_library, data_utils, music_meta, timeline_ops
from core.contracts import CoreError
from ui_nicegui import i18n, widgets
from ui_nicegui.pages import edit_insert_panel as panel

DIFFICULTIES = {0: "BASIC", 1: "ADVANCED", 2: "EXPERT", 3: "MASTER", 4: "ULTIMA"}
UPLOAD_MAX_MB = 1024  # 過場影片常見 100–500 MB，4 MB 不夠；1 GiB 是實用上限
UPLOAD_JSON_MAX_MB = 64
LOAD_DELAY = 0.1  # 進場自動讀清單的延遲：等客戶端連上再跑，不在建構期 await


def _t(session, key: str, **kwargs) -> str:
    """表單文案一律顯式帶頁面語言。"""
    return i18n.t(key, session.language, **kwargs)


# ---------------------------------------------------------------- T11 存檔曲目
def b30_song_form(session, state: dict, refresh) -> None:
    """T11 存檔曲目：未上軌曲目（或無圖自訂片段）→ 插入位置 → 插入。"""

    @ui.refreshable
    def songs_area() -> None:
        songs = state.get("insert_songs")
        if songs is None:
            ui.label(_t(session, "edit.form.loading_scores")).classes("text-[11px] wb-muted")
            return
        if state.get("insert_songs_error"):
            ui.label(_t(session, "edit.form.songs_failed", error=state["insert_songs_error"])).classes("text-xs wb-err")
            return
        if not songs:
            ui.label(_t(session, "edit.form.all_placed")).classes("text-xs wb-warn")
            return
        labels = {i: panel.song_label(rec) for i, rec in enumerate(songs)}
        pick = state.get("insert_song_pick")
        pick = pick if isinstance(pick, int) and 0 <= pick < len(songs) else 0
        select = ui.select(labels, value=pick, label=_t(session, "edit.form.pick_song")).props("dense options-dense").classes("w-full")
        select.on_value_change(panel.pick_changed(state, "insert_song_pick", select))
        mode = panel.insert_mode_select(session)
        button = ui.button(_t(session, "edit.form.insert_song")).props("dense no-caps")
        button.on_click(panel.insert_handler(
            session, state, refresh, _t(session, "edit.form.insert_song"), "b30_song",
            _song_payload(songs, select, mode), button, _song_finish(state, session)))

    ui.label(_t(session, "edit.form.section_songs")).classes("text-xs font-bold")
    songs_area()
    if state.get("insert_songs") is None:
        _load_songs_once(session, state, songs_area)
    ui.label(_t(session, "edit.form.section_custom")).classes("text-xs font-bold")
    _custom_clip_block(session, state, refresh)


def _song_payload(songs: list, select, mode):
    def build() -> dict:
        index = panel.selected_index(select, len(songs))
        return {"record": dict(songs[index]), "insert_mode": panel.insert_mode_of(mode)}
    return build


def _song_finish(state: dict, session):
    def on_finish(_data: dict) -> str:
        state["insert_songs"] = None  # 這條已上軌，下一輪重讀清單
        return i18n.t("edit.form.song_inserted", session.language)
    return on_finish


def _custom_clip_block(session, state: dict, refresh) -> None:
    name = ui.input(_t(session, "edit.form.song_name")).props("dense outlined").classes("w-full")
    diff = ui.select(DIFFICULTIES, value=3, label=_t(session, "edit.form.difficulty")).props("dense").classes("w-full")
    video = ui.input(_t(session, "edit.form.video_path_optional")).props("dense outlined").classes("w-full")
    mode = panel.insert_mode_select(session, "edit.insert.mode_custom")
    button = ui.button(_t(session, "edit.form.insert_custom")).props("dense outline no-caps")

    def build_payload():
        song_name = str(name.value or "").strip()
        if not song_name:
            widgets.notify_safe(_t(session, "edit.form.song_required"), type="warning")
            return None
        return {"song_name": song_name, "level_index": panel.int_or(diff.value, 3),
                "video_path": str(video.value or "").strip(),
                "insert_mode": panel.insert_mode_of(mode)}

    button.on_click(panel.insert_handler(session, state, refresh, _t(session, "edit.form.insert_custom"), "custom_clip", build_payload, button))


def _load_songs_once(session, state: dict, area) -> None:
    """進場自動讀一次「未上軌曲目」（run_task；讀完只刷新這一塊）。"""
    async def on_load() -> None:
        result = await widgets.run_task(session, _t(session, "edit.task.read_songs"), timeline_ops.list_unplaced_b30_songs, panel.save_paths(session))
        state["insert_songs"] = list(result["result"] or []) if result["ok"] else []
        state["insert_songs_error"] = "" if result["ok"] else str(result.get("error") or "")
        if widgets.ui_alive():
            area.refresh()
    ui.timer(LOAD_DELAY, on_load, once=True)


# ---------------------------------------------------------------- T12 過渡影片
def transition_form(session, state: dict, refresh) -> None:
    """T12 過渡影片：上傳（bytes 只留記憶體、一次交給 core）或本機路徑；轉碼走 run_task。"""
    holder = {"bytes": None, "name": ""}

    async def on_upload(event) -> None:
        raw = event.content.read()
        holder["bytes"] = raw
        holder["name"] = str(getattr(event, "name", "") or _t(session, "edit.form.upload_default"))
        widgets.notify_safe(_t(session, "edit.form.uploaded", name=holder['name'], size=f"{len(raw) / 1048576:.1f}"), type="positive")

    ui.label(_t(session, "edit.form.transition_hint")).classes("text-[11px] wb-muted")
    title = ui.input(_t(session, "edit.form.title_optional")).props("dense outlined").classes("w-full")
    src = ui.input(_t(session, "edit.form.video_path")).props("dense outlined").classes("w-full")
    ui.upload(on_upload=on_upload, auto_upload=True, max_file_size=UPLOAD_MAX_MB * 1024 * 1024,
              label=_t(session, "edit.form.upload_label", mb=UPLOAD_MAX_MB)).props("flat dense").classes("w-full")
    duration = ui.number(_t(session, "edit.form.duration"), value=0, min=0, step=1).props("dense").classes("w-full")
    mode = panel.insert_mode_select(session, "edit.insert.mode_transition")
    no_sound = ui.checkbox(_t(session, "edit.form.muted"), value=False)
    button = ui.button(_t(session, "edit.form.insert_transition")).props("dense no-caps")
    button.on_click(panel.insert_handler(
        session, state, refresh, _t(session, "edit.form.insert_transition"), "transition",
        _transition_payload(session, holder, title, src, duration, mode, no_sound), button, _transition_finish(holder, session)))


def _transition_payload(session, holder, title, src, duration, mode, no_sound):
    def build():
        src_path = str(src.value or "").strip()
        uploaded = holder.get("bytes")
        if not src_path and uploaded is None:
            widgets.notify_safe(_t(session, "edit.form.transition_required"), type="warning")
            return None
        payload = {"title": str(title.value or "").strip(),
                   "insert_mode": panel.insert_mode_of(mode),
                   "duration": panel.int_or(duration.value, 0),
                   "no_sound": bool(no_sound.value),
                   "original_name": str(holder.get("name") or "")}
        if src_path:
            payload["src_path"] = src_path
        if uploaded is not None:
            payload["uploaded_bytes"] = uploaded
        return payload
    return build


def _transition_finish(holder, session):
    def on_finish(_data: dict) -> str:
        holder["bytes"], holder["name"] = None, ""  # 大 bytes 交完 core 就放掉
        return i18n.t("edit.form.transition_inserted", session.language)
    return on_finish


# ---------------------------------------------------------------- T13 B30 模版卡
def b30_template_form(session, state: dict, refresh) -> None:
    """T13 B30 模版卡：三種分數來源（存檔成績／JSON／自己填）→ 選一筆 → 插入。"""

    @ui.refreshable
    def source_area() -> None:
        kind = str(state.get("insert_score_source") or "save")
        if kind == "json":
            _json_score_block(session, state, refresh, source_area)
        elif kind == "manual":
            _manual_score_block(session, state, refresh)
        else:
            _save_score_block(session, state, refresh, source_area)

    ui.label(_t(session, "edit.form.score_source")).classes("text-xs wb-muted")
    choices = {"save": _t(session, "edit.form.score_save"), "json": "JSON", "manual": _t(session, "edit.form.score_manual")}
    source = ui.radio(choices, value=str(state.get("insert_score_source") or "save")).props("inline dense")
    source.on_value_change(_source_changed(state, source_area))
    source_area()


def _source_changed(state: dict, area):
    def on_change(event) -> None:
        state["insert_score_source"] = str(event.value or "save")
        state["insert_record_pick"] = 0
        area.refresh()
    return on_change


def _save_score_block(session, state: dict, refresh, area) -> None:
    pool = state.get("insert_scores")
    if pool is None:
        ui.label(_t(session, "edit.form.loading_save_scores")).classes("text-[11px] wb-muted")
        _load_scores_once(session, state, area)
        return
    if pool.get("error"):
        ui.label(_t(session, "edit.form.save_scores_failed", error=pool['error'])).classes("text-xs wb-err")
        return
    records = list(pool.get("records") or [])
    if not records:
        ui.label(_t(session, "edit.form.no_scores")).classes("text-xs wb-warn")
        return
    ui.label(_t(session, "edit.form.scores_loaded", label=pool.get('label') or _t(session, "edit.form.score_save"),
                  count=len(records))).classes("text-xs wb-ok")
    panel.record_picker(session, state, refresh, records)


def _load_scores_once(session, state: dict, area) -> None:
    """進場自動讀一次存檔成績池（讀檔走 run_task；區服沿用 core 預設）。"""
    async def on_load() -> None:
        result = await widgets.run_task(session, _t(session, "edit.task.read_scores"), timeline_ops.load_save_score_pool,
                                        panel.save_dir_of(session), str(getattr(session, "region", "") or "INT"))
        if result["ok"]:
            records, label = result["result"] or ([], "")
            state["insert_scores"] = {"records": list(records or []), "label": str(label or ""), "error": ""}
        else:
            state["insert_scores"] = {"records": [], "label": "", "error": str(result.get("error") or "")}
        if widgets.ui_alive():
            area.refresh()
    ui.timer(LOAD_DELAY, on_load, once=True)


def _json_score_block(session, state: dict, refresh, area) -> None:
    async def on_upload(event) -> None:
        await _parse_json(session, state, event.content.read(), area)

    async def on_parse_text() -> None:
        await _parse_json(session, state, str(box.value or ""), area)

    ui.upload(on_upload=on_upload, auto_upload=True, max_file_size=UPLOAD_JSON_MAX_MB * 1024 * 1024,
              label=_t(session, "edit.form.upload_json")).props("flat dense").classes("w-full")
    box = ui.textarea(_t(session, "edit.form.paste_json")).props("dense outlined").classes("w-full")
    with ui.row().classes("gap-2 items-center flex-wrap"):
        ui.button(_t(session, "edit.form.parse_json"), on_click=on_parse_text).props("dense no-caps")
        ui.label(_t(session, "edit.form.parse_hint")).classes("text-[11px] wb-muted")
    records = state.get("insert_json_records")
    if not records:
        ui.label(_t(session, "edit.form.no_parsed")).classes("text-[11px] wb-muted")
        return
    ui.label(_t(session, "edit.form.parsed", count=len(records))).classes("text-xs wb-ok")
    panel.record_picker(session, state, refresh, records)


async def _parse_json(session, state: dict, payload, area) -> None:
    result = await widgets.run_task(session, _t(session, "edit.task.parse_json"), records_from_json, payload, lang=session.language)
    if not result["ok"]:
        return  # run_task 已跳錯誤通知
    records = list(result["result"] or [])
    state["insert_json_records"] = records
    state["insert_record_pick"] = 0
    if widgets.notify_safe(_t(session, "edit.form.parsed", count=len(records)), type="positive"):
        area.refresh()


def records_from_json(payload, lang=None) -> list[dict]:
    """JSON bytes／文字 → 正規化成績；`json.loads` 只把文字轉物件，欄位正規化仍在 core。"""
    text = data_utils.safe_decode(payload) if isinstance(payload, (bytes, bytearray)) else str(payload or "")
    try:
        raw_obj = json.loads(text)
    except ValueError as exc:
        raise CoreError("records_invalid", i18n.t("edit.form.json_invalid", lang, error=exc)) from exc
    try:
        return timeline_ops.parse_b30_json_records(raw_obj)
    except ValueError as exc:
        raise CoreError("records_invalid", str(exc)) from exc


def _manual_score_block(session, state: dict, refresh) -> None:
    region = music_meta.resolve_save_region(panel.save_paths(session), str(getattr(session, "region", "") or "CN"))
    typed = [""]
    name = ui.select(music_meta.list_song_titles(), label=_t(session, "edit.form.song_name"),
                     with_input=True, new_value_mode="add-unique", clearable=True).props(
        "dense outlined hide-selected fill-input input-debounce=0 options-dense").classes("w-full")
    diff = ui.select(DIFFICULTIES, value=3, label=_t(session, "edit.form.difficulty")).props("dense").classes("w-full")
    level = ui.number(_t(session, "edit.form.level"), value=14.0, min=0, step=0.1, format="%.1f").props("dense").classes("w-full")
    score = ui.number(_t(session, "edit.form.score"), value=1009000, min=0, max=1010000, step=1).props("dense").classes("w-full")
    combo = ui.select({"": _t(session, "common.none"), "fc": "FC", "aj": "AJ"}, value="", label="FC／AJ").props("dense").classes("w-full")
    artist = ui.input(_t(session, "edit.form.artist")).props("dense outlined").classes("w-full")
    video = ui.input(_t(session, "edit.form.chart_video_path")).props("dense outlined").classes("w-full")
    mode = panel.insert_mode_select(session, "edit.insert.mode_template")
    button = ui.button(_t(session, "edit.form.insert_template")).props("dense no-caps")

    def on_name_input(event) -> None:
        typed[0] = str(event.args or "")

    def on_song_meta_change(_event) -> None:
        info = music_meta.lookup_song_manual_defaults(
            str(name.value or typed[0] or "").strip(), panel.int_or(diff.value, 3), region)
        if not info: return
        if info["level"] is not None: level.set_value(info["level"])
        if info["artist"]: artist.set_value(info["artist"])

    name.on("input-value", on_name_input); name.on_value_change(on_song_meta_change); diff.on_value_change(on_song_meta_change)

    def build_payload():
        song_name = str(name.value or typed[0] or "").strip()
        if not song_name:
            widgets.notify_safe(_t(session, "edit.form.song_required"), type="warning")
            return None
        video_path = str(video.value or "").strip()
        record = {"song_name": song_name, "artist": str(artist.value or "").strip(),
                  "level_index": panel.int_or(diff.value, 3), "level": panel.float_or(level.value, 0.0),
                  "score": panel.int_or(score.value, 0), "full_combo": str(combo.value or ""), "video_path": video_path}
        return {"record": record, "insert_mode": panel.insert_mode_of(mode), "video_path": video_path}

    button.on_click(panel.insert_handler(
        session, state, refresh, _t(session, "edit.form.insert_template"), "b30_template",
        build_payload, button, panel.template_finish(session, state)))

# ---------------------------------------------------------------- T14 舊卡
def old_card_form(session, state: dict, refresh) -> None:
    """T14 舊卡：進場讀小卡庫；選一張看只讀摘要 → 插入。"""

    @ui.refreshable
    def area() -> None:
        cards = state.get("insert_cards")
        if cards is None:
            ui.label(_t(session, "edit.form.loading_cards")).classes("text-[11px] wb-muted")
            return
        if state.get("insert_cards_error"):
            ui.label(_t(session, "edit.form.cards_failed",
                            error=state['insert_cards_error'])).classes("text-xs wb-err")
            return
        if not cards:
            ui.label(_t(session, "edit.form.cards_empty")).classes("text-xs wb-warn")
            return
        ui.label(_t(session, "edit.form.cards_count", count=len(cards))).classes("text-xs")
        labels = {i: _card_label(card, session.language) for i, card in enumerate(cards)}
        pick = state.get("insert_card_pick")
        pick = pick if isinstance(pick, int) and 0 <= pick < len(cards) else 0
        select = ui.select(labels, value=pick, label=_t(session, "edit.form.pick_old_card")).props(
            "dense options-dense").classes("w-full")

        def on_change(event) -> None:
            state["insert_card_pick"] = panel.int_or(event.value, 0)
            area.refresh()

        select.on_value_change(on_change)
        _card_preview(cards[pick], session.language)
        mode = panel.insert_mode_select(session, "edit.insert.mode_old_card")
        button = ui.button(_t(session, "edit.form.insert_old_card")).props("dense no-caps")

        def build_payload():
            index = panel.selected_index(select, len(cards))
            return {"card": dict(cards[index]), "insert_mode": panel.insert_mode_of(mode)}

        button.on_click(panel.insert_handler(
            session, state, refresh, _t(session, "edit.form.insert_old_card_action"),
            "old_card", build_payload, button))

    area()
    if state.get("insert_cards") is None:
        _load_cards_once(session, state, area)


def _card_label(card: dict, lang) -> str:
    """下拉標籤（舊版口徑）：`歌名 · 難度 · 來自 origin_save`。"""
    clip = card.get("clip") or {}
    song = str(card.get("song_name") or clip.get("song_name") or "—")
    return i18n.t("edit.form.card_label", lang, song=song, diff=panel.diff_label(card),
                  origin=card.get('origin_save') or '—')


def _card_preview(card: dict, lang) -> None:
    """只讀文字預覽（不載圖，避免一次拉幾十張縮圖）：評論摘要／貼圖張數／入出點。"""
    clip = card.get("clip") or {}
    overlays = list(clip.get("overlay_images") or [])
    text = str(clip.get("text") or "").strip().replace("\n", " ")
    summary = (text[:60] + "…") if len(text) > 60 else (text or i18n.t(
        "edit.form.no_comment_text", lang))
    start = clip.get("start") if clip.get("start") is not None else 0
    end = clip.get("end") if clip.get("end") is not None else "—"
    ui.label(i18n.t("edit.form.comment_preview", lang, summary=summary)).classes(
        "text-[11px] wb-muted break-all")
    ui.label(i18n.t("edit.form.card_meta", lang, overlays=len(overlays), start=start,
                    end=end, duration=clip.get('duration') or '—')).classes(
        "text-[11px] wb-muted")


def _load_cards_once(session, state: dict, area) -> None:
    """進場讀一次小卡庫（run_task；空庫是正常狀態，讀失敗才有錯誤字）。"""
    async def on_load() -> None:
        result = await widgets.run_task(
            session, _t(session, "edit.task.read_cards"), card_library.list_cards,
            panel.save_paths(session))
        state["insert_cards"] = list(result["result"] or []) if result["ok"] else []
        state["insert_cards_error"] = "" if result["ok"] else str(result.get("error") or "")
        if widgets.ui_alive():
            area.refresh()
    ui.timer(LOAD_DELAY, on_load, once=True)


__all__ = ["b30_song_form", "b30_template_form", "old_card_form", "records_from_json",
           "transition_form"]
