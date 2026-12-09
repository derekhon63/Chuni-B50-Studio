"""③ 剪輯右側檢查器：文案／分段／評論圖＋「素材庫」入口（貼圖明細在 `edit_overlay_panel`）。

從 `edit_panels.py` 拆出來的理由：那支已 361 行，貼圖圖層＋文案分段再塞進去會撞 400 行
守門線（`tests/test_ui_structure.py`）；貼圖清單再拆一支 `edit_overlay_panel.py`，兩支都在
350 行內。這裡只做「畫面 ↔ core 存檔層入口」的翻譯：

- 文案／分段／評論圖一律走 `core.clip_edit_ops`（讀檔→改→原子寫回），UI 不碰檔案；
- 快捷插入只吐 `core.text_render._parse_inline_markdown` 真正認識的內聯標記
  （`**粗體**`、`*斜體*`、`~~刪除線~~`、`<color:#f00>…</color>`、`<size:64>…</size>`、
  `[center]` 行前綴）。**不是 HTML**：`<b>`／`<div>`／`<span>` 那種標籤會被渲染器
  當純文字畫進成片，所以這裡一個都不吐；
- 局部刷新：文案存完只做兩件事——本模組的 `@ui.refreshable` 就地重畫，再用
  `chugenRefreshPreview()` 重抓左側 Program 預覽幀（`/api/preview/frame`）。底部時間軸 DOM
  在 `edit.py` 的 `panels` refreshable 之外，這裡不呼叫 `panels.refresh()`；只有拆段／刪段
  真的改了「段」結構時，才用傳進來的 `refresh` 走一次，讓時間軸與狀態條跟上。
- 仍是 TODO 的（樣式參數、素材庫底部的存檔曲目／過渡／B30 模版／舊卡）原樣留佔位。
"""
from __future__ import annotations

import re

from nicegui import ui

from core import clip_edit_ops, paths
from core.contracts import CoreError, NotReady
from ui_nicegui import status, widgets

# 只在客戶端跑：把左側 Program 預覽幀的 `_` 換成新時間戳重抓一次，不動 NiceGUI 元素樹。
PREVIEW_JS = """
window.chugenRefreshPreview = function () {
  document.querySelectorAll('img[src*="/api/preview/frame"]').forEach(function (img) {
    var url = new URL(img.src, location.origin);
    url.searchParams.set('_', String(Date.now()));
    img.src = url.toString();
  });
};
"""

# 只放渲染器認得的語法（見 core/text_render.py 的 _parse_inline_markdown）。
MARK_SNIPPETS = (
    ("加粗", "**粗體**"),
    ("斜體", "*斜體*"),
    ("刪除線", "~~刪除線~~"),
    ("變色", "<color:#ff6b6b>紅字</color>"),
    ("字號", "<size:64>大字</size>"),
)


# ---------------------------------------------------------------- 檢查器外框
def inspector_card(session, state: dict, item: dict | None, clip_id: str, refresh) -> None:
    """右檢查器：三個 tab 留在原位；只有「评论 & 贴图」「素材库」的貼圖部分接通。"""
    with widgets.card(padding="px-3 py-2"):
        ui.run_javascript(PREVIEW_JS)
        if item is None or not clip_id:
            ui.label("請先選定或添加片段。").classes("text-xs wb-muted")
            return
        with ui.tabs().classes("w-full") as tabs:
            tab_comment = ui.tab("评论 & 贴图")
            tab_style = ui.tab("样式")
            tab_media = ui.tab("素材库")
        with ui.tab_panels(tabs, value=tab_comment).classes("w-full"):
            with ui.tab_panel(tab_comment):
                _comment_tab(session, state, clip_id, refresh)
            with ui.tab_panel(tab_style):
                _style_tab(item)
            with ui.tab_panel(tab_media):
                _media_tab(session, state, clip_id)


# ---------------------------------------------------------------- 文案／分段
def _comment_tab(session, state: dict, clip_id: str, refresh) -> None:
    media = {"image": None}  # 生成的評論圖：{url,name,width,height,path}

    @ui.refreshable
    def show() -> None:
        """只有評論圖預覽這一塊：生成後單獨重畫，不重建 textarea（免得吞掉未保存的輸入）。"""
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
        label = ("評論／字幕文本（左側監視器即時合成）" if state["section"] == "main"
                 else "介紹頁文本（支援 [静音] [无底图]）")
        area = ui.textarea(label, value=str(segs[seg_idx].get("text") or "")).props(
            "outlined rows=6").classes("w-full")
        with ui.row().classes("gap-1 flex-wrap"):
            for name, snippet in MARK_SNIPPETS:
                ui.button(name, on_click=_append_snippet(area, snippet)).props(
                    "dense flat no-caps").classes("text-xs")
            ui.button("置中", on_click=_center_text(area)).props(
                "dense flat no-caps").classes("text-xs")
        with ui.row().classes("gap-2 flex-wrap items-center"):
            ui.button("保存文案", on_click=_save_text(session, state, clip_id, area, body)
                      ).props("dense no-caps")
            ui.button("拆段", on_click=_split_segment(session, state, clip_id, refresh)
                      ).props("dense flat no-caps")
            remove = ui.button("刪段", on_click=_delete_segment(session, state, clip_id, refresh)
                               ).props("dense flat no-caps")
            if len(segs) <= 1:
                remove.disable()
            ui.button("生成評論圖", on_click=_render_comment_image(session, state, clip_id, media, show)
                      ).props("dense outline no-caps")
        ui.label("文案只在你按「保存文案」時寫檔（不是每敲一個字寫一次）；切換分段會重新載入"
                 "該段已保存的文案；拆段／刪段／生成評論圖都以「已保存」的文案為準。").classes(
            "text-[11px] wb-muted")
        show()
        for index, seg in enumerate(segs):
            ui.label(f"段{index + 1}：{seg['start']}–{seg['end']}s｜{_text_preview(seg['text'])}"
                     ).classes("text-[11px] wb-muted")

    body()


