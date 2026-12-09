"""`/media` 路由：把舊版「第二個端口媒體服務」收成同一 FastAPI 應用的一條路由。

（自舊包 app_ui 過渡複製：純 HTTP 轉接、零業務邏輯；app_ui 驗收後刪除，屆時此份為唯一份。）


舊版 `utils/PreviewMedia.py` 在行程內另起 `ThreadingHTTPServer`（127.0.0.1、隨機埠、
一次性 token）。v2 不再開第二個埠：同一份 ASGI 應用、同一埠、同一份 token，前端
`<video>/<img>` 直接吃 `/media?t=...&p=...`（相對路徑，免 CORS、免跨埠）。

行為照舊版（不改）：token 錯或路徑不合法一律 404（不洩漏原因）；只服務白名單根目錄
底下的真檔案；Range 支援 206 + `Content-Range`、`Accept-Ranges: bytes`、416 帶
`bytes */size`；HEAD 回整檔 header；1MB 分塊輸出；`Cache-Control: no-store`。

硬規則：這個檔不准 import nicegui（只 import fastapi/starlette 與 core），
所以 tests/test_media_range.py 用 `TestClient` 就能驗，不必啟動 NiceGUI。
"""
from __future__ import annotations

import os

from fastapi import APIRouter
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from core import media, paths
from core.contracts import CoreError

_COMMON_HEADERS = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}


def build_media_router(
    token: str,
    data_root: str | None = None,
    app_root: str | None = None,
) -> APIRouter:
    """建立 `/media` 路由（GET/HEAD）。token 由呼叫方（入口）產生並保存。

    `data_root` / `app_root` 省略時用 core.paths 的正式值；測試注入暫存目錄用。
    """
    roots = (
        os.path.abspath(data_root or paths.DATA_ROOT),
        os.path.abspath(app_root or paths.APP_ROOT),
    )
    router = APIRouter()

    def _lookup(request: Request) -> str:
        """token + 路徑都合法才回真實路徑；其餘一律空字串（呼叫方回 404）。"""
        if not media.token_ok(request.query_params.get("t"), token):
            return ""
        return media.resolve_media_path(request.query_params.get("p") or "", roots)

    def _not_found() -> Response:
        # 不區分「token 錯」與「路徑不合法」，避免洩漏白名單資訊（同舊版）。
        return Response(status_code=404, headers={"Cache-Control": "no-store"})

    def _base_headers(path: str) -> dict[str, str]:
        return {**_COMMON_HEADERS, "Content-Type": media.guess_content_type(path)}

    @router.head("/media", include_in_schema=False)
    def head_media(request: Request) -> Response:
        path = _lookup(request)
        if not path:
            return _not_found()
        size = media.file_size(path)
        if size is None:
            return _not_found()
        # 舊版 HEAD 不理 Range：一律回整檔 header、無 body。
        headers = {**_base_headers(path), "Content-Length": str(size)}
        return Response(status_code=200, headers=headers)

    @router.get("/media", include_in_schema=False)
    def get_media(request: Request) -> Response:
        path = _lookup(request)
        if not path:
            return _not_found()
        size = media.file_size(path)
        if size is None:
            return _not_found()
        try:
            byte_range = media.parse_range_header(request.headers.get("range"), size)
        except CoreError as exc:
            if exc.code != "range_not_satisfiable":
                raise
            return Response(
                status_code=416,
                headers={
                    **_base_headers(path),
                    "Content-Range": f"bytes */{size}",
                    "Content-Length": "0",
                },
            )
        if byte_range is None:
            headers = {**_base_headers(path), "Content-Length": str(size)}
            return StreamingResponse(
                media.iter_file_chunks(path, 0, size),
                status_code=200,
                headers=headers,
            )
        start, end = byte_range
        length = end - start + 1
        headers = {
            **_base_headers(path),
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
        }
        return StreamingResponse(
            media.iter_file_chunks(path, start, length),
            status_code=206,
            headers=headers,
        )

    return router
