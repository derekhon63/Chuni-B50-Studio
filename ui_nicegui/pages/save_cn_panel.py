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
CN_MODES = (
    ("b50", "save.cn.mode_b50", data_utils.POOL_BRIEF, "全都要"),
    ("b30", "save.cn.mode_b30", data_utils.POOL_BRIEF, "僅舊曲"),
    ("all", "save.cn.mode_all", data_utils.POOL_FULL, "全都要"),
)


def cn_source_panel(session, view: dict, refresh) -> None:
    """步驟 1 子面板：查分器＋授權狀態（同列）→ 抓取範圍（三選一）。"""
    with ui.element("div").classes("wb-save-subpanel"):
        _auth_row(session, view, refresh)
        _condition_rows(session, view, refresh)


def cn_actions(session, view: dict, refresh, name_input, id_input, on_created) -> None:
    """底部操作列：主按鈕「拉取並建立存檔」＋次按鈕「先預覽候選池」水平並排。"""
    lang = session.language

    async def on_build() -> None:
        username = (name_input.value or "").strip()
        if not username:
            ui.notify(i18n.t("save.need_username", lang), type="warning")
            return
        result = await widgets.run_task(
            session, i18n.t("save.cn.create_task", lang), _build_from_pool, username,
            view["server"], view["pool"], view["data_type"], True,
            (id_input.value or "").strip() or None, session.root)
        alive = widgets.ui_alive()
        if not result["ok"]:
            view["note"] = i18n.t("save.create_failed", lang, error=result["error"])
            if alive:
                refresh()
            return
        created = result["result"]
        server = i18n.t(SERVERS.get(view["server"], ""), lang) or view["server"]
        mode_key = _current_mode(view)
        mode_label = next(i18n.t(lbl, lang) for k, lbl, _, _ in CN_MODES if k == mode_key)
        view["note"] = i18n.t("save.cn.created_note", lang, save_id=created["save_id"],
                              count=created["record_count"], server=server,
                              data_type=mode_label)
        session.log(view["note"], "ok")
        if alive:
            await on_created(created)
            refresh()

    async def on_fetch_pool() -> None:
        raw, error = await _fetch_pool(session, view)
        if error:
            view["note"] = i18n.t("save.cn.fetch_failed", lang, error=error)
            if widgets.ui_alive():
                refresh()
            return
        stats = await _pool_stats(session, view, raw)
        view["note"] = (i18n.t("save.cn.pool_stats", lang, stats=stats) if stats
                        else i18n.t("save.cn.pool_empty", lang))
        if widgets.ui_alive():
            refresh()

    with ui.row().classes("w-full items-center gap-3 flex-wrap pt-1"):
        ui.button(i18n.t("save.cn.create_primary", lang), on_click=on_build).props(
            "unelevated color=primary no-caps")
        ui.button(i18n.t("save.cn.preview_secondary", lang), on_click=on_fetch_pool,
                  color=None).props("outline no-caps")
        ui.label(i18n.t("save.auto_switch_hint", lang)).classes("text-xs wb-muted")
    if view.get("note"):
        ui.label(view["note"]).classes("text-xs wb-muted")


def cn_form(session, view: dict, form, name_input, id_input, on_created) -> None:
    """相容舊入口：依序畫出國服來源子面板與底部操作列。"""
    cn_source_panel(session, view, form.refresh)
    cn_actions(session, view, form.refresh, name_input, id_input, on_created)


