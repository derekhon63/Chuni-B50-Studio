"""UI 輕狀態與媒體 URL 組裝。

這一層只放「目前選了什麼」這種重啟就忘的狀態；業務資料（存檔、video_configs）一律走
core 的檔案事實。不要在這裡存 st.session_state 那類跨頁共享的業務資料（交接檔 D6-3）。
"""
from __future__ import annotations

import os
import urllib.parse

from core import paths as core_paths

MEDIA_ROUTE = "/media"


def media_rel_path(abs_path: str) -> str:
    """把絕對路徑換成 /media 路由用的相對路徑；不在白名單根底下就回空字串。"""
    if not abs_path:
        return ""
    target = os.path.normcase(os.path.abspath(abs_path))
    for root in (core_paths.DATA_ROOT, core_paths.APP_ROOT):
        root_norm = os.path.normcase(os.path.abspath(root))
        if target == root_norm:
            continue
        if target.startswith(root_norm + os.sep):
            return os.path.relpath(os.path.abspath(abs_path), os.path.abspath(root)).replace(os.sep, "/")
    return ""


def media_url(abs_path: str, token: str) -> str:
    """組出可直接餵給 <video>/<img> 的 URL；路徑不在白名單內回空字串。"""
    rel = media_rel_path(abs_path)
    if not rel:
        return ""
    return f"{MEDIA_ROUTE}?t={urllib.parse.quote(token)}&p={urllib.parse.quote(rel)}"


class UiState:
    """頁面層的輕狀態：目前存檔、時間軸選取。重啟就忘（單一使用者本機工具）。"""

    def __init__(self) -> None:
        self.username: str | None = None
        self.save_id: str | None = None
        self.section: str = "main"
        self.idx: int = 0

    def entry(self) -> dict | None:
        if not (self.username and self.save_id):
            return None
        from core import save_index

        return save_index.entry_for(self.username, self.save_id)

    def select(self, entry: dict) -> None:
        self.username = entry["username"]
        self.save_id = entry["save_id"]
        from core import save_index

        save_index.remember_last_save(self.username, self.save_id)

    def restore(self) -> dict | None:
        """開頁時恢復上次存檔；沒有紀錄就用最新一份。"""
        from core import save_index

        last = save_index.load_last_save()
        entry = None
        if last.get("username") and last.get("save_id"):
            entry = save_index.entry_for(last["username"], last["save_id"])
        if entry is None:
            entry = save_index.latest_entry()
        if entry:
            self.username = entry["username"]
            self.save_id = entry["save_id"]
        return entry
