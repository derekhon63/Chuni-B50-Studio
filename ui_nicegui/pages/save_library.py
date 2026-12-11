"""① 存檔頁的曲庫卡片：狀態、版本表、更新按鈕、資料位置。

從 `save.py` 抽出來，維持單檔 ≤400 行；業務全部走 `core.data_utils` 與
`core.sheet_constant_sync`。
"""
from __future__ import annotations

from nicegui import ui

from core import data_utils
from ui_nicegui import widgets



# ---------------------------------------------------------------- 曲庫
def library_card(session) -> None:
    state = data_utils.music_data_state()
    info = data_utils.music_library_status(state.get("note"))

    async def on_update_all() -> None:
        data_utils.start_music_data_update(force=True)
        session.log("已開始更新全部譜面資料（背景執行）", "run")
        ui.notify("已在背景下載譜面資料，稍後刷新本頁", type="info")

    async def on_update_jp() -> None:
        result = await widgets.run_task(session, "更新日/國際服曲庫", _sync_jp)
        if result["ok"]:
            widgets.notify_safe("已同步日服／國際服曲庫與定數表", type="positive")

    with widgets.card():
        ui.label("曲庫（建檔與畫成績板的依據）").classes("text-sm font-bold")
        if state.get("running"):
            ui.label("正在背景更新譜面資料（首次約 30 秒～1 分鐘）").classes(
                "text-xs wb-warn")
        elif not state.get("core_ready"):
            ui.label(f"尚未就緒：{state.get('note') or '本機無曲目資料'}").classes(
                "text-xs wb-warn")
        else:
            ui.label(str(info.get("brief") or "曲庫已就緒")).classes("text-xs")
        for problem in (info.get("problems") or [])[:3]:
            ui.label(f"· {problem}").classes("text-[11px] wb-warn")
        with ui.row().classes("items-center gap-2"):
            ui.button("強制更新全部", on_click=on_update_all).props("dense")
            ui.button("僅更新日／國際服", on_click=on_update_jp,
                      color=None).props("dense flat")


def _sync_jp() -> dict:
    from core import sheet_constant_sync

    return sheet_constant_sync.sync_constants_from_sheet(refresh_jp_from_chunirec=True)


__all__ = ["library_card"]
