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
from ui_nicegui import i18n, oauth, widgets

# chip 選項放在這裡，`save.py` 反向 import 同一份（其他區服的上傳表單也用 `DATA_TYPES`），
# 避免兩邊各維護一套而慢慢分叉。
SERVERS = {"fish": "save.server.fish", "lxns": "save.server.lxns"}
POOLS = {data_utils.POOL_BRIEF: "save.pool.brief",
         data_utils.POOL_FULL: "save.pool.full"}
DATA_TYPES = {"全都要": "save.data_type.all", "僅舊曲": "save.data_type.old",
              "僅新曲": "save.data_type.new"}
DEFAULT_LIMIT = 50


def cn_form(session, view: dict, form, name_input, id_input, on_created) -> None:
    """畫出國服建檔面板（授權 → 條件 → 候選池預覽 → 建立）。

    `view` 是 `save.py` 的頁面狀態（server／pool／data_type／grouped／note 共用同一份），
    `form` 是那頁的 refreshable，`name_input`／`id_input` 是卡片上的玩家名與存檔名，
    `on_created(created)` 由 `save.py` 提供（切到新存檔＋重畫清單），本模組不碰存檔切換。
    """
    lang = session.language
    _auth_row(session, view, form)
    _condition_rows(session, view, form)
    cap_input = ui.number(i18n.t("save.cn.cap_label", lang), value=DEFAULT_LIMIT,
                          min=1, max=300, precision=0).classes("w-52")
    _preview_row(session, view, form)

    async def on_build() -> None:
        username = (name_input.value or "").strip()
        if not username:
            ui.notify(i18n.t("save.need_username", lang), type="warning")
            return
        result = await widgets.run_task(
            session, i18n.t("save.cn.create_task", lang), _build_from_pool, username,
            view["server"], view["pool"], view["data_type"], bool(view["grouped"]),
            _limit_value(cap_input), (id_input.value or "").strip() or None, session.root)
        alive = widgets.ui_alive()
        if not result["ok"]:
            view["note"] = i18n.t("save.create_failed", lang, error=result["error"])
            if alive:
                form.refresh()
            return
        created = result["result"]
        server = i18n.t(SERVERS.get(view["server"], ""), lang) or view["server"]
        data_type = i18n.t(DATA_TYPES.get(view["data_type"], ""), lang) or view["data_type"]
        view["note"] = i18n.t("save.cn.created_note", lang, save_id=created["save_id"],
                              count=created["record_count"], server=server,
                              data_type=data_type)
        session.log(view["note"], "ok")
        if alive:
            await on_created(created)
            form.refresh()

    with ui.row().classes("items-center gap-2"):
        ui.button(i18n.t("save.cn.create_button", lang), on_click=on_build).props(
            "unelevated color=primary").classes("w-full")
    widgets.note(i18n.t("save.auto_switch_hint", lang))


# ---------------------------------------------------------------- 授權
def _auth_row(session, view: dict, form) -> None:
    """水魚／落雪切換與授權狀態（憑證只在本機，本頁不讀內容）。"""
    lang = session.language
    with ui.row().classes("gap-2 flex-wrap"):
        for key, label_key in SERVERS.items():
            widgets.chip(i18n.t(label_key, lang), view["server"] == key,
                         _server_picker(view, key, form))
    logged = oauth_utils.is_fish_logged_in() if view["server"] == "fish" \
        else oauth_utils.is_lxns_logged_in()

    def on_authorize() -> None:
        url, error = oauth.begin_auth(view["server"])
        if error:
            ui.notify(error, type="negative")
            return
        ui.navigate.to(url, new_tab=True)
        ui.notify(i18n.t("save.auth_opened", lang), type="info")

    def on_refresh() -> None:
        form.refresh()

    def on_logout() -> None:
        if view["server"] == "fish":
            oauth_utils.clear_fish_token()
        else:
            oauth_utils.clear_lxns_token()
        server = i18n.t(SERVERS.get(view["server"], ""), lang) or view["server"]
        session.log(i18n.t("save.log_auth_cleared", lang, server=server), "warn")
        form.refresh()

    with ui.row().classes("w-full items-center gap-2"):
        ui.label(i18n.t("save.auth_status_ok" if logged else "save.auth_status_no",
                        lang)).classes("text-xs " + ("wb-ok" if logged else "wb-warn"))
        ui.button(i18n.t("save.reauthorize" if logged else "save.authorize",
                         lang), on_click=on_authorize).props("dense")
        ui.button(i18n.t("common.refresh", lang), on_click=on_refresh).props("dense flat")
        ui.button(i18n.t("save.disconnect", lang), on_click=on_logout).props("dense flat")


# ---------------------------------------------------------------- 取池條件
def _condition_rows(session, view: dict, form) -> None:
    """成績來源／資料類型的 chips（頂部一列，沿用本頁既有樣式）。"""
    lang = session.language
    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.label(i18n.t("save.cn.source_label", lang)).classes("text-xs wb-muted")
        for key, label_key in POOLS.items():
            widgets.chip(i18n.t(label_key, lang), view["pool"] == key,
                         _pool_picker(view, key, form))
    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.label(i18n.t("save.cn.data_type_label", lang)).classes("text-xs wb-muted")
        for key, label_key in DATA_TYPES.items():
            widgets.chip(i18n.t(label_key, lang), view["data_type"] == key,
                         _type_picker(view, key, form))
        ui.switch(i18n.t("save.cn.split_groups", lang), value=view["grouped"],
                  on_change=_grouped_switch(view, form))


def _preview_row(session, view: dict, form) -> None:
    """先拉一次候選池看命中什麼，再決定要不要建檔（預覽不落盤）。"""
    lang = session.language

    async def on_fetch_pool() -> None:
        raw, error = await _fetch_pool(session, view)
        if error:
            view["note"] = i18n.t("save.cn.fetch_failed", lang, error=error)
            if widgets.ui_alive():
                form.refresh()
            return
        stats = await _pool_stats(session, view, raw)
        view["note"] = (i18n.t("save.cn.pool_stats", lang, stats=stats) if stats
                        else i18n.t("save.cn.pool_empty", lang))
        if widgets.ui_alive():
            form.refresh()

    with ui.row().classes("items-center gap-2"):
        ui.button(i18n.t("save.cn.fetch_pool", lang), on_click=on_fetch_pool).props("dense")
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
        session, i18n.t("save.cn.fetch_pool_task", session.language),
        data_utils.fetch_cn_pool_raw, view["server"], view["pool"])
    if not result["ok"]:
        return None, result["error"]
    raw, error = result["result"]
    return raw, (error or "")


async def _pool_stats(session, view: dict, raw) -> str:
    result = await widgets.run_task(
        session, i18n.t("save.cn.pool_stats_task", session.language),
        data_utils.build_cn_pool, view["server"], view["data_type"],
        pool_source=view["pool"], raw=raw, group_parts=bool(view["grouped"]))
    if not result["ok"]:
        return ""
    stats = (result["result"] or {}).get("stats") or {}
    return "｜".join(f"{k} {v}" for k, v in list(stats.items())[:6])


__all__ = ["DATA_TYPES", "DEFAULT_LIMIT", "POOLS", "SERVERS", "cn_form"]
