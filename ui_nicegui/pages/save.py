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
from ui_nicegui import confirm_dialog, shell, status, widgets
from ui_nicegui.pages import save_cn_panel, save_library
from ui_nicegui.pages.save_cn_panel import DATA_TYPES, SERVERS

REGIONS = {
    "CN": ("國服", "水魚／落雪查分器（官方 OAuth，免帳號密碼）"),
    "INT": ("國際服", "上傳 CHUNITHM-NET 匯出的 JSON"),
    "JP": ("日服", "上傳 CHUNITHM-NET 匯出的 JSON"),
    "OTHER": ("其他", "上傳 CSV 或直接貼成績（rating 用日服定數）"),
}


def register(session) -> None:
    @ui.page("/save")
    async def save_page():
        with shell.frame("① 存檔", session=session, active="/save"):
            ui.label("左邊是既有存檔，右邊按你玩的區服取得成績。").classes(
                "text-xs wb-muted")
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
                        ui.label(f"我的存檔（顯示 {len(rows)} 份）").classes(
                            "text-sm font-bold")
                        ui.button("重新整理", on_click=save_list.refresh,
                                  color=None).props("dense flat no-caps")
                    if not rows:
                        widgets.empty(f"{session.username or '這個玩家'} 還沒有存檔",
                                      "用右邊的表單取得第一份")
                        return
                    metas = await widgets.run_task(
                        session, "讀存檔摘要", _metas_of, rows, session.root)
                    if not widgets.ui_alive():
                        return
                    infos = metas["result"] if metas["ok"] else {}
                    for row in rows:
                        await _save_row(session, row, infos.get(row["text"], {}),
                                        save_list, delete_dialog)

            async def _save_row(sess, row: dict, info: dict, refresher, dialog) -> None:
                server = SERVERS.get(str(info.get("server") or ""), str(info.get("server") or "—"))
                created = str(info.get("created") or "").replace("T", " ")[:16] or row["save_id"]
                with ui.row().classes("w-full items-center gap-2 py-1" +
                                     (" wb-row-on" if row["active"] else "")):
                    with ui.column().classes("gap-0 flex-1"):
                        ui.label(f"{row['username']}／{row['save_id']}").classes("text-sm")
                        ui.label(f"{info.get('region') or '—'}·{server}·{created}"
                                 + ("" if row["has_config"] else "·尚未產剪輯配置")
                                 ).classes("text-[11px] wb-muted")

                    async def on_load() -> None:
                        _select(sess, row["username"], row["save_id"])
                        await refresher.refresh()

                    def on_open() -> None:
                        open_file_explorer(
                            get_user_version_dir(row["username"], row["save_id"], sess.root))

                    ui.button("加載", on_click=on_load).props(
                        "dense " + ("unelevated color=primary" if row["active"] else "outline"))
                    ui.button("資料夾", on_click=on_open, color=None).props("dense flat")
                    ui.button("刪除", on_click=_delete_picker(
                        sess, row, dialog, refresher)).props(
                        "dense flat no-caps color=negative")

            with left:
                await save_list()
                save_library.library_card(session)

            with right:
                with widgets.card():
                    ui.label("新建／取得成績").classes("text-sm font-bold")
                    ready = data_utils.music_data_state().get("core_ready")
                    if not ready:
                        ui.label("譜面資料尚未就緒：程式啟動時會在背景補齊，稍後重新整理；"
                                 "連網後重開仍未就緒就是網路問題。").classes(
                            "text-xs wb-warn")
                    ui.label("先選區服，才會出現對應的取得方式。").classes("text-xs wb-muted")
                    username_input = ui.input("玩家名稱（存檔資料夾名）").classes("w-full")
                    save_id_input = ui.input("存檔名（可留空＝用現在時間）").classes("w-full")

                    @ui.refreshable
                    def form() -> None:
                        if not view["region"]:
                            ui.label("↑ 先選一個區服").classes("text-xs wb-muted")
                            return
                        if view["region"] == "CN":
                            save_cn_panel.cn_form(
                                session, view, form, username_input, save_id_input,
                                on_created)
                            return
                        _upload_form(session, view, form)
                        ui.button("建立存檔", on_click=_build_picker(
                            session, view, username_input, save_id_input, save_list)).props(
                            "unelevated color=primary").classes("w-full")
                        widgets.note("建檔後會自動切換到新存檔，清單立即更新。")

                    async def on_created(created: dict) -> None:
                        """國服面板建檔成功後接手：切到新存檔並重畫左邊清單。"""
                        _select(session, created["username"], created["save_id"])
                        if widgets.ui_alive():
                            await save_list.refresh()

                    def refresh_panel() -> None:
                        form.refresh()

                    with ui.row().classes("gap-2 flex-wrap"):
                        for key, (label, hint) in REGIONS.items():
                            widgets.chip(
                                label, view["region"] == key,
                                _region_picker(view, key, refresh_panel))

                    form()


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
    session.log(f"切換存檔：{username}／{save_id}")


def _delete_picker(session, row: dict, dialog, refresher):
    """回一個具名點擊回呼：開確認彈窗，確認後才真的刪（IO 全走 core）。"""
    username, save_id = row["username"], row["save_id"]

    async def on_confirm():
        result = await widgets.run_task(
            session, f"刪除存檔 {username}／{save_id}", danger_ops.delete_save,
            username, save_id, root=session.root)
        if not result["ok"]:
            return result["error"] or False
        await _after_delete(session, row, refresher)
        return True

    def on_delete() -> None:
        dialog.open(
            title=f"你要刪除【{username} - {save_id}】？",
            body="會一併清除該存檔的 Best50 資料、卡片圖與影片，不可撤銷。",
            confirm_text="確定刪除",
            on_confirm=on_confirm)

    return on_delete


