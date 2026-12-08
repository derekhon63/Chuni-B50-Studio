"""共用版面：頁首、左側導覽、內容區；五頁都包一次 `with nav.frame(...)`。

這一層只做排版與連結，不碰資料：導覽是固定的五步（① 存檔 → ⑤ 設定），
目前存檔顯示在頁首，要換存檔一律去 ①（切換存檔只留一個入口，見 core/save_index 檔頭）。
"""
from __future__ import annotations

from contextlib import contextmanager

from nicegui import ui

from app_ui import widgets

STEPS = (
    ("①", "存檔", "/save"),
    ("②", "準備", "/prepare"),
    ("③", "剪輯", "/edit"),
    ("④", "匯出", "/export"),
    ("⑤", "設定", "/settings"),
)

STYLE = """
body { background:#0f1115; color:#e5e7eb; }
.nicegui-content { padding:0; }
.q-btn { text-transform:none; }   /* Quasar 預設把按鈕文字轉大寫，這裡要原樣（存檔名有大小寫） */
.chugen-card { background:#161a22; border:1px solid #263041; border-radius:10px; }
.chugen-muted { color:#94a3b8; }
a.chugen-step { display:block; width:100%; text-decoration:none; color:#cbd5e1;
                padding:6px 10px; border-radius:6px; }
a.chugen-step:hover { background:#1e293b; }
a.chugen-step.active { background:#1d4ed8; color:#fff; }
"""


@contextmanager
def frame(title: str, *, session=None, active: str = ""):
    """頁面外殼：頁首（標題＋目前存檔）、左側五步導覽、內容區（yield 給頁面填）。"""
    ui.add_head_html(f"<style>{STYLE}</style>")
    with ui.header().classes("items-center gap-3 px-4 py-2").style("background:#161a22"):
        ui.label("chu-gen-v2").classes("text-xs chugen-muted")
        ui.label(title).classes("text-base font-bold")
        ui.space()
        if session is not None:
            save_link = ui.link(widgets.save_text(session), "/save").classes(
                "text-xs chugen-muted")
            last_text = {"value": widgets.save_text(session)}

            def refresh_save_link() -> None:
                text = widgets.save_text(session)
                if text != last_text["value"]:
                    last_text["value"] = text
                    save_link.set_text(text)

            ui.timer(1.0, refresh_save_link)
    with ui.left_drawer(fixed=True, bordered=True).style("background:#12151c"):
        with ui.column().classes("w-full gap-1 p-2"):
            for number, label, path in STEPS:
                classe = "chugen-step active" if path == active else "chugen-step"
                ui.link(f"{number} {label}", path).classes(classe)
    with ui.column().classes("w-full max-w-[1500px] mx-auto gap-3 p-4"):
        yield


__all__ = ["STEPS", "frame"]
