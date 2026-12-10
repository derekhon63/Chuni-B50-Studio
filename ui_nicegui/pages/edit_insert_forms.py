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

from core import card_library, data_utils, timeline_ops
from core.contracts import CoreError
from ui_nicegui import widgets
from ui_nicegui.pages import edit_insert_panel as panel

DIFFICULTIES = {0: "BASIC", 1: "ADVANCED", 2: "EXPERT", 3: "MASTER", 4: "ULTIMA"}
UPLOAD_MAX_MB = 1024  # 過場影片常見 100–500 MB，4 MB 不夠；1 GiB 是實用上限
UPLOAD_JSON_MAX_MB = 64
LOAD_DELAY = 0.1  # 進場自動讀清單的延遲：等客戶端連上再跑，不在建構期 await


# ---------------------------------------------------------------- T11 存檔曲目
def b30_song_form(session, state: dict, refresh) -> None:
    """T11 存檔曲目：未上軌曲目（或無圖自訂片段）→ 插入位置 → 插入。"""

    @ui.refreshable
    def songs_area() -> None:
        songs = state.get("insert_songs")
        if songs is None:
            ui.label("正在讀取存檔成績…").classes("text-[11px] wb-muted")
            return
        if state.get("insert_songs_error"):
            ui.label(f"讀取未上軌曲目失敗：{state['insert_songs_error']}").classes(
                "text-xs text-red-300")
            return
        if not songs:
            ui.label("目前所有曲目都已上軌").classes("text-xs text-amber-300")
            return
        labels = {i: panel.song_label(rec) for i, rec in enumerate(songs)}
        pick = state.get("insert_song_pick")
        pick = pick if isinstance(pick, int) and 0 <= pick < len(songs) else 0
        select = ui.select(labels, value=pick, label="選擇未上軌曲目").props(
            "dense options-dense").classes("w-full")
        select.on_value_change(panel.pick_changed(state, "insert_song_pick", select))
        mode = panel.insert_mode_select()
        button = ui.button("插入曲目").props("dense no-caps")
        button.on_click(panel.insert_handler(
            session, state, refresh, "插入曲目", "b30_song",
            _song_payload(songs, select, mode), button, _song_finish(state)))

    ui.label("① 未上軌曲目").classes("text-xs font-bold")
    songs_area()
    if state.get("insert_songs") is None:
        _load_songs_once(session, state, songs_area)
    ui.label("② 或新增無圖自訂片段（曲名必填）").classes("text-xs font-bold")
    _custom_clip_block(session, state, refresh)


def _song_payload(songs: list, select, mode):
    def build() -> dict:
        index = panel.selected_index(select, len(songs))
        return {"record": dict(songs[index]), "insert_mode": panel.insert_mode_of(mode)}
    return build


def _song_finish(state: dict):
    def on_finish(_data: dict) -> str:
        state["insert_songs"] = None  # 這條已上軌，下一輪重讀清單
        return "曲目已插入"
    return on_finish


def _custom_clip_block(session, state: dict, refresh) -> None:
    name = ui.input("曲名（必填）").props("dense outlined").classes("w-full")
    diff = ui.select(DIFFICULTIES, value=3, label="難度").props("dense").classes("w-full")
    video = ui.input("本機影片路徑（可留空）").props("dense outlined").classes("w-full")
    mode = panel.insert_mode_select("插入位置（自訂片段）")
    button = ui.button("插入自訂片段").props("dense outline no-caps")

    def build_payload():
        song_name = str(name.value or "").strip()
        if not song_name:
            widgets.notify_safe("請先填曲名", type="warning")
            return None
        return {"song_name": song_name, "level_index": panel.int_or(diff.value, 3),
                "video_path": str(video.value or "").strip(),
                "insert_mode": panel.insert_mode_of(mode)}

    button.on_click(panel.insert_handler(
        session, state, refresh, "插入自訂片段", "custom_clip", build_payload, button))


