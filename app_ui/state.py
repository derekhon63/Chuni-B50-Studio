"""媒體 URL 組裝（給 /media 路由用）。

這一層只做「絕對路徑 → 可餵給 <video>/<img> 的相對 URL」；白名單根與路徑解析都在
core（`core.media`）。原本的 `UiState` 已刪掉：目前存檔的唯一狀態是
`app_ui.edit_api.EditSession`，多留一套只會讓兩個 root 語義分岔。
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
            return os.path.relpath(os.path.abspath(abs_path),
                                   os.path.abspath(root)).replace(os.sep, "/")
    return ""


def media_url(abs_path: str, token: str) -> str:
    """組出可直接餵給 <video>/<img> 的 URL；路徑不在白名單內回空字串。"""
    rel = media_rel_path(abs_path)
    if not rel:
        return ""
    return f"{MEDIA_ROUTE}?t={urllib.parse.quote(token)}&p={urllib.parse.quote(rel)}"


__all__ = ["MEDIA_ROUTE", "media_rel_path", "media_url"]
