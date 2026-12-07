"""
PreviewMedia.py - 給 NLE 播放器元件用的本機媒體供應。

為什麼不用 Streamlit 的 /app/static：
- Streamlit 只對外服務「入口腳本同層的 ./static」，且啟動時若該目錄總大小 > 1GB
  會直接停用整個靜態服務（streamlit/web/bootstrap.py 的 MAX_APP_STATIC_FOLDER_SIZE）。
  把 50 多條影片用硬連結掛進去會讓專案原有的 static/fonts 也一起失效，不能這樣做。
- 所以這裡在行程內起一個只綁 127.0.0.1、隨機埠、帶一次性 token 的迷你 HTTP 服務，
  只允許讀取專案根以下、實際存在的檔案；支援 Range（影片拖時間軸 seek 必需）。
  Streamlit 元件是渲染在同一頁（components v2 走 shadow DOM，不是 iframe），
  <video>/<img> 可以直接吃這個 URL。

- 不搬檔、不複製大檔：影片/底圖用原始路徑，文字圖層與靜態合成圖才寫到
  cache/nle_player/。

對外流程：media_url(path) → components payload → 瀏覽器 <video src>。
"""

import http.server
import mimetypes
import os
import posixpath
import secrets
import threading
import urllib.parse

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(APP_ROOT, "cache", "nle_player")

_TOKEN = secrets.token_hex(8)
_LOCK = threading.Lock()
_SERVER = {"port": None}
_RANGE_CHUNK = 1024 * 1024  # 1MB/次寫入，避免一次讀大檔進記憶體


def _cache_dir() -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    return CACHE_DIR


def _resolve(rel_path: str) -> str:
    """把相對路徑解析成專案根內的真實檔案路徑；越界或不存在回空字串。"""
    rel_path = urllib.parse.unquote(rel_path or "").replace("\\", "/")
    rel_path = posixpath.normpath(rel_path)
    if rel_path.startswith("../") or rel_path.startswith("/") or rel_path in ("..", "."):
        return ""
    full = os.path.abspath(os.path.join(APP_ROOT, rel_path))
    if not full.startswith(os.path.abspath(APP_ROOT) + os.sep):
        return ""
    return full if os.path.isfile(full) else ""


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "ChugenMedia/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 不刷終端
        pass

    def _parse(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/media":
            return None
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("t", [""])[0] != _TOKEN:
            return None
        return _resolve(qs.get("p", [""])[0])

    def _send_headers(self, code, size, extra=None, ctype=None):
        self.send_response(code)
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def do_HEAD(self):
        path = self._parse()
        if not path:
            self._send_headers(404, 0)
            return
        size = os.path.getsize(path)
        self._send_headers(200, size, ctype=self._guess_type(path))

    def do_GET(self):
        path = self._parse()
        if not path:
            self._send_headers(404, 0)
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            self._send_headers(404, 0)
            return
        ctype = self._guess_type(path)
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng and rng.startswith("bytes="):
            part = rng[6:].split(",")[0].strip()
            a, _, b = part.partition("-")
            try:
                if a:
                    start = int(a)
                if b:
                    end = min(int(b), size - 1)
            except ValueError:
                start, end = 0, size - 1
            if start >= size or start > end:
                self._send_headers(416, 0, extra={"Content-Range": f"bytes */{size}"})
                return
            length = end - start + 1
            self._send_headers(
                206, length,
                extra={"Content-Range": f"bytes {start}-{end}/{size}"},
                ctype=ctype,
            )
        else:
            length = size
            self._send_headers(200, length, ctype=ctype)
        try:
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(_RANGE_CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    @staticmethod
    def _guess_type(path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        mapping = {
            ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
            ".mkv": "video/x-matroska", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        return mapping.get(ext) or (mimetypes.guess_type(path)[0] or "application/octet-stream")


def ensure_media_server() -> int:
    """確保媒體服務已啟動（只綁 127.0.0.1、隨機埠），回傳埠號。"""
    with _LOCK:
        if _SERVER["port"]:
            return _SERVER["port"]
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        httpd.daemon_threads = True
        _SERVER["port"] = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True, name="chugen-media").start()
        print(f"[PreviewMedia] 本機媒體服務已啟動：http://127.0.0.1:{_SERVER['port']}/media（僅 loopback）")
        return _SERVER["port"]


def media_url(path: str) -> str:
    """回傳可直接餵給 <video>/<img> 的本機 URL；路徑必須在專案根內且存在。"""
    if not path:
        return ""
    full = os.path.abspath(path)
    if not os.path.isfile(full):
        return ""
    try:
        rel = os.path.relpath(full, APP_ROOT)
        if rel.startswith(".."):
            return ""
        port = ensure_media_server()
    except OSError as exc:
        # 綁不到 loopback 埠時不要炸整頁：播放器退回沒有影片，其他功能照常
        print(f"[PreviewMedia] 媒體服務啟動失敗：{exc}")
        return ""
    rel = rel.replace(os.sep, "/")
    return f"http://127.0.0.1:{port}/media?t={_TOKEN}&p={urllib.parse.quote(rel)}"


def media_bytes_url(data: bytes, ext: str, tag: str = "") -> str:
    """把記憶體生成的圖檔寫進 cache/nle_player/（同內容只寫一次），回傳媒體 URL。"""
    if not data:
        return ""
    import hashlib

    digest = hashlib.sha1(data).hexdigest()[:16]
    name = f"{tag}_{digest}{ext}" if tag else f"{digest}{ext}"
    path = os.path.join(_cache_dir(), name)
    if not os.path.exists(path):
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError:
            return ""
    return media_url(path)


def prune_cache(max_age_sec: int = 5 * 86400) -> None:
    """清掉 cache/nle_player/ 下超過 max_age_sec 沒更新的生成圖。"""
    import time

    now = time.time()
    try:
        for name in os.listdir(_cache_dir()):
            fp = os.path.join(_cache_dir(), name)
            try:
                if os.path.isfile(fp) and now - os.path.getmtime(fp) > max_age_sec:
                    os.remove(fp)
            except OSError:
                continue
    except OSError:
        return
