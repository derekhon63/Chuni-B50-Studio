"""前端靜態資產（`web/components/`）的讀取入口。

為什麼要有這一層：`app_ui/` 不准直接檔案 I/O（2026-12-09 紅線），但時間軸頁要把
`timeline.css`／`timeline.js` 的內容注入頁面。與其在 UI 裡 `Path.read_text()`，
不如把「讀哪個檔、允不允許」收在 core，UI 只拿字串。

安全邊界：只接受資產目錄底下的單層檔名與 `.css`／`.js`／`.html` 三種副檔名，
所以不會被 `../` 之類的名字帶出資產目錄。找不到檔回 `CoreError`，不折返回空字串
（空字串注入頁面會變成「元件悄悄不掛載」，比報錯難查）。
"""
from __future__ import annotations

import os

from core.contracts import CoreError
from core.paths import resolve_app_path

ASSET_DIR = "web/components"
ALLOWED_SUFFIXES = (".css", ".js", ".html")


def assets_dir() -> str:
    """資產目錄的絕對路徑（錨在 APP_ROOT，不依賴 cwd）。"""
    return resolve_app_path(ASSET_DIR)


def asset_path(name: str) -> str:
    """把資產名換成絕對路徑；名字不合法就丟 `CoreError("asset_invalid")`。"""
    raw = str(name or "").strip()
    if not raw or raw in (".", "..") or "/" in raw or "\\" in raw:
        raise CoreError("asset_invalid", f"資產名稱不合法：{name!r}")
    if os.path.splitext(raw)[1].lower() not in ALLOWED_SUFFIXES:
        raise CoreError(
            "asset_invalid",
            f"只接受 {'／'.join(ALLOWED_SUFFIXES)} 資產（收到 {raw}）",
        )
    directory = os.path.abspath(assets_dir())
    target = os.path.abspath(os.path.join(directory, raw))
    if os.path.dirname(target) != directory:
        raise CoreError("asset_invalid", f"資產路徑跳脫：{name!r}")
    return target


def read_asset(name: str) -> str:
    """讀一個前端資產的文字內容；讀不到丟 `CoreError("asset_missing")`。"""
    path = asset_path(name)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        raise CoreError("asset_missing", f"讀不到前端資產 {name}：{exc}") from exc


def list_assets() -> list[str]:
    """目前有哪些前端資產（給自檢與測試用；目錄不存在回空清單）。"""
    try:
        names = sorted(os.listdir(assets_dir()))
    except OSError:
        return []
    return [name for name in names
            if os.path.splitext(name)[1].lower() in ALLOWED_SUFFIXES]


__all__ = ["ASSET_DIR", "ALLOWED_SUFFIXES", "assets_dir", "asset_path", "read_asset",
           "list_assets"]
