"""① 存檔：左邊讀檔管理（加載／資料夾／刪除），右邊按區服分流的新建入口。

流程照舊版（`st_pages/1_Setup_Achivments.py`）而交互照 NiceGUI 重做：
- 左：存檔清單（玩家／存檔號／區服／查分器／建立時間），點一下就切換，不必再按「加載」；
      另有「打開資料夾」；「刪除存檔」在 core 沒有入口 → 停用並標 TODO。
- 右：先選區服（國服 CN／國際服 INT／日服 JP／其他），選了才出現對應的取得方式，
      互斥參數不再平鋪成一排下拉框：
        CN    → 水魚／落雪 OAuth 授權 ＋ 抓取條件（成績來源／資料類型／分組／上限）
        INT/JP→ 上傳 CHUNITHM-NET 匯出的 JSON
        其他  → 上傳 CSV 或直接貼成績（rating 按日服定數算）
- 建檔成功後自動切到新存檔並重畫清單（不必再「單擊其他存檔刷新」）。

紅線：這裡不讀寫檔案、不算 rating、不呼叫下載器；上傳內容只做 `core.data_utils.safe_decode`
解碼後交給 `core.save_ops`。
"""
from __future__ import annotations

from nicegui import ui

from core import data_utils, oauth_utils, page_utils, save_index, save_ops
from core.contracts import CoreError, NotReady
from core.paths import get_user_version_dir, is_artifact_valid, open_file_explorer
from ui_nicegui import oauth, shell, status, widgets
from ui_nicegui.pages import save_library

REGIONS = {
    "CN": ("國服", "水魚／落雪查分器（官方 OAuth，免帳號密碼）"),
    "INT": ("國際服", "上傳 CHUNITHM-NET 匯出的 JSON"),
    "JP": ("日服", "上傳 CHUNITHM-NET 匯出的 JSON"),
    "OTHER": ("其他", "上傳 CSV 或直接貼成績（rating 用日服定數）"),
}
SERVERS = {"fish": "水魚 fish", "lxns": "落雪 lxns"}
POOLS = {data_utils.POOL_BRIEF: "簡略成績（b30／n20）",
         data_utils.POOL_FULL: "完整歷史（自行分組）"}
DATA_TYPES = {"全都要": "舊曲 + 新曲", "僅舊曲": "只要 B30", "僅新曲": "只要 N20"}


def register(session) -> None:
    @ui.page("/save")
    async def save_page():
        with shell.frame("① 存檔", session=session, active="/save"):
            ui.label("左邊是既有存檔，右邊按你玩的區服取得成績。").classes(
                "text-xs wb-muted")
            view = {"region": "", "server": "fish", "data_type": "全都要",
                    "pool": data_utils.POOL_BRIEF, "grouped": True, "text": "",
                    "records": [], "filename": "", "note": ""}

            with ui.row().classes("w-full gap-3 items-start"):
                left = ui.column().classes("flex-1 gap-2")
                right = ui.column().classes("flex-1 gap-2")

            @ui.refreshable
            async def save_list() -> None:
                rows = status.save_rows(session)
                with widgets.card():
                    with ui.row().classes("w-full items-center gap-2"):
                        ui.label(f"我的存檔（顯示 {len(rows)} 份）").classes(
                            "text-sm font-bold")
                        ui.button("重新整理", on_click=save_list.refresh).props(
                            "dense flat no-caps")
                        ui.label("刪除存檔：待補").classes("text-[11px] wb-muted")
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
                        await _save_row(session, row, infos.get(row["text"], {}), save_list)

            async def _save_row(sess, row: dict, info: dict, refresher) -> None:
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
                    ui.button("資料夾", on_click=on_open).props("dense flat")

            with left:
                await save_list()
                save_library.library_card(session)

            with right:
                with widgets.card():
                    ui.label("新建／取得成績").classes("text-sm font-bold")
                    ready = data_utils.music_data_state().get("core_ready")
                    if not ready:
                        ui.label("谱面数据未就绪：程序启动时会在后台补齐，稍后刷新；"
                                 "联网后重开仍未就绪就是网络问题。").classes(
                            "text-xs text-amber-300")
                    ui.label("先選區服，才會出現對應的取得方式。").classes("text-xs wb-muted")
                    username_input = ui.input("玩家名稱（存檔資料夾名）").classes("w-full")
                    save_id_input = ui.input("存檔名（可留空＝用現在時間）").classes("w-full")

                    @ui.refreshable
                    def form() -> None:
                        if not view["region"]:
                            ui.label("↑ 先選一個區服").classes("text-xs wb-muted")
                            return
                        if view["region"] == "CN":
                            _cn_form(session, view, form)
                        else:
                            _upload_form(session, view, form)

                    def refresh_panel() -> None:
                        form.refresh()

                    with ui.row().classes("gap-2 flex-wrap"):
                        for key, (label, hint) in REGIONS.items():
                            widgets.chip(
                                label, view["region"] == key,
                                _region_picker(view, key, refresh_panel))

                    form()
                    ui.button("建立存檔", on_click=_build_picker(
                        session, view, username_input, save_id_input, save_list)).props(
                        "unelevated color=primary").classes("w-full")
                    widgets.note("建檔後會自動切換到新存檔，清單立即更新。")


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
        if view["region"] == "CN":
            ui.notify("國服查分器建檔還缺 core 入口，見下方 TODO", type="warning")
            return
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


