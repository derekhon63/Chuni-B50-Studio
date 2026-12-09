"""① 存檔的國服那一支：授權 → 取候選池 → 直接用候選池建立存檔。

為什麼要拆出來：`save.py` 原本就 390 行、貼著 400 行的守門線；國服這一支要放授權列、
兩個 chip 篩選、上限輸入與建檔回調，再塞進去就是為了行數把守門線撐破。拆開之後
`save.py` 只負責委託與「建檔後切到新存檔」，國服的畫面與回調都在這裡。

邊界：本模組不讀寫檔案、不解析 JSON、不叫外部命令；取數與落盤一律走 core
（`data_utils.build_cn_pool` → `save_ops.create_save_from_pool`），OAuth 只經
`ui_nicegui.oauth` 轉接。耗時操作一律 `await widgets.run_task(...)`，不在事件迴圈同步阻塞。
"""
from __future__ import annotations

from nicegui import ui

from core import data_utils, oauth_utils, save_ops
from ui_nicegui import oauth, widgets

# chip 選項放在這裡，`save.py` 反向 import 同一份（其他區服的上傳表單也用 `DATA_TYPES`），
# 避免兩邊各維護一套而慢慢分叉。
SERVERS = {"fish": "水魚 fish", "lxns": "落雪 lxns"}
POOLS = {data_utils.POOL_BRIEF: "簡略成績（b30／n20）",
         data_utils.POOL_FULL: "完整歷史（自行分組）"}
DATA_TYPES = {"全都要": "舊曲 + 新曲", "僅舊曲": "只要 B30", "僅新曲": "只要 N20"}
DEFAULT_LIMIT = 50


def cn_form(session, view: dict, form, name_input, id_input, on_created) -> None:
    """畫出國服建檔面板（授權 → 條件 → 候選池預覽 → 建立）。

    `view` 是 `save.py` 的頁面狀態（server／pool／data_type／grouped／note 共用同一份），
    `form` 是那頁的 refreshable，`name_input`／`id_input` 是卡片上的玩家名與存檔名，
    `on_created(created)` 由 `save.py` 提供（切到新存檔＋重畫清單），本模組不碰存檔切換。
    """
    _auth_row(session, view, form)
    _condition_rows(view, form)
    cap_input = ui.number("取前幾首（按 Rating 降序）", value=DEFAULT_LIMIT, min=1, max=300,
                          precision=0).classes("w-52")
    _preview_row(session, view, form)

    async def on_build() -> None:
        username = (name_input.value or "").strip()
        if not username:
            ui.notify("先填玩家名稱", type="warning")
            return
        result = await widgets.run_task(
            session, "用候選池建立存檔", _build_from_pool, username, view["server"],
            view["pool"], view["data_type"], bool(view["grouped"]),
            _limit_value(cap_input), (id_input.value or "").strip() or None, session.root)
        alive = widgets.ui_alive()
        if not result["ok"]:
            view["note"] = f"建檔失敗：{result['error']}"
            if alive:
                form.refresh()
            return
        created = result["result"]
        view["note"] = (f"已建立 {created['save_id']}：{created['record_count']} 首"
                        f"（{SERVERS.get(view['server'], view['server'])}／{view['data_type']}）")
        session.log(view["note"], "ok")
        if alive:
            await on_created(created)
            form.refresh()

    with ui.row().classes("items-center gap-2"):
        ui.button("用候選池建立存檔", on_click=on_build).props(
            "unelevated color=primary").classes("w-full")
    widgets.note("建檔後會自動切換到新存檔，清單立即更新。")


# ---------------------------------------------------------------- 授權
def _auth_row(session, view: dict, form) -> None:
    """水魚／落雪切換與授權狀態（憑證只在本機，本頁不讀內容）。"""
    with ui.row().classes("gap-2 flex-wrap"):
        for key, label in SERVERS.items():
            widgets.chip(label, view["server"] == key, _server_picker(view, key, form))
    logged = oauth_utils.is_fish_logged_in() if view["server"] == "fish" \
        else oauth_utils.is_lxns_logged_in()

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

    with ui.row().classes("w-full items-center gap-2"):
        ui.label("授權狀態：" + ("已授權（憑證只在本機）" if logged else "未授權")).classes(
            "text-xs " + ("text-emerald-300" if logged else "text-amber-300"))
        ui.button("授權" if not logged else "重新授權", on_click=on_authorize).props("dense")
        ui.button("重新整理", on_click=on_refresh).props("dense flat")
        ui.button("斷開連接", on_click=on_logout).props("dense flat")


# ---------------------------------------------------------------- 取池條件
def _condition_rows(view: dict, form) -> None:
    """成績來源／資料類型的 chips（頂部一列，沿用本頁既有樣式）。"""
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


def _preview_row(session, view: dict, form) -> None:
    """先拉一次候選池看命中什麼，再決定要不要建檔（預覽不落盤）。"""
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


# ---------------------------------------------------------------- 小回調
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


# ---------------------------------------------------------------- 執行緒池工作
def _limit_value(cap_input) -> int:
    """上限輸入 → int；讀不出就退回預設。合法性由 core 判（`limit_invalid`），不重寫一套。"""
    try:
        return int(cap_input.value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT


def _build_from_pool(username, server, pool, data_type, grouped, limit, save_id, root) -> dict:
    """執行緒池裡執行：取一次候選池（只在記憶體，不落盤）→ 交給 core 收斂並建檔。

    取數與建檔合併成一個任務，是因為兩者都要等網路／磁碟；拆成兩個任務只會多一條
    「執行中」記錄，使用者看到的還是同一段等待。
    """
    pool_result = data_utils.build_cn_pool(server, data_type, pool_source=pool,
                                           group_parts=grouped)
    return save_ops.create_save_from_pool(
        username, server, pool_result, save_id=save_id, limit=limit,
        make_config=True, root=root)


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


__all__ = ["DATA_TYPES", "DEFAULT_LIMIT", "POOLS", "SERVERS", "cn_form"]
