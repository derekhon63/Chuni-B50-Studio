"""③ 剪輯「文案」區的富文本編輯器外殼：掛載點、存檔狀態列、分段說明列與掛載資料。

為什麼獨立一支：`edit_inspector.py` 已 300 行上下，掛載點＋資料組裝再塞進去會逼近 400 行
守門線（`tests/test_ui_structure.py`）。這裡只做三件事：

1. 生出 `#rte-host`（`rich_text.js` 的掛載點）與 `#rte-status`（自動存檔狀態列）；
2. 把「這一段已保存的文案＋片段樣式＋字體清單」組成 `rich_text.js` 認得的 `data`；
3. 用 fire-and-forget 的 `ui.run_javascript` 呼叫 `edit.py` 的 `window.chugenRteAttach`。

紅線：
- `#rte-host` 只在 `_comment_tab` 的 `body()`（切換片段／分段才 refresh）裡重建；打字期間只有
  `rich_text.js` 送 fetch，不重建編輯器、不整頁重畫、不重載 `<video>`。
- UI 不碰檔案：字體清單問 `core.settings_ops.available_fonts()`，樣式問 `read_customization`
  ＋ `text_render_params`；存檔還沒套模板（沒有 customization.json）就退回空的 fonts／style，
  頁面照常可用，不丟錯擋住整個編輯器。
"""
from __future__ import annotations

import html
import json
import re

from nicegui import ui

from core import settings_ops
from core.contracts import CoreError, NotReady
from ui_nicegui import i18n

# `data.style` 的鍵（底線式，`web/components/rich_text.js` 的 applyData 認這組）。
# core 目前只有 font_name／font_size／stroke_enable／stroke_width／horizontal_align 的寫入
# 入口（見 `ui_nicegui/api_edit.py` 的 STYLE_KEY_MAP）；顏色／描邊色／行距照樣送，由
# `/api/edit/style` 回在 `ignored`，狀態列會一併顯示，不假裝寫進去了。
STYLE_DEFAULTS = {"color": "#FFFFFF", "stroke_color": "#111827", "line_spacing": 8}

# 取編輯器目前內容（保留給未來的顯式保存入口）：沒掛好（或資產沒載到）回 null，Python 端
# 不得寫檔，免得把空字串寫進去把使用者的文案洗掉。
GET_VALUE_JS = """(function () {
  var host = document.getElementById('rte-host');
  if (!window.chugenRichText || !host || !host.__rteState) return null;
  return window.chugenRichText.getValue(host);
})()"""


# ---------------------------------------------------------------- 畫面小件
def mount_host(show_status: bool = False, lang=None) -> None:
    """掛載點；`show_status=True` 才多渲染存檔狀態列（預設不渲染，`#rte-status` 只在需要時存在）。"""
    host = ui.html('<div id="rte-host"></div>').classes("w-full")
    host.style("display:block;width:100%;max-width:100%")
    if not show_status:
        return
    status_el = ui.html('<div id="rte-status" class="text-[11px] wb-muted">%s</div>'
                        % html.escape(i18n.t("edit.rte.status_unsaved", lang))).classes(
        "w-full")
    status_el.style("display:block;width:100%")


def seg_line(index: int, seg: dict, lang=None) -> None:
    """分段說明列：帶 `id="rte-seg-N"`，打字時由 JS 直接改 textContent（不 refresh）。"""
    ui.html('<div id="rte-seg-%d" class="text-[11px] wb-muted">%s</div>'
            % (index, html.escape(seg_label(index, seg, lang))))


def seg_label(index: int, seg: dict, lang=None) -> str:
    return i18n.t("edit.rte.segment", lang, no=index + 1, prefix=seg_prefix(seg),
                  preview=_preview(seg.get("text"), lang))


def seg_prefix(seg: dict) -> str:
    """`0–3s` 這種時間範圍；JS 重畫說明列時要同一份字串。"""
    return f"{seg.get('start')}–{seg.get('end')}s"


