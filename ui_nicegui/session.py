"""工作台共用狀態：目前存檔、目前選取、活動記錄、媒體 URL。

這一層只放「UI 側的輕狀態」：
- 存檔查詢與錨點走 `core.save_index`；
- 時間軸資料走 `core.timeline_ops` / `core.timeline_payload`；
- 媒體 URL 只是把 core 給的絕對路徑包成 `/media?t=&p=` 查詢字串。

不讀寫檔案、不解析 JSON、不呼叫外部命令（紅線 1）；長任務一律經
`ui_nicegui.widgets.run_task` 的 `run.io_bound`，這一層不碰事件迴圈（紅線 2）。
"""
from __future__ import annotations

import os
import time
import urllib.parse

from core import settings_ops
from core.paths import APP_ROOT, DATA_ROOT, DEFAULT_SAVE_ROOT
from ui_nicegui import i18n

# 與 HTTP 轉接層共用同一個 Session 基底（存檔 + 選取 + payload），避免兩份狀態語義分岔。
from ui_nicegui.api_edit import EditSession

LOG_LIMIT = 240
MEDIA_ROUTE = "/media"


def _media_rel_path(abs_path: str) -> str:
    """絕對路徑 → `/media` 的 p 參數；不在白名單根底下回空字串。"""
    if not abs_path:
        return ""
    target = os.path.normcase(os.path.abspath(abs_path))
    for root in (DATA_ROOT, APP_ROOT):
        root_norm = os.path.normcase(os.path.abspath(root))
        if target == root_norm:
            continue
        if target.startswith(root_norm + os.sep):
            return os.path.relpath(os.path.abspath(abs_path),
                                   os.path.abspath(root)).replace(os.sep, "/")
    return ""


class WorkbenchSession(EditSession):
    """存檔／選取（EditSession）＋ 活動記錄與媒體 URL。"""

    def __init__(self, root: str = DEFAULT_SAVE_ROOT, token: str = "") -> None:
        super().__init__(root=root)
        self.token = str(token or "")
        self.activity = ""
        self._log: list[dict] = []
        # 套用模板後是否重畫已生成素材：預設開啟，開關統一在 ⑤ 設定頁。
        self.regen_on_apply_theme: bool = True
        # /export 的「進階匯出設定」捷徑寫入；/settings 讀一次即清（也可用 query string）。
        self.settings_section: str = ""
        # 全域外觀與語言偏好：從 global_config.yaml 的 ui 區段載入；壞值回預設。
        prefs = settings_ops.read_ui_prefs()
        self.theme_mode: str = str(prefs.get("theme_mode") or "auto")
        self.language: str = i18n.normalize_lang(prefs.get("language"))

    # ---------------------------------------------------------------- 活動記錄
    def log(self, text: str, level: str = "info") -> None:
        """寫一條活動記錄（時間線只留在記憶體；單機單使用者工具不需要落檔）。"""
        self._log.append({"ts": time.strftime("%H:%M:%S"), "level": level,
                          "text": str(text)})
        del self._log[:-LOG_LIMIT]

    def log_lines(self, limit: int = 80) -> list[dict]:
        return self._log[-limit:]

    def clear_log(self) -> None:
        self._log.clear()

    # ---------------------------------------------------------------- 目前存檔
    def save_text(self) -> str:
        if self.username and self.save_id:
            return f"{self.username}／{self.save_id}"
        return i18n.t("common.no_save", self.language)

    def save_dir(self) -> str:
        data_file = str((self.paths() or {}).get("data_file") or "")
        return os.path.dirname(data_file) if data_file else ""

    # ---------------------------------------------------------------- 媒體 URL
    def media_url(self, abs_path: str) -> str:
        """絕對路徑 → 可直接餵給 `<img>`／`<video>` 的 URL（token 只在進程內）。"""
        rel = _media_rel_path(abs_path)
        if not rel or not self.token:
            return ""
        return f"{MEDIA_ROUTE}?t={urllib.parse.quote(self.token)}&p={urllib.parse.quote(rel)}"


__all__ = ["MEDIA_ROUTE", "WorkbenchSession"]
