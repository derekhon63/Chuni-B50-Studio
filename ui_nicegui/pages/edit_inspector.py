"""③ 剪輯右側檢查器：文案／分段／評論圖＋「素材庫」入口（貼圖明細在 `edit_overlay_panel`）。

從 `edit_panels.py` 拆出來的理由：那支已 361 行，貼圖圖層＋文案分段再塞進去會撞 400 行
守門線（`tests/test_ui_structure.py`）；貼圖清單再拆一支 `edit_overlay_panel.py`，兩支都在
350 行內。這裡只做「畫面 ↔ core 存檔層入口」的翻譯：

- 文案／分段／評論圖一律走 `core.clip_edit_ops`（讀檔→改→原子寫回），UI 不碰檔案；
- 文案編輯器是 `web/components/rich_text.js`（掛載點、狀態列與 data 組裝在 `edit_rte_panel`）：
  打字停止約 0.3 秒自動 POST `/api/edit/text` 寫回該段，樣式改動 POST `/api/edit/style`，
  左側監視器只重抓圖層；「保存文案」另外走 `clip_edit_ops.set_clip_text`（內容取自編輯器）；
- 局部刷新：文案存完只做兩件事——本模組的 `@ui.refreshable` 就地重畫，再用
  `chugenRefreshPreview()` 重拉當前 (section, idx) 的 `/api/player/payload`，只換
  text／overlays／board／still 四層（`web/components/player.js`，保留播放進度、不重載
  視頻流）。底部時間軸 DOM 在 `edit.py` 的 `panels` refreshable 之外，這裡不呼叫
  `panels.refresh()`；只有拆段／刪段真的改了「段」結構時，才用傳進來的 `refresh` 走一次，
  讓時間軸與狀態條跟上。
- 素材庫 tab 已接通（T11～T14）：貼圖圖層在 `edit_overlay_panel`；存檔曲目／過渡影片／
  B30 模版卡／舊卡由 `edit_insert_panel` 派發、表單在 `edit_insert_forms`。
"""
from __future__ import annotations

from nicegui import ui

from core import clip_edit_ops, paths
from core.contracts import CoreError, NotReady
from ui_nicegui import status, widgets
from ui_nicegui.pages import edit_rte_panel


# ---------------------------------------------------------------- 檢查器外框
def inspector_card(session, state: dict, item: dict | None, clip_id: str, refresh) -> None:
    """右檢查器：三個 tab 留在原位；文案／分段／評論圖、樣式、素材庫（貼圖＋新增片段）都接通。"""
    with widgets.card(padding="px-3 py-2"):
        if item is None or not clip_id:
            # 主軌 0 段也要留「素材库」：否則第一段永遠插不進來（T11～T14 的死路）。
            ui.label("主軌目前沒有選中片段；可在「素材库」插入第一段。").classes(
                "text-xs wb-muted")
        with ui.tabs().classes("w-full") as tabs:
            tab_comment = ui.tab("评论 & 贴图")
            tab_style = ui.tab("样式")
            tab_media = ui.tab("素材库")
        with ui.tab_panels(tabs, value=tab_comment).classes("w-full"):
            with ui.tab_panel(tab_comment):
                if item is None or not clip_id:
                    _no_clip_hint("文案／分段／評論圖")
                else:
                    _comment_tab(session, state, clip_id, refresh)
            with ui.tab_panel(tab_style):
                if item is None or not clip_id:
                    _no_clip_hint("樣式")
                else:
                    _style_tab(session, state)
            with ui.tab_panel(tab_media):
                _media_tab(session, state, clip_id, refresh)


def _no_clip_hint(what: str) -> None:
    """未選中片段時的非破壞性提示（不建表單、不讀檔）。"""
    ui.label(f"{what}要先在主軌選定或新增一段片段。").classes("text-xs wb-muted")


