"""手動指定影片來源的「貼連結下載」：平台判斷、下載器選擇、落盤（不含 UI）。

使用者 2026-12-09 定：界面不暴露下載引擎切換與 pytube 設定；所以這一層自己按連結所屬
平台決定走哪條既有通路（YouTube→pytubefix，Bilibili→bilibili-api），呼叫端只傳 URL。
下載器一律 `skip_login=True` 建構：登入是 `app_ui/oauth_login`／CLI 的事，這裡不可以在
背景開終端機掃碼登入（那會把 UI 卡住）。

回傳的 `path` 一律是絕對路徑，直接可以寫進 `video_configs.json` 的 `video` 欄位。
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import parse_qs, urlparse

from core import paths as core_paths
from core.contracts import CoreError

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
                 "youtube-nocookie.com"}
BILIBILI_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv",
                  "bili2233.cn"}
VIDEO_SUFFIXES = (".mp4", ".webm", ".mkv", ".mov")


def detect_platform(url: str) -> str:
    """認連結屬於哪個平台；回 `"youtube"`／`"bilibili"`，其餘丟 CoreError。"""
    raw = str(url or "").strip()
    if not raw:
        raise CoreError("url_invalid", "請填影片連結")
    try:
        parsed = urlparse(raw)
    except ValueError as exc:
        raise CoreError("url_invalid", f"連結格式不對：{raw!r}（{exc}）") from exc
    if parsed.scheme not in ("http", "https"):
        raise CoreError("url_invalid", "只接受 http／https 連結")
    host = (parsed.hostname or "").lower()
    if host in YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        return "youtube"
    if host in BILIBILI_HOSTS or host.endswith(".bilibili.com"):
        return "bilibili"
    raise CoreError("url_unsupported",
                    f"認不出平台（{host or '未知'}）；目前只支援 YouTube／Bilibili 連結")


def extract_video_id(url: str, platform: str | None = None) -> str:
    """從連結取出平台認的影片 ID（YouTube 11 碼、Bilibili 的 BV 號）。"""
    platform = platform or detect_platform(url)
    parsed = urlparse(url)
    if platform == "youtube":
        host = (parsed.hostname or "").lower()
        if host == "youtu.be":
            candidate = parsed.path.strip("/").split("/")[0]
        else:
            candidate = (parse_qs(parsed.query).get("v") or [""])[0]
            if not candidate:
                parts = [part for part in parsed.path.split("/") if part]
                if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live"):
                    candidate = parts[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", candidate or ""):
            raise CoreError("url_invalid", f"從連結認不出 YouTube 影片 ID：{url}")
        return candidate
    match = re.search(r"/video/(BV[0-9A-Za-z]{10})", parsed.path)
    if not match:
        raise CoreError("url_invalid",
                        "B 站連結要含 /video/BV…；b23.tv 短鏈請先在瀏覽器打開取得完整網址")
    return match.group(1)


def _settings() -> dict:
    from core.fetch_settings import settings_from_config
    from core.paths import read_global_config

    try:
        return settings_from_config(read_global_config() or {})
    except Exception:  # noqa: BLE001 - 設定檔壞掉時退回預設，下載失敗會另外報
        return {}


def _proxy(settings: dict) -> str | None:
    return settings.get("proxy_address") if settings.get("use_proxy") else None


def _build_downloader(platform: str, settings: dict):
    from core.crawler import BilibiliDownloader, PurePytubefixDownloader

    if platform == "youtube":
        return PurePytubefixDownloader(
            proxy=_proxy(settings),
            use_oauth=bool(settings.get("use_oauth")),
            use_potoken=bool(settings.get("use_custom_po_token")
                             or settings.get("use_auto_po_token")),
            auto_get_potoken=bool(settings.get("use_auto_po_token")),
        )
    return BilibiliDownloader(
        proxy=_proxy(settings),
        no_credential=bool(settings.get("no_credential")),
        skip_login=True,  # 不在背景開終端機掃碼；沒憑證就讓下載自己報錯
    )


def download_url(url: str, *, dest_dir: str | None = None) -> dict:
    """下載一條 YouTube／Bilibili 連結，回 `{"path","platform","video_id","url"}`。

    檔名固定 `manual_<平台>_<影片ID>_<時間戳>`，同一條連結重下不會蓋掉前一次；
    下載器回報成功但檔案不存在時丟 CoreError（不讓空檔案流進存檔）。
    """
    platform = detect_platform(url)
    video_id = extract_video_id(url, platform)
    settings = _settings()
    target_dir = dest_dir or core_paths.resolve_data_path(core_paths.DOWNLOADS_DIR)
    os.makedirs(target_dir, exist_ok=True)
    stem = f"manual_{platform}_{video_id}_{int(time.time())}"
    downloader = _build_downloader(platform, settings)
    try:
        downloader.download_video(
            video_id, stem, target_dir,
            high_res=bool(settings.get("download_high_res", True)), p_index=0)
    except CoreError:
        raise
    except Exception as exc:  # noqa: BLE001 - 下載器的例外五花八門，收成人話
        raise CoreError("download_failed", f"下載失敗（{video_id}）：{exc}") from exc
    for suffix in VIDEO_SUFFIXES:
        candidate = os.path.join(target_dir, stem + suffix)
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
            return {"path": candidate, "platform": platform, "video_id": video_id,
                    "url": url}
    raise CoreError("download_failed",
                    f"下載器回報完成但找不到輸出檔（{stem}.*）；請看終端日誌")


__all__ = ["detect_platform", "extract_video_id", "download_url"]