def _load_songs_once(session, state: dict, area) -> None:
    """進場自動讀一次「未上軌曲目」（run_task；讀完只刷新這一塊）。"""
    async def on_load() -> None:
        result = await widgets.run_task(
            session, "讀取未上軌曲目", timeline_ops.list_unplaced_b30_songs,
            panel.save_paths(session))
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
        holder["name"] = str(getattr(event, "name", "") or "上傳影片")
        widgets.notify_safe(f"已讀取 {holder['name']}（{len(raw) / 1048576:.1f} MB），"
                            "按「插入」才會轉碼落檔", type="positive")

    ui.label("上傳或填本機路徑二選一；mp4 直拷、其它格式由 ffmpeg 轉碼（慢操作走背景）。"
             ).classes("text-[11px] wb-muted")
    title = ui.input("名稱（可留空）").props("dense outlined").classes("w-full")
    src = ui.input("本機影片路徑（mp4/mov/mkv/webm）").props("dense outlined").classes("w-full")
    ui.upload(on_upload=on_upload, auto_upload=True,
              max_file_size=UPLOAD_MAX_MB * 1024 * 1024,
              label=f"或上傳過渡影片（最大 {UPLOAD_MAX_MB} MB）").props(
        "flat dense").classes("w-full")
    duration = ui.number("時長（秒，0＝自動）", value=0, min=0, step=1).props(
        "dense").classes("w-full")
    mode = panel.insert_mode_select("插入位置（過渡）")
    no_sound = ui.checkbox("靜音", value=False)
    button = ui.button("插入過渡影片").props("dense no-caps")
    button.on_click(panel.insert_handler(
        session, state, refresh, "插入過渡影片", "transition",
        _transition_payload(holder, title, src, duration, mode, no_sound), button,
        _transition_finish(holder)))


def _transition_payload(holder, title, src, duration, mode, no_sound):
    def build():
        src_path = str(src.value or "").strip()
        uploaded = holder.get("bytes")
        if not src_path and uploaded is None:
            widgets.notify_safe("請上傳過渡影片，或填入本機影片路徑", type="warning")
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


def _transition_finish(holder):
    def on_finish(_data: dict) -> str:
        holder["bytes"], holder["name"] = None, ""  # 大 bytes 交完 core 就放掉
        return "過渡影片已插入"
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

    ui.label("分數來源").classes("text-xs wb-muted")
    source = ui.radio({"save": "存檔成績", "json": "JSON", "manual": "自己填"},
                      value=str(state.get("insert_score_source") or "save")).props(
        "inline dense")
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
        ui.label("正在自動讀取存檔成績…").classes("text-[11px] wb-muted")
        _load_scores_once(session, state, area)
        return
    if pool.get("error"):
        ui.label(f"讀取存檔成績失敗：{pool['error']}").classes("text-xs text-red-300")
        return
    records = list(pool.get("records") or [])
    if not records:
        ui.label("存檔裡找不到可用的成績 JSON；可改用 JSON 或自己填。").classes(
            "text-xs text-amber-300")
        return
    ui.label(f"已自動讀取：{pool.get('label') or '存檔成績'}"
             f"（共 {len(records)} 條）").classes("text-xs text-emerald-300")
    panel.record_picker(session, state, refresh, records)


def _load_scores_once(session, state: dict, area) -> None:
    """進場自動讀一次存檔成績池（讀檔走 run_task；區服沿用 core 預設）。"""
    async def on_load() -> None:
        result = await widgets.run_task(
            session, "讀取存檔成績", timeline_ops.load_save_score_pool,
            panel.save_dir_of(session), str(getattr(session, "region", "") or "INT"))
        if result["ok"]:
            records, label = result["result"] or ([], "")
            state["insert_scores"] = {"records": list(records or []),
                                      "label": str(label or ""), "error": ""}
        else:
            state["insert_scores"] = {"records": [], "label": "",
                                      "error": str(result.get("error") or "")}
        if widgets.ui_alive():
            area.refresh()
    ui.timer(LOAD_DELAY, on_load, once=True)