# ---------------------------------------------------------------- 文案／分段
def _comment_tab(session, state: dict, clip_id: str, refresh) -> None:
    media = {"image": None}  # 生成的評論圖：{url,name,width,height,path}

    @ui.refreshable
    def show() -> None:
        """只有評論圖預覽這一塊：生成後單獨重畫，不重建編輯器（免得吞掉未保存的輸入）。"""
        _comment_image_block(media)

    @ui.refreshable
    def body() -> None:
        detail = _load_detail(session, state, clip_id)
        if detail is None:
            return
        segs = list(detail.get("text_segments") or [])
        if not segs:
            ui.label("這一段沒有可編輯的文案分段（請回時間軸確認片段）。").classes("text-xs wb-muted")
            return
        seg_idx = _seg_index(state, len(segs))
        if len(segs) > 1:
            with ui.row().classes("w-full items-center gap-2"):
                options = {i: f"段{i + 1}｜{s['start']}–{s['end']}s"
                           for i, s in enumerate(segs)}
                pick = ui.select(options, value=seg_idx, label="文字分段").props(
                    "dense options-dense").classes("flex-1")
                pick.on_value_change(_pick_segment(state, body))
        ui.label(_editor_label(state)).classes("text-xs wb-muted")
        edit_rte_panel.mount_host()
        with ui.row().classes("gap-2 flex-wrap items-center"):
            ui.button("保存文案", on_click=_save_text(session, state, clip_id)).props(
                "dense no-caps")
            ui.button("拆段", on_click=_split_segment(session, state, clip_id, refresh)
                      ).props("dense flat no-caps")
            remove = ui.button("刪段", on_click=_delete_segment(session, state, clip_id, refresh)
                               ).props("dense flat no-caps")
            if len(segs) <= 1:
                remove.disable()
            ui.button("生成評論圖", on_click=_render_comment_image(session, state, clip_id, media, show)
                      ).props("dense outline no-caps")
        ui.label("打字停止後自動寫回這一段的文案；標題、顏色、底色、粗斜底刪、引用／列表與對齊"
                 "皆直接寫入文案並即時合成到左側監視器。").classes(
            "text-[11px] wb-muted")
        ui.label("拆段／刪段／生成評論圖都以「已保存」的文案為準；「保存文案」會先取編輯器"
                 "目前的內容再寫檔。").classes("text-[11px] wb-muted")
        show()
        for index, seg in enumerate(segs):
            edit_rte_panel.seg_line(index, seg)
        edit_rte_panel.attach(dict(session.paths() or {}), state["section"], clip_id,
                              seg_idx, segs[seg_idx])

    body()


def _editor_label(state: dict) -> str:
    return ("評論／字幕文本（左側監視器即時合成）" if state["section"] == "main"
            else "介紹頁文本（支援 [静音] [无底图]）")


def _pick_segment(state: dict, body):
    def on_pick(event) -> None:
        try:
            state["text_seg"] = max(0, int(event.value or 0))
        except (TypeError, ValueError):
            state["text_seg"] = 0
        body.refresh()
    return on_pick


def _save_text(session, state: dict, clip_id: str):
    async def on_save() -> None:
        text = await ui.run_javascript(edit_rte_panel.GET_VALUE_JS)
        if text is None:
            edit_rte_panel.set_status("保存失敗：編輯器還沒掛好，請稍後再按一次", bad=True)
            return
        result = await widgets.run_task(
            session, "保存文案", clip_edit_ops.set_clip_text,
            dict(session.paths() or {}), state["section"], clip_id,
            str(text), seg_idx=state.get("text_seg", 0))
        if not result["ok"]:
            edit_rte_panel.set_status(f"保存失敗：{result.get('error') or '未知錯誤'}", bad=True)
            return
        edit_rte_panel.mark_saved(str(text))
        if not widgets.notify_safe("文案已保存", type="positive"):
            return
        _refresh_preview()
    return on_save


def _split_segment(session, state: dict, clip_id: str, refresh):
    async def on_split() -> None:
        result = await widgets.run_task(
            session, "拆段", clip_edit_ops.split_text_segment,
            dict(session.paths() or {}), state["section"], clip_id,
            state.get("text_seg", 0))
        if not result["ok"] or not widgets.notify_safe("已拆成兩段", type="positive"):
            return
        _apply_seg_result(state, result["result"])
        status.forget(session)
        await refresh()
    return on_split


