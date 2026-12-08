"""chu-gen-v2 UI 入口（NiceGUI）。只做組裝：路由、API、頁面註冊。

業務邏輯在 core/（不准 import UI 框架）；這一層負責版面與事件。
先用瀏覽器模式（交接檔 D1），P6 才切 `ui.run(native=True)`。

啟動：
    .venv\\Scripts\\python.exe app.py
    # 開 http://127.0.0.1:8080
"""
from __future__ import annotations

import os

from nicegui import app, ui

from app_ui.edit_api import EditSession, build_edit_router
from app_ui.media_route import build_media_router
from app_ui.preview_api import build_preview_router
from app_ui.runners import InlineRunner
from app_ui.state import media_url
from core import paths as core_paths
from core.media import new_token

TOKEN = new_token()
# 存檔根要用絕對路徑：伺服器的 cwd 是專案根，而資料根可能在別處（過渡期指向舊倉庫或 _data）。
SAVE_ROOT = os.path.join(core_paths.DATA_ROOT, "b30_datas")
SESSION = EditSession(root=SAVE_ROOT)
# 開場先選一份存檔（上次用的 → 最新一份），否則 /api/edit/state 會一直回「尚未選擇存檔」。
from core import save_index as _save_index  # noqa: E402

_latest = _save_index.load_last_save(root=SAVE_ROOT) or {}
_entry = None
if _latest.get("username") and _latest.get("save_id"):
    _entry = _save_index.entry_for(_latest["username"], _latest["save_id"], root=SAVE_ROOT)
if _entry is None:
    _entry = _save_index.latest_entry(root=SAVE_ROOT)
if _entry:
    SESSION.select_save(_entry["username"], _entry["save_id"])
RUNNER = InlineRunner()


def media_url_for(abs_path: str) -> str:
    """把檔案路徑換成 /media URL（token 只在進程內，不外流）。"""
    return media_url(abs_path, TOKEN)


# 先註冊 API 再註冊頁面；NiceGUI 的 app 本身就是 FastAPI 實例。
app.include_router(build_media_router(TOKEN))
app.include_router(build_edit_router(SESSION))
app.include_router(build_preview_router(SESSION, media_url_for))

from app_ui.pages import settings as settings_page  # noqa: E402
from app_ui.pages import step1_save, step2_prepare, step3_edit, step4_export  # noqa: E402

step1_save.register(SESSION, RUNNER)
step2_prepare.register(SESSION, RUNNER)
step3_edit.register(SESSION, RUNNER, media_url_for)
step4_export.register(SESSION, RUNNER)
settings_page.register(SESSION, RUNNER)


@ui.page("/")
def home():
    """首頁直達 ① 存檔（流程起點；切換存檔只在那頁）。"""
    ui.navigate.to("/save")


if __name__ in {"__main__", "__mp_main__"}:
    ui.run(
        title="chu-gen-v2",
        host=os.environ.get("CHUGEN_HOST", "127.0.0.1"),
        port=int(os.environ.get("CHUGEN_PORT", "8080")),
        show=os.environ.get("CHUGEN_SHOW", "0") == "1",
        dark=True,
        reload=False,
        native=False,
    )