# ---------------------------------------------------------------- 掛載
def attach(paths: dict, section: str, clip_id: str, seg_idx: int, seg: dict,
           lang=None) -> None:
    """把這一段的資料掛到 `#rte-host`（fire-and-forget；頁面建構期客戶端還沒連上，不能 await）。"""
    ctx = {
        "section": str(section or "main"),
        "clip_id": str(clip_id or ""),
        "seg_idx": int(seg_idx),
        "seg_no": int(seg_idx) + 1,
        "seg_prefix": seg_prefix(seg),
        "data": _data(paths, str(section or "main"), seg, lang),
    }
    ui.run_javascript(
        "window.chugenRteAttach && window.chugenRteAttach("
        "document.getElementById('rte-host'), %s);"
        % json.dumps(ctx, ensure_ascii=False))


def _data(paths: dict, section: str, seg: dict, lang=None) -> dict:
    fonts, style = _style_snapshot(paths, section)
    return {
        "text": str(seg.get("text") or ""),
        "sync": True,
        "minHeight": 280,
        "baseFontSize": 26,
        "maxHeightVh": 60,
        "debounceMs": 700,
        "fonts": fonts,
        "style": style,
        "placeholder": i18n.t("edit.text.placeholder", lang),
    }


def _style_snapshot(paths: dict, section: str) -> tuple[list, dict]:
    """字體清單＋目前片段的文本渲染參數；讀不到（模板還沒套／字體目錄不在）就回空。"""
    try:
        params = settings_ops.text_render_params(
            settings_ops.read_customization(paths), section=section)
        return list(settings_ops.available_fonts()), _rte_style(params)
    except (CoreError, NotReady, OSError):
        return [], {}


def _rte_style(params: dict) -> dict:
    """core 的 flat 參數（font／size／horizontal…）→ `rich_text.js` 的底線式樣式鍵。"""
    style = dict(STYLE_DEFAULTS)
    style.update({
        "font_name": str(params.get("font") or ""),
        "font_size": int(params.get("size") or 26),
        "stroke_enable": bool(params.get("stroke_enable")),
        "stroke_width": int(params.get("stroke_width") or 0),
        "horizontal_align": str(params.get("horizontal") or "left"),
    })
    return style


# ---------------------------------------------------------------- 狀態列（Python 端）
def set_status(text: str, *, bad: bool = False) -> None:
    """改狀態列文字（`window.chugenRteStatus` 由 `edit.py` 的 glue 定義）。"""
    ui.run_javascript(
        "window.chugenRteStatus && window.chugenRteStatus(%s, %s);"
        % (json.dumps(str(text), ensure_ascii=False), "true" if bad else "false"))


def mark_saved(text: str) -> None:
    """手動保存成功：狀態列寫時間＋段說明列就地換成新文字（兩者都不重新整理頁面）。"""
    ui.run_javascript(
        "window.chugenRteMarkSaved && window.chugenRteMarkSaved(%s);"
        % json.dumps(str(text), ensure_ascii=False))


# 段說明列的預覽規則：必須與 `edit.py` glue 的 preview() 逐條一致，否則同一行字在
# 「自動存檔前（Python 畫）」與「存檔後（JS 就地重畫）」會換格式。
_PREVIEW_TAG_RE = re.compile(r"<[^>]*>")
_PREVIEW_ALIGN_RE = re.compile(r"^\s*\[(left|center|right)\]\s*", re.IGNORECASE | re.MULTILINE)
_PREVIEW_LINE_RE = re.compile(r"^\s*(#{1,3}|>|[-*])\s+", re.MULTILINE)
_PREVIEW_MARK_RE = re.compile(r"[*~`]")


def _preview(text, lang=None) -> str:
    """剝掉渲染器語法再截 40 字（順序與 JS 相同：<…> → [對齊] → 行首 #/>/-/* → *~` → 壓空白）。"""
    plain = _PREVIEW_TAG_RE.sub("", str(text or ""))
    plain = _PREVIEW_ALIGN_RE.sub("", plain)
    plain = _PREVIEW_LINE_RE.sub("", plain)
    plain = _PREVIEW_MARK_RE.sub("", plain)
    plain = " ".join(plain.split())
    return plain[:40] or i18n.t("common.empty", lang)


__all__ = ["GET_VALUE_JS", "attach", "mark_saved", "mount_host", "seg_label", "seg_line",
           "seg_prefix", "set_status"]