async def _after_delete(session, row: dict, refresher) -> None:
    """刪檔成功後收尾：刪的是目前存檔才改錨點（最新一份），再重畫清單。"""
    label = f"{row['username']}／{row['save_id']}"
    if row["active"]:
        latest = save_index.latest_entry(root=session.root)
        if latest:
            _select(session, latest["username"], latest["save_id"])
        else:
            session.select_save("", "")
            save_index.clear_last_save(root=session.root)
        status.forget(session)
    session.log(f"刪除存檔：{label}", "ok")
    if widgets.ui_alive():
        await refresher.refresh()
    widgets.notify_safe(f"已刪除存檔 {label}", type="positive")


def _region_picker(view: dict, key: str, refresh) -> None:
    def on_pick() -> None:
        view["region"] = key
        view["records"] = []
        view["text"] = ""
        refresh()
    return on_pick


def _build_picker(session, view: dict, name_input, id_input, refresher):
    async def on_build() -> None:
        username = (name_input.value or "").strip()
        if not username:
            ui.notify("先填玩家名稱", type="warning")
            return
        region = "JP" if view["region"] == "OTHER" else view["region"]
        if not (view["text"] or "").strip():
            ui.notify("先上傳檔案或貼成績", type="warning")
            return
        source = "csv" if view["region"] == "OTHER" else "monkey"
        result = await widgets.run_task(
            session, "建立存檔", _create, username, source, view["text"], region,
            view["server"], (id_input.value or "").strip() or None, session.root)
        alive = widgets.ui_alive()
        if not result["ok"]:
            view["note"] = f"建檔失敗：{result['error']}"
            if alive:
                refresher.refresh()
            return
        created = result["result"]
        _select(session, created["username"], created["save_id"])
        view["note"] = (f"已建立 {created['save_id']}：{created['count']} 首（{created['region']}）")
        session.log(view["note"], "ok")
        if alive:
            await refresher.refresh()
    return on_build


def _create(username, source, text, region, server, save_id, root) -> dict:
    created = save_ops.save_from_text(
        username, source, text, save_id=save_id, region=region, server=server,
        make_config=True, root=root)
    return {"username": created["username"], "save_id": created["save_id"],
            "count": created.get("record_count", 0), "region": region}


# ---------------------------------------------------------------- 其他區服（上傳）
def _upload_form(session, view: dict, form) -> None:
    is_json = view["region"] in ("INT", "JP")
    label = "上傳 CHUNITHM-NET 匯出的 JSON" if is_json else "上傳 CSV（.csv／.txt）"

    async def on_upload(event) -> None:
        raw = event.content.read()
        view["filename"] = getattr(event, "name", "") or ""
        decoded = await widgets.run_task(
            session, "解碼上傳檔案", data_utils.safe_decode, raw)
        view["text"] = (decoded["result"] if decoded["ok"] else "") or ""
        if not widgets.ui_alive():
            return
        await _parse(session, view, form)

    async def on_parse() -> None:
        await _parse(session, view, form)

    ui.upload(on_upload=on_upload, auto_upload=True, max_file_size=4 * 1024 * 1024,
              label=label).props("flat dense").classes("w-full")
    if view["region"] == "OTHER":
        area = ui.textarea("或直接貼成績（每行一筆）", value=view["text"]).classes("w-full")

        async def on_paste() -> None:
            view["text"] = area.value or ""
            await _parse(session, view, form)

        ui.button("解析貼上的內容", on_click=on_paste).props("dense")
    else:
        area = None
    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.label("要建立哪種存檔").classes("text-xs wb-muted")
        for key in DATA_TYPES:
            widgets.chip(DATA_TYPES[key], view["data_type"] == key,
                         _type_picker(view, key, form))
    if view["filename"]:
        ui.label(f"已讀取：{view['filename']}").classes("text-[11px] wb-muted")
    if view["records"]:
        ui.label(f"解析到 {len(view['records'])} 筆（預覽前 8 筆）").classes("text-xs")
        rows = [{"曲名": r.get("song_name") or r.get("title") or "",
                 "難度": r.get("level_index") or r.get("difficulty") or "",
                 "分數": r.get("score")} for r in view["records"][:8]]
        ui.table(columns=[{"name": k, "label": k, "field": k} for k in ("曲名", "難度", "分數")],
                 rows=rows, row_key="曲名").props("dense flat").classes("w-full")
    if view.get("note"):
        ui.label(view["note"]).classes("text-[11px] wb-muted")


async def _parse(session, view: dict, form) -> None:
    source = "csv" if view["region"] == "OTHER" else "monkey"
    result = await widgets.run_task(session, "解析成績", save_ops.parse_records,
                                    source, view["text"])
    if not result["ok"]:
        view["records"] = []
        view["note"] = f"解析失敗：{result['error']}"
    else:
        records = list(result["result"] or [])
        view["records"] = records
        view["note"] = f"解析到 {len(records)} 筆" if records else "沒有解析到任何成績"
    if widgets.ui_alive():
        form.refresh()


def _type_picker(view: dict, key: str, form):
    def on_pick() -> None:
        view["data_type"] = key
        form.refresh()
    return on_pick