def _delete_segment(session, state: dict, clip_id: str, refresh):
    async def on_delete() -> None:
        result = await widgets.run_task(
            session, "刪段", clip_edit_ops.delete_text_segment,
            dict(session.paths() or {}), state["section"], clip_id,
            state.get("text_seg", 0))
        if not result["ok"] or not widgets.notify_safe("已刪除該段", type="positive"):
            return
        _apply_seg_result(state, result["result"])
        status.forget(session)
        await refresh()
    return on_delete


def _render_comment_image(session, state: dict, clip_id: str, media: dict, show):
    async def on_render() -> None:
        result = await widgets.run_task(
            session, "生成評論圖", clip_edit_ops.render_clip_comment_image,
            dict(session.paths() or {}), state["section"], clip_id,
            seg_idx=state.get("text_seg", 0))
        if not result["ok"]:
            return
        info = dict(result["result"] or {})
        media["image"] = {
            "url": session.media_url(str(info.get("path") or "")),
            "name": _file_name(info.get("path")),
            "width": int(info.get("width") or 0),
            "height": int(info.get("height") or 0),
            "path": str(info.get("path") or ""),
        }
        widgets.notify_safe(
            f"評論圖已生成：{media['image']['width']}×{media['image']['height']} px",
            type="positive")
        show.refresh()
    return on_render


def _comment_image_block(media: dict) -> None:
    info = media.get("image")
    if not info:
        ui.label("尚未生成評論圖（生成後在這裡預覽，檔案落在存檔 image_dir/text/）。").classes(
            "text-[11px] wb-muted")
        return
    if info["url"]:
        ui.image(info["url"]).classes("rounded").style("max-height:24vh;object-fit:contain")
        ui.label(f"{info['name']}｜{info['width']}×{info['height']} px").classes(
            "text-[11px] wb-muted break-all")
    else:
        ui.label(f"已生成 {info['name']}（{info['width']}×{info['height']} px），"
                 f"但檔案不在 /media 白名單內：{info['path']}").classes(
            "text-[11px] text-amber-300 break-all")


# ---------------------------------------------------------------- 樣式（T2-2：文本渲染參數）
def _style_tab(session, state: dict) -> None:
    """文本渲染參數表單在 `edit_style_panel`（這裡只留入口，避免本檔逼近 400 行）。"""
    from ui_nicegui.pages import edit_style_panel
    edit_style_panel.style_tab(session, state)


def _media_tab(session, state: dict, clip_id: str, refresh) -> None:
    """貼圖清單在 `edit_overlay_panel`，新增片段表單在 `edit_insert_panel`；這裡只留入口。"""
    from ui_nicegui.pages import edit_overlay_panel
    edit_overlay_panel.media_tab(session, state, clip_id, refresh)


# ---------------------------------------------------------------- 共用（貼圖面板也用）
def _load_detail(session, state: dict, clip_id: str):
    """讀單段快照（core 一次小 JSON 讀；與頁面建構期 `session.payload()` 同一口徑）。"""
    if not clip_id:
        return None
    try:
        return clip_edit_ops.get_clip_detail(
            dict(session.paths() or {}), state["section"], clip_id)
    except (NotReady, CoreError) as exc:
        widgets.notify_exception(exc)
        return None


def _seg_index(state: dict, count: int) -> int:
    try:
        index = int(state.get("text_seg") or 0)
    except (TypeError, ValueError):
        index = 0
    index = max(0, min(index, max(0, count - 1)))
    state["text_seg"] = index
    return index


def _apply_seg_result(state: dict, result) -> None:
    """拆段／刪段回傳的新選中分段索引寫回 state（下一次刷新就選在它上面）。"""
    try:
        state["text_seg"] = max(0, int((result or {}).get("seg_idx") or 0))
    except (TypeError, ValueError):
        state["text_seg"] = 0


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _refresh_preview() -> None:
    """重拉當前段的播放器 payload，只換圖層（時間軸 DOM 與元素樹都不動）。

    `chugenRefreshPreview` 由 `web/components/player.js` 定義；它記著目前 (section, idx)，
    所以這裡不必傳參。播放中的 `<video>` 不會被重載，位置與緩衝都留著。
    """
    ui.run_javascript("window.chugenRefreshPreview && window.chugenRefreshPreview();")


def _file_name(raw) -> str:
    text = str(raw or "").replace("\\", "/")
    return text.rsplit("/", 1)[-1] or "—"


__all__ = ["inspector_card"]