# ---------------------------------------------------------------- 授權
def _auth_row(session, view: dict, refresh) -> None:
    """水魚／落雪切換與授權狀態（憑證只在本機，本頁不讀內容）。"""
    lang = session.language
    if view.get("server") == "lxns" and not oauth_utils.LXNS_CLIENT_ID:
        view["server"] = "fish"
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
        refresh()

    def on_logout() -> None:
        if view["server"] == "fish":
            oauth_utils.clear_fish_token()
        else:
            oauth_utils.clear_lxns_token()
        server = i18n.t(SERVERS.get(view["server"], ""), lang) or view["server"]
        session.log(i18n.t("save.log_auth_cleared", lang, server=server), "warn")
        refresh()

    with ui.element("div").classes("wb-save-subrow"):
        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.label(i18n.t("save.cn.server_label", lang)).classes("wb-save-field-lbl")
            for key, label_key in SERVERS.items():
                if key == "lxns" and not oauth_utils.LXNS_CLIENT_ID:
                    btn = widgets.chip(i18n.t("save.server.lxns_todo", lang), False)
                    btn.props("disable").classes("opacity-60")
                    btn.tooltip(i18n.t("save.server.lxns_todo_tip", lang))
                else:
                    widgets.chip(i18n.t(label_key, lang), view["server"] == key,
                                 _server_picker(view, key, refresh))
        with ui.row().classes("items-center gap-2 flex-wrap"):
            with ui.element("span").classes("wb-save-auth-pill"):
                dot_cls = "wb-save-auth-dot wb-save-auth-dot-ok" if logged \
                    else "wb-save-auth-dot wb-save-auth-dot-no"
                ui.element("span").classes(dot_cls)
                ui.label(i18n.t("save.cn.auth_ok_pill" if logged else "save.cn.auth_no_pill",
                                lang)).classes("wb-ok" if logged else "wb-warn")
            if logged:
                ui.button(i18n.t("save.reauthorize", lang), on_click=on_authorize,
                          color=None).props("dense flat no-caps size=sm").classes("wb-muted")
                ui.button(i18n.t("common.refresh", lang), on_click=on_refresh,
                          color=None).props("dense flat no-caps size=sm").classes("wb-muted")
                ui.button(i18n.t("save.disconnect", lang), on_click=on_logout,
                          color=None).props("dense flat no-caps size=sm").classes("wb-muted")
            else:
                ui.button(i18n.t("save.authorize", lang), on_click=on_authorize).props(
                    "dense unelevated color=primary no-caps size=sm")
                ui.button(i18n.t("common.refresh", lang), on_click=on_refresh,
                          color=None).props("dense flat no-caps size=sm").classes("wb-muted")


# ---------------------------------------------------------------- 取池條件
def _current_mode(view: dict) -> str:
    if view.get("pool") == data_utils.POOL_FULL:
        return "all"
    if view.get("data_type") == "僅舊曲":
        return "b30"
    return "b50"


def _condition_rows(session, view: dict, refresh) -> None:
    """抓取範圍三選一：B30 + N20／B30／全曲全抓。"""
    lang = session.language
    active = _current_mode(view)
    with ui.element("div").classes("wb-save-subrow"):
        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.label(i18n.t("save.cn.mode_label", lang)).classes("wb-save-field-lbl")
            for key, label_key, pool, data_type in CN_MODES:
                widgets.chip(i18n.t(label_key, lang), active == key,
                             _mode_picker(view, pool, data_type, refresh))
        ui.label(i18n.t("save.cn.mode_hint", lang)).classes("text-xs wb-muted")


# ---------------------------------------------------------------- 小回調
def _server_picker(view: dict, key: str, refresh):
    def on_pick() -> None:
        view["server"] = key
        refresh()
    return on_pick


def _mode_picker(view: dict, pool: str, data_type: str, refresh):
    def on_pick() -> None:
        view["pool"] = pool
        view["data_type"] = data_type
        view["grouped"] = True
        refresh()
    return on_pick


# ---------------------------------------------------------------- 執行緒池工作
def _build_from_pool(username, server, pool, data_type, grouped, save_id, root) -> dict:
    """執行緒池裡執行：取一次候選池（只在記憶體，不落盤）→ 交給 core 收斂並建檔。

    limit 直接取命中數（至少 1），B30+N20／B30／全曲全抓都不人為截斷。
    """
    pool_result = data_utils.build_cn_pool(server, data_type, pool_source=pool,
                                           group_parts=grouped)
    limit = max(1, len(pool_result.get("hits") or []))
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


__all__ = ["CN_MODES", "DATA_TYPES", "POOLS", "SERVERS", "cn_actions", "cn_form", "cn_source_panel"]