def _json_score_block(session, state: dict, refresh, area) -> None:
    async def on_upload(event) -> None:
        await _parse_json(session, state, event.content.read(), area)

    async def on_parse_text() -> None:
        await _parse_json(session, state, str(box.value or ""), area)

    ui.upload(on_upload=on_upload, auto_upload=True,
              max_file_size=UPLOAD_JSON_MAX_MB * 1024 * 1024,
              label="上傳成績 JSON（水魚／落雪／油猴匯出）").props(
        "flat dense").classes("w-full")
    box = ui.textarea("或貼上 JSON").props("dense outlined").classes("w-full")
    with ui.row().classes("gap-2 items-center flex-wrap"):
        ui.button("解析貼上的 JSON", on_click=on_parse_text).props("dense no-caps")
        ui.label("解析結果會出現在下方下拉。").classes("text-[11px] wb-muted")
    records = state.get("insert_json_records")
    if not records:
        ui.label("尚未解析任何成績。").classes("text-[11px] wb-muted")
        return
    ui.label(f"已解析 {len(records)} 筆成績").classes("text-xs text-emerald-300")
    panel.record_picker(session, state, refresh, records)


async def _parse_json(session, state: dict, payload, area) -> None:
    result = await widgets.run_task(session, "解析成績 JSON", records_from_json, payload)
    if not result["ok"]:
        return  # run_task 已跳錯誤通知
    records = list(result["result"] or [])
    state["insert_json_records"] = records
    state["insert_record_pick"] = 0
    if widgets.notify_safe(f"已解析 {len(records)} 筆成績", type="positive"):
        area.refresh()


def records_from_json(payload) -> list[dict]:
    """JSON bytes／文字 → 正規化成績；`json.loads` 只把文字轉物件，欄位正規化仍在 core。"""
    text = data_utils.safe_decode(payload) if isinstance(payload, (bytes, bytearray)) \
        else str(payload or "")
    try:
        raw_obj = json.loads(text)
    except ValueError as exc:
        raise CoreError("records_invalid", f"JSON 格式錯誤：{exc}") from exc
    try:
        return timeline_ops.parse_b30_json_records(raw_obj)
    except ValueError as exc:
        raise CoreError("records_invalid", str(exc)) from exc


def _manual_score_block(session, state: dict, refresh) -> None:
    name = ui.input("曲名（必填）").props("dense outlined").classes("w-full")
    diff = ui.select(DIFFICULTIES, value=3, label="難度").props("dense").classes("w-full")
    level = ui.number("定數", value=14.0, min=0, step=0.1, format="%.1f").props(
        "dense").classes("w-full")
    score = ui.number("分數", value=1009000, min=0, max=1010000, step=1).props(
        "dense").classes("w-full")
    combo = ui.select({"": "無", "fc": "FC", "aj": "AJ"}, value="", label="FC／AJ").props(
        "dense").classes("w-full")
    artist = ui.input("曲師").props("dense outlined").classes("w-full")
    video = ui.input("譜面影片路徑（可留空；缺片會自動背景下載）").props(
        "dense outlined").classes("w-full")
    mode = panel.insert_mode_select("插入位置（模版卡）")
    button = ui.button("插入 B30 模版卡").props("dense no-caps")

    def build_payload():
        song_name = str(name.value or "").strip()
        if not song_name:
            widgets.notify_safe("請先填曲名", type="warning")
            return None
        video_path = str(video.value or "").strip()
        record = {"song_name": song_name, "artist": str(artist.value or "").strip(),
                  "level_index": panel.int_or(diff.value, 3),
                  "level": panel.float_or(level.value, 0.0),
                  "score": panel.int_or(score.value, 0),
                  "full_combo": str(combo.value or ""), "video_path": video_path}
        return {"record": record, "insert_mode": panel.insert_mode_of(mode),
                "video_path": video_path}

    button.on_click(panel.insert_handler(
        session, state, refresh, "插入 B30 模版卡", "b30_template", build_payload, button,
        panel.template_finish(session, state)))


