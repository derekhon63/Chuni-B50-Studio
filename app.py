"""chu-gen-v2 UI 入口（NiceGUI 工作台）。只做組裝：路由、API、頁面註冊。

業務邏輯在 `core/`（不准 import UI 框架）；`ui_nicegui/` 只負責版面與事件。
先用瀏覽器模式；P6 才切 `ui.run(native=True)`。

啟動：
    .venv\\Scripts\\python.exe app.py
    # 開 http://127.0.0.1:8080/save
"""
from __future__ import annotations

import os
import sys


def _force_utf8_stdio() -> None:
    """Windows 非 start.bat 啟動時主控台可能是 cp950；安全改 UTF-8，缺 reconfigure 就略過。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


_force_utf8_stdio()

from nicegui import app, ui

from core import paths as core_paths
from core import save_index
from core.media import new_token
from ui_nicegui.api_edit import build_edit_router
from ui_nicegui.api_media import build_media_router
from ui_nicegui.api_preview import build_preview_router
from ui_nicegui.api_theme import build_theme_router
from ui_nicegui.session import WorkbenchSession

TOKEN = new_token()
# 存檔根要用絕對路徑：伺服器的 cwd 是專案根，而資料根可能在別處（過渡期指向舊倉庫或 _data）。
SAVE_ROOT = os.path.join(core_paths.DATA_ROOT, "b30_datas")
SESSION = WorkbenchSession(root=SAVE_ROOT, token=TOKEN)

# 開場先選一份存檔（上次用的 → 最新一份），否則各頁會一直顯示「尚未選擇存檔」。
_latest = save_index.load_last_save(root=SAVE_ROOT) or {}
_entry = None
if _latest.get("username") and _latest.get("save_id"):
    _entry = save_index.entry_for(_latest["username"], _latest["save_id"], root=SAVE_ROOT)
if _entry is None:
    _entry = save_index.latest_entry(root=SAVE_ROOT)
if _entry:
    SESSION.select_save(_entry["username"], _entry["save_id"])

# 先註冊 API 再註冊頁面；NiceGUI 的 app 本身就是 FastAPI 實例。
app.include_router(build_media_router(TOKEN))
app.include_router(build_edit_router(SESSION))
app.include_router(build_preview_router(SESSION, SESSION.media_url))
# 成績板預覽圖（樣式編輯器用；失敗一律回 JSON 錯誤碼，不吐裸 500）。
app.include_router(build_theme_router(SESSION))

from ui_nicegui.pages import edit as page_edit  # noqa: E402
from ui_nicegui.pages import export as page_export  # noqa: E402
from ui_nicegui.pages import prepare as page_prepare  # noqa: E402
from ui_nicegui.pages import save as page_save  # noqa: E402
from ui_nicegui.pages import settings as page_settings  # noqa: E402

page_save.register(SESSION)
page_prepare.register(SESSION)
page_edit.register(SESSION)
page_export.register(SESSION)
page_settings.register(SESSION)


@ui.page("/")
def home():
    """首頁直達 ① 存檔（流程起點；切換存檔只在那頁）。"""
    ui.navigate.to("/save")


if __name__ in {"__main__", "__mp_main__"}:
    from pathlib import Path

    ui.run(
        title="Chuni B50 Studio",
        favicon=Path(core_paths.resolve_app_path("assets/images/favicon.svg")),
        host=os.environ.get("CHUGEN_HOST", "127.0.0.1"),
        port=int(os.environ.get("CHUGEN_PORT", "8080")),
        show=os.environ.get("CHUGEN_SHOW", "0") == "1",
        dark=None,
        reload=False,
        native=False,
    )