# ---------------------------------------------------------------- 國服（OAuth）
def _cn_form(session, view: dict, form) -> None:
    with ui.row().classes("gap-2 flex-wrap"):
        for key, label in SERVERS.items():
            widgets.chip(label, view["server"] == key, _server_picker(view, key, form))
    logged = oauth_utils.is_fish_logged_in() if view["server"] == "fish" \
        else oauth_utils.is_lxns_logged_in()
    with ui.row().classes("w-full items-center gap-2"):
        ui.label("授權狀態：" + ("已授權（憑證只在本機）" if logged else "未授權")).classes(
            "text-xs " + ("text-emerald-300" if logged else "text-amber-300"))

        def on_authorize() -> None:
            url, error = oauth.begin_auth(view["server"])
            if error:
                ui.notify(error, type="negative")
                return
            ui.navigate.to(url, new_tab=True)
            ui.notify("已開授權頁，完成後回本頁按「重新整理」", type="info")

        def on_refresh() -> None:
            form.refresh()

        def on_logout() -> None:
            if view["server"] == "fish":
                oauth_utils.clear_fish_token()
            else:
                oauth_utils.clear_lxns_token()
            session.log(f"已清除 {view['server']} 授權憑證", "warn")
            form.refresh()

        ui.button("授權" if not logged else "重新授權", on_click=on_authorize).props("dense")
        ui.button("重新整理", on_click=on_refresh).props("dense flat")
        ui.button("斷開連接", on_click=on_logout).props("dense flat")

    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.label("成績來源").classes("text-xs wb-muted")
        for key, label in POOLS.items():
            widgets.chip(label, view["pool"] == key, _pool_picker(view, key, form))
    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.label("資料類型").classes("text-xs wb-muted")
        for key, label in DATA_TYPES.items():
            widgets.chip(label, view["data_type"] == key, _type_picker(view, key, form))
        ui.switch("分成 Best／New 兩組", value=view["grouped"],
                  on_change=_grouped_switch(view, form))
    cap_input = ui.number("取前幾首（按 Rating 降序）", value=50, min=1, max=300,
                          precision=0).classes("w-52")

    async def on_fetch_pool() -> None:
        raw, error = await _fetch_pool(session, view)
        if error:
            view["note"] = f"拉取失敗：{error}"
            if widgets.ui_alive():
                form.refresh()
            return
        stats = await _pool_stats(session, view, raw)
        view["note"] = (f"候選池：{stats}" if stats
                        else "候選池已取得，但沒有命中任何曲目")
        if widgets.ui_alive():
            form.refresh()

    with ui.row().classes("items-center gap-2"):
        ui.button("拉取候選池（預覽）", on_click=on_fetch_pool).props("dense")
    if view.get("note"):
        ui.label(view["note"]).classes("text-[11px] wb-muted")
    widgets.todo_placeholder(
        "用候選池建立存檔",
        "core 有 build_cn_pool／update_b50_data（pool→檔案），缺「建目錄＋寫 meta」的存檔層入口；"
        "save_ops.create_save 只吃 records")


def _server_picker(view: dict, key: str, form) -> None:
    def on_pick() -> None:
        view["server"] = key
        form.refresh()
    return on_pick


def _pool_picker(view: dict, key: str, form) -> None:
    def on_pick() -> None:
        view["pool"] = key
        form.refresh()
    return on_pick


def _type_picker(view: dict, key: str, form) -> None:
    def on_pick() -> None:
        view["data_type"] = key
        form.refresh()
    return on_pick


def _grouped_switch(view: dict, form):
    def on_grouped(event) -> None:
        view["grouped"] = bool(event.value)
        form.refresh()
    return on_grouped


async def _fetch_pool(session, view: dict):
    result = await widgets.run_task(
        session, "拉取查分器候選池", data_utils.fetch_cn_pool_raw,
        view["server"], view["pool"])
    if not result["ok"]:
        return None, result["error"]
    raw, error = result["result"]
    return raw, (error or "")


async def _pool_stats(session, view: dict, raw) -> str:
    result = await widgets.run_task(
        session, "統計候選池", data_utils.build_cn_pool,
        view["server"], view["data_type"], pool_source=view["pool"], raw=raw,
        group_parts=bool(view["grouped"]))
    if not result["ok"]:
        return ""
    stats = (result["result"] or {}).get("stats") or {}
    return "｜".join(f"{k} {v}" for k, v in list(stats.items())[:6])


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
