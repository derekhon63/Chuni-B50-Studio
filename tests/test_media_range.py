"""`/media` Range 行為測試（TestClient，不必啟動 NiceGUI）。

素材全在暫存目錄：`data_root` 放一支 2MB 的假 mp4，`app_root` 放一張小圖，
兩者的父目錄再放一個「白名單外」的檔案。路由透過 `build_media_router` 的
`data_root` / `app_root` 參數注入這兩個根，不動真實專案資料。
"""
from __future__ import annotations

import os
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ui_nicegui.api_media import build_media_router
from core import media
from core.contracts import CoreError

TOKEN = "t0k"
VIDEO_REL = "clips/demo.mp4"
SIZE = 2 * 1024 * 1024  # 2MB
VIDEO_BYTES = bytes(range(256)) * (SIZE // 256)


def _write(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


class MediaRangeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        base = cls._tmp.name
        cls.data_root = os.path.join(base, "data")
        cls.app_root = os.path.join(base, "app")
        cls.video_path = os.path.join(cls.data_root, *VIDEO_REL.split("/"))
        _write(cls.video_path, VIDEO_BYTES)
        cls.image_path = os.path.join(cls.app_root, "bg", "card.png")
        _write(cls.image_path, b"\x89PNG\r\n\x1a\nfake-image")
        # 白名單外：在兩個根目錄的父層，絕對路徑與 ../ 都不該被服務。
        cls.outside_path = os.path.join(base, "outside.txt")
        _write(cls.outside_path, b"not allowed")
        app = FastAPI()
        app.include_router(
            build_media_router(
                token=TOKEN,
                data_root=cls.data_root,
                app_root=cls.app_root,
            )
        )
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _get(self, rel: str = VIDEO_REL, token: str | None = TOKEN, headers: dict | None = None):
        params = {"p": rel}
        if token is not None:
            params["t"] = token
        return self.client.get("/media", params=params, headers=headers or {})

    def _head(self, rel: str = VIDEO_REL, token: str | None = TOKEN):
        params = {"p": rel}
        if token is not None:
            params["t"] = token
        return self.client.head("/media", params=params)

    # 1. token／白名單
    def test_01_missing_or_wrong_token_is_404(self) -> None:
        self.assertEqual(self._get(token=None).status_code, 404)
        self.assertEqual(self._get(token="wrong").status_code, 404)
        self.assertEqual(self._head(token=None).status_code, 404)

    def test_02_escaping_path_is_404(self) -> None:
        self.assertEqual(self._get("../outside.txt").status_code, 404)
        self.assertEqual(self._get(self.outside_path).status_code, 404)
        self.assertEqual(self._get("").status_code, 404)

    # 2. 無 Range → 200 整檔
    def test_03_full_file_without_range(self) -> None:
        response = self._get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Length"], str(SIZE))
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["Content-Type"], "video/mp4")
        self.assertEqual(response.content, VIDEO_BYTES)

    # 3. bytes=0-1023 → 206 前 1KB
    def test_04_range_first_kilobyte(self) -> None:
        response = self._get(headers={"Range": "bytes=0-1023"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["Content-Range"], f"bytes 0-1023/{SIZE}")
        self.assertEqual(response.headers["Content-Length"], "1024")
        self.assertEqual(len(response.content), 1024)
        self.assertEqual(response.content, VIDEO_BYTES[:1024])

    # 4. bytes=size-10- → 206 尾 10 bytes
    def test_05_range_open_ended_tail(self) -> None:
        response = self._get(headers={"Range": f"bytes={SIZE - 10}-"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["Content-Range"], f"bytes {SIZE - 10}-{SIZE - 1}/{SIZE}")
        self.assertEqual(len(response.content), 10)
        self.assertEqual(response.content, VIDEO_BYTES[-10:])

    # 5. 起點超出 → 416 帶 bytes */size
    def test_06_range_out_of_bounds_is_416(self) -> None:
        response = self._get(headers={"Range": f"bytes={SIZE + 100}-"})
        self.assertEqual(response.status_code, 416)
        self.assertEqual(response.headers["Content-Range"], f"bytes */{SIZE}")
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")

    # 6. HEAD → 200 整檔 header、無 body
    def test_07_head_has_headers_but_no_body(self) -> None:
        response = self._head()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Length"], str(SIZE))
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")
        self.assertEqual(response.content, b"")

    # 7. 白名單根之外的檔案 → 404
    def test_08_file_outside_roots_is_404(self) -> None:
        response = self.client.get("/media", params={"t": TOKEN, "p": self.outside_path})
        self.assertEqual(response.status_code, 404)
        # 相對路徑也一樣（父層檔案）。
        self.assertEqual(self._get("../outside.txt").status_code, 404)

    # 8. app_root 也在白名單內（兩個根都服務）
    def test_09_app_root_file_is_served(self) -> None:
        response = self._get("bg/card.png")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "image/png")
        self.assertEqual(response.content, b"\x89PNG\r\n\x1a\nfake-image")


class CoreMediaHelperTest(unittest.TestCase):
    """core.media 的純邏輯契約（跟路由無關的部分）。"""

    def test_parse_range_header_semantics(self) -> None:
        self.assertIsNone(media.parse_range_header(None, 100))
        self.assertIsNone(media.parse_range_header("items=0-9", 100))
        self.assertIsNone(media.parse_range_header("bytes=abc-def", 100))
        self.assertEqual(media.parse_range_header("bytes=0-9", 100), (0, 9))
        self.assertEqual(media.parse_range_header("bytes=90-", 100), (90, 99))
        self.assertEqual(media.parse_range_header("bytes=0-999", 100), (0, 99))
        with self.assertRaises(CoreError) as raised:
            media.parse_range_header("bytes=100-", 100)
        self.assertEqual(raised.exception.code, "range_not_satisfiable")

    def test_iter_file_chunks_uses_1mb_blocks(self) -> None:
        payload = b"x" * (2 * 1024 * 1024 + 512)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "chunks.bin")
            _write(path, payload)
            chunks = list(media.iter_file_chunks(path, 0, len(payload)))
        self.assertEqual([len(chunk) for chunk in chunks], [1024 * 1024, 1024 * 1024, 512])
        self.assertEqual(b"".join(chunks), payload)

    def test_token_helpers(self) -> None:
        token = media.new_token()
        self.assertEqual(len(token), 16)
        self.assertTrue(media.token_ok(token, token))
        self.assertFalse(media.token_ok(None, token))
        self.assertFalse(media.token_ok("", token))
        self.assertFalse(media.token_ok(token.upper(), token))


if __name__ == "__main__":
    unittest.main()
