"""⑤ 設定頁的分頁內容：模板、版本、逐首影片來源、素材重生成。

這些分頁都綁在「目前存檔」上，所以各自用 refreshable 跟著 ① 頁的切換重畫。
業務一律走 `core.settings_ops`；這一層不讀寫 JSON 檔，也不解析存檔內容。
"""
from __future__ import annotations

from nicegui import ui

from app_ui import oauth_login, widgets
from core import clip_edit_ops, settings_ops
from core.contracts import CoreError, NotReady

VIDEO_COLUMNS = [
    {"name": "clip_id", "label": "clip", "field": "clip_id", "align": "left"},
    {"name": "song", "label": "曲目", "field": "song", "align": "left"},
    {"name": "level", "label": "難度", "field": "level_label", "align": "left"},
    {"name": "source", "label": "來源", "field": "source_label", "align": "left"},
    {"name": "cache", "label": "快取", "field": "cache_status_label", "align": "left"},
    {"name": "file", "label": "實際檔案", "field": "clip_file", "align": "left"},
]


def _no_save(session) -> bool:
    if session.paths():
        return False
    ui.label("尚未選擇存檔，先到「① 存檔」選一份。").classes("text-sm")
    return True


async def themes_tab(session, status) -> None:
    """模板分頁：列可用模板、套用到目前存檔（可選重畫已生成素材）。"""
    try:
        themes = settings_ops.list_themes()
    except CoreError as exc:
        ui.label(f"讀不到模板清單：{exc.message}").classes("text-sm text-red-300")
        return
    if not themes:
        ui.label("assets/themes/ 底下沒有模板。").classes("text-sm")
        return

    chosen = {"name": themes[0]["name"]}

    @ui.refreshable
    def theme_chips() -> None:
        with ui.row().classes("gap-2 flex-wrap"):
            for theme in themes:
                label = f"{theme['name']}（{theme['kind']}）"
                active = theme["name"] == chosen["name"]
                ui.button(label, on_click=picker(theme["name"])).props("dense").classes(
                    "chugen-chip-active" if active else "chugen-chip")
        ui.label(f"已選：{chosen['name']}").classes("text-xs chugen-muted")

    def picker(name: str):
        def on_pick() -> None:
            chosen["name"] = name
            theme_chips.refresh()
        return on_pick

    async def on_apply() -> None:
        if _no_save(session):
            return
        try:
            paths = widgets.paths_or_raise(session)
            name = ("custom_" if customize_switch.value else "") + chosen["name"]
            result = await widgets.run_blocking(
                settings_ops.apply_theme, paths, name, regen=bool(regen_switch.value))
        except (CoreError, NotReady) as exc:
            widgets.notify_exception(exc)
            status.set_text(f"套用模板失敗：{exc}")
            return
        regen = result.get("regen") or {}
        status.set_text(f"已套用 {result.get('theme')}；重畫 {regen.get('regen', 0)} 張，"
                        f"失敗 {regen.get('failed', 0)} 張")
        ui.notify("模板已套用", type="positive")

    theme_chips()
    with ui.row().classes("items-center gap-4"):
        customize_switch = ui.switch("解鎖座標／顏色編輯（custom_）", value=False)
        regen_switch = ui.switch("套用後重畫已生成素材", value=False)
    with ui.row().classes("items-center gap-2"):
        ui.button("套用此模板", on_click=on_apply).props("dense unelevated color=primary")
        ui.label("重畫會改寫卡片圖；不動座標時建議不勾。").classes("text-xs chugen-muted")


async def versions_tab(session, status) -> None:
    """版本分頁：基準服＋兩個對比服；只寫 versions_manifest，不自動重畫。"""

    @ui.refreshable
    async def body() -> None:
        if _no_save(session):
            return
        try:
            paths = widgets.paths_or_raise(session)
            state = await widgets.run_blocking(settings_ops.version_state, paths)
        except (CoreError, NotReady) as exc:
            widgets.notify_exception(exc)
            return
        available = list(state.get("available") or [])
        selected = list(state.get("selected") or [])
        if not state.get("ready") or not available:
            ui.label("這份存檔還沒有可選版本（曲庫／曲目未就緒）。").classes("text-sm")
            return
        coverage = "／".join(f"{k} {v}" for k, v in (state.get("coverage") or {}).items())
        ui.label(f"區服 {state.get('region') or '—'}｜有定數：{coverage}").classes("text-sm")
        options = {value: value for value in available}
        with ui.row().classes("items-end gap-3"):
            ref = ui.select(options, value=selected[0] if selected else None,
                            label="基準").classes("w-28")
            cmp1 = ui.select(options, value=selected[1] if len(selected) > 1 else None,
                             label="對比 1").classes("w-28")
            cmp2 = ui.select(options, value=selected[2] if len(selected) > 2 else None,
                             label="對比 2").classes("w-28")

            async def on_apply() -> None:
                try:
                    result = await widgets.run_blocking(
                        settings_ops.apply_versions, paths,
                        {"version_ref": ref.value, "version_cmp1": cmp1.value,
                         "version_cmp2": cmp2.value})
                except CoreError as exc:
                    widgets.notify_exception(exc)
                    return
                status.set_text("版本選擇已寫入：" + "／".join(result.get("selected") or []))
                ui.notify("版本已更新", type="positive")

            ui.button("套用", on_click=on_apply).props("dense")
        ui.label("只寫版本選擇，不會自動重畫卡片；要連圖更新去「素材重生成」。").classes(
            "text-xs chugen-muted")

    await body()
    widgets.watch_save(session, body)