def _pick_segment(state: dict, body):
    def on_pick(event) -> None:
        try:
            state["text_seg"] = max(0, int(event.value or 0))
        except (TypeError, ValueError):
            state["text_seg"] = 0
        body.refresh()
    return on_pick


def _append_snippet(area, snippet: str):
    def on_insert() -> None:
        area.value = f"{str(area.value or '')}{snippet}"
    return on_insert


# 渲染器的對齊是「逐行行首前綴」：core/text_render.py 用
# `re.match(r'^\[(left|center|right)\]\s*', raw_para)` 逐行剝前綴，剝完那行為空就直接記一條
# 「空的置中行」再 continue。所以早期寫成 `[center]\n正文` 只會多一個空行，正文完全不置中。
_ALIGN_PREFIX_RE = re.compile(r"^\s*\[(left|center|right)\]\s*", re.IGNORECASE)


def _center_lines(text) -> str:
    """把每行非空文字改寫成 `[center] ...`（行首前綴、不換行）。

    逐行加而不是整段加：對齊是逐行的屬性，只給第一行加前綴，後面幾行仍按預設對齊。
    行首已有的 `[left]`／`[right]`／`[center]` 一律換成 `[center]`，避免疊成兩層前綴。
    """
    lines = []
    for line in str(text or "").splitlines():
        if not line.strip():
            lines.append(line)
            continue
        lines.append("[center] " + _ALIGN_PREFIX_RE.sub("", line).lstrip())
    return "\n".join(lines)


def _center_text(area):
    def on_center() -> None:
        area.value = _center_lines(area.value)
    return on_center


def _save_text(session, state: dict, clip_id: str, area, body):
    async def on_save() -> None:
        result = await widgets.run_task(
            session, "保存文案", clip_edit_ops.set_clip_text,
            dict(session.paths() or {}), state["section"], clip_id,
            str(area.value or ""), seg_idx=state.get("text_seg", 0))
        if not result["ok"] or not widgets.notify_safe("文案已保存", type="positive"):
            return
        body.refresh()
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


# ---------------------------------------------------------------- 樣式（T2-2 前保留佔位）
def _style_tab(item: dict | None) -> None:
    if item is None:
        ui.label("請先選定或添加片段。").classes("text-xs wb-muted")
        return
    ui.label("文本渲染參數（全片）").classes("text-xs wb-muted")
    with ui.row().classes("w-full gap-2"):
        ui.select({}, label="字體").props("dense").classes("flex-1").disable()
        ui.number("字體大小", value=None).classes("w-28").disable()
    with ui.row().classes("w-full gap-2"):
        ui.checkbox("啟用描邊", value=False).disable()
        ui.number("線寬", value=None).classes("w-24").disable()
    with ui.row().classes("w-full gap-2"):
        ui.select({}, label="水平對齊").classes("flex-1").props("dense").disable()
        ui.select({}, label="垂直對齊").classes("flex-1").props("dense").disable()
    widgets.todo_placeholder("保存文本渲染參數", "core 缺 customization／樣式寫入入口")


def _media_tab(session, state: dict, clip_id: str) -> None:
    """貼圖清單在 `edit_overlay_panel`（這裡只留入口，避免兩支都逼近 350 行）。"""
    from ui_nicegui.pages import edit_overlay_panel
    edit_overlay_panel.media_tab(session, state, clip_id)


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
    """只重抓左側 Program 預覽幀（時間軸 DOM 與元素樹都不動）。"""
    ui.run_javascript("window.chugenRefreshPreview && window.chugenRefreshPreview();")


def _file_name(raw) -> str:
    text = str(raw or "").replace("\\", "/")
    return text.rsplit("/", 1)[-1] or "—"


def _text_preview(text) -> str:
    clean = " ".join(str(text or "").split())
    return clean[:40] or "（空）"


__all__ = ["inspector_card"]