# ---------------------------------------------------------------- T14 舊卡
def old_card_form(session, state: dict, refresh) -> None:
    """T14 舊卡：進場讀小卡庫；選一張看只讀摘要 → 插入。"""

    @ui.refreshable
    def area() -> None:
        cards = state.get("insert_cards")
        if cards is None:
            ui.label("正在讀取小卡庫…").classes("text-[11px] wb-muted")
            return
        if state.get("insert_cards_error"):
            ui.label(f"讀取小卡庫失敗：{state['insert_cards_error']}").classes(
                "text-xs text-red-300")
            return
        if not cards:
            ui.label("小卡庫是空的：只有 B50 資料過時、重建存檔時舊片段才會自動存成小卡。"
                     ).classes("text-xs text-amber-300")
            return
        ui.label(f"小卡庫共 {len(cards)} 張").classes("text-xs")
        labels = {i: _card_label(card) for i, card in enumerate(cards)}
        pick = state.get("insert_card_pick")
        pick = pick if isinstance(pick, int) and 0 <= pick < len(cards) else 0
        select = ui.select(labels, value=pick, label="選擇舊卡").props(
            "dense options-dense").classes("w-full")

        def on_change(event) -> None:
            state["insert_card_pick"] = panel.int_or(event.value, 0)
            area.refresh()

        select.on_value_change(on_change)
        _card_preview(cards[pick])
        mode = panel.insert_mode_select("插入位置（舊卡）")
        button = ui.button("插入所選小卡").props("dense no-caps")

        def build_payload():
            index = panel.selected_index(select, len(cards))
            return {"card": dict(cards[index]), "insert_mode": panel.insert_mode_of(mode)}

        button.on_click(panel.insert_handler(
            session, state, refresh, "插入舊卡", "old_card", build_payload, button))

    area()
    if state.get("insert_cards") is None:
        _load_cards_once(session, state, area)


def _card_label(card: dict) -> str:
    """下拉標籤（舊版口徑）：`歌名 · 難度 · 來自 origin_save`。"""
    clip = card.get("clip") or {}
    song = str(card.get("song_name") or clip.get("song_name") or "—")
    return f"{song} · {panel.diff_label(card)} · 來自 {card.get('origin_save') or '—'}"


def _card_preview(card: dict) -> None:
    """只讀文字預覽（不載圖，避免一次拉幾十張縮圖）：評論摘要／貼圖張數／入出點。"""
    clip = card.get("clip") or {}
    overlays = list(clip.get("overlay_images") or [])
    text = str(clip.get("text") or "").strip().replace("\n", " ")
    summary = (text[:60] + "…") if len(text) > 60 else (text or "（無評論文字）")
    start = clip.get("start") if clip.get("start") is not None else 0
    end = clip.get("end") if clip.get("end") is not None else "—"
    ui.label(f"評論：{summary}").classes("text-[11px] wb-muted break-all")
    ui.label(f"貼圖 {len(overlays)} 張｜入點 {start}s｜出點 {end}s"
             f"｜時長 {clip.get('duration') or '—'}s").classes("text-[11px] wb-muted")


def _load_cards_once(session, state: dict, area) -> None:
    """進場讀一次小卡庫（run_task；空庫是正常狀態，讀失敗才有錯誤字）。"""
    async def on_load() -> None:
        result = await widgets.run_task(
            session, "讀取舊卡", card_library.list_cards, panel.save_paths(session))
        state["insert_cards"] = list(result["result"] or []) if result["ok"] else []
        state["insert_cards_error"] = "" if result["ok"] else str(result.get("error") or "")
        if widgets.ui_alive():
            area.refresh()
    ui.timer(LOAD_DELAY, on_load, once=True)


__all__ = ["b30_song_form", "b30_template_form", "old_card_form", "records_from_json",
           "transition_form"]