async def videos_tab(session, status) -> None:
    """逐首來源分頁：列出配源狀態；貼本機影片路徑換某一首的來源。"""

    @ui.refreshable
    async def body() -> None:
        if _no_save(session):
            return
        try:
            paths = widgets.paths_or_raise(session)
            rows = await widgets.run_blocking(settings_ops.list_videos, paths)
        except (CoreError, NotReady) as exc:
            widgets.notify_exception(exc)
            return
        ui.label(f"逐首來源（{len(rows)} 首；來源＝自動配到的影片，實際檔案＝渲染會讀的檔）") \
            .classes("text-sm")
        ui.table(columns=VIDEO_COLUMNS, rows=rows, row_key="clip_id", pagination=12) \
            .classes("w-full").props("dense flat")
        options = {row["clip_id"]: f"{row['clip_id']}｜{row.get('song_name') or ''}"
                   for row in rows}
        with ui.row().classes("items-center gap-2"):
            clip = ui.select(options, value=(rows[0]["clip_id"] if rows else None),
                             label="要換哪一首").classes("w-64")
            path_input = ui.input("本機影片檔路徑（絕對路徑）").classes("w-[520px]")

            async def on_set() -> None:
                if not clip.value:
                    ui.notify("先選一首", type="warning")
                    return
                try:
                    result = await widgets.run_blocking(
                        clip_edit_ops.set_video_file, dict(paths), "main", clip.value,
                        path_input.value or "")
                except (CoreError, NotReady) as exc:
                    widgets.notify_exception(exc)
                    return
                except Exception as exc:  # noqa: BLE001 - 換源失敗不能靜默
                    widgets.notify_exception(exc)
                    return
                status.set_text(f"{result['clip_id']} 已改用本機檔：{result['video']}")
                path_input.set_value("")
                await body.refresh()

            ui.button("指定本機檔", on_click=on_set).props("dense unelevated")
        with ui.row().classes("items-center gap-2"):
            url_input = ui.input("影片連結（YouTube／Bilibili）").classes("w-[520px]")

            async def on_download() -> None:
                if not clip.value:
                    ui.notify("先選一首", type="warning")
                    return
                link = (url_input.value or "").strip()
                if not link:
                    ui.notify("先貼連結", type="warning")
                    return
                status.set_text(f"下載中：{link}")
                try:
                    result = await widgets.run_blocking(
                        clip_edit_ops.set_video_url, dict(paths), "main", clip.value, link)
                except (CoreError, NotReady) as exc:
                    widgets.notify_exception(exc)
                    status.set_text(f"下載失敗：{exc}")
                    return
                except Exception as exc:  # noqa: BLE001 - 下載失敗不能靜默
                    widgets.notify_exception(exc)
                    status.set_text(f"下載失敗：{exc}")
                    return
                status.set_text(f"{result['clip_id']} 已換成 {result['platform']} 影片："
                                f"{result['video']}")
                url_input.set_value("")
                await body.refresh()

            ui.button("下載並換源", on_click=on_download).props("dense unelevated")
        ui.label("手動指定只改「實際檔案」，不動下載器配源；本機檔不存在會被擋，"
                 "連結只支援 YouTube／Bilibili。").classes("text-xs chugen-muted")

    await body()
    widgets.watch_save(session, body)


def regen_tab(session, status) -> None:
    """素材重生成分頁：重跑成績板卡片（`settings_ops.regen_resources`）。"""
    force_switch = ui.switch("連已存在的卡片一起重畫", value=True)

    async def on_regen() -> None:
        if _no_save(session):
            return
        try:
            paths = widgets.paths_or_raise(session)
            result = await widgets.run_blocking(
                settings_ops.regen_resources, paths, force=bool(force_switch.value))
        except (CoreError, NotReady) as exc:
            widgets.notify_exception(exc)
            status.set_text(f"重生成失敗：{exc}")
            return
        status.set_text(f"重生成：ok {result.get('ok', 0)}／{result.get('total', 0)}，"
                        f"跳過 {result.get('skipped', 0)}，失敗 {len(result.get('failed') or [])}")
        ui.notify("素材重生成完成", type="positive")

    with ui.row().classes("items-center gap-2"):
        ui.button("重新生成卡片", on_click=on_regen).props("dense unelevated color=primary")
        ui.label("進度看「② 準備」或下面進度卡；只畫成績板，不動文字圖。").classes(
            "text-xs chugen-muted")


def login_tab(status) -> None:
    """查分器授權（OAuth）：用瀏覽器授權，結果由頁面每 2 秒輪詢 `pop_auth_result`。

    這裡只負責開授權頁；換票與落盤在 `app_ui/oauth_login`，憑證只存本機。
    """
    ui.label("查分器帳號授權：按鈕會開瀏覽器授權頁，完成後回本頁看結果。").classes(
        "text-sm")

    def launcher(server: str):
        def on_login() -> None:
            url, error = oauth_login.begin_auth(server)
            if error:
                ui.notify(error, type="negative")
                return
            ui.navigate.to(url, new_tab=True)
            status.set_text(f"已開 {server} 授權頁，完成後回本頁")

        return on_login

    with ui.row().classes("items-center gap-2"):
        ui.button("登入 fish", on_click=launcher("fish")).props("dense")
        ui.button("登入 lxns", on_click=launcher("lxns")).props("dense")
    ui.label("憑證只寫本機檔案；下載引擎與抓取參數仍走 CLI（cli.py settings）。").classes(
        "text-xs chugen-muted")


__all__ = ["themes_tab", "versions_tab", "videos_tab", "regen_tab", "login_tab"]
