"""app_ui/preview_api.py 的 FastAPI TestClient 測試（不必啟動 NiceGUI、不碰真實存檔）。

情境照規格：
1. 沒有存檔（`session.paths()` 回 None 或拋例外）→ 404／400，不是 500。
2. 正常 frame → 200、`Content-Type: image/jpeg`、body 前兩 bytes 是 JPEG 魔數。
3. index 超界 → 404／400。
4. player payload → 200 JSON 且含 payload key。

合成不依賴 ffmpeg：存檔 main 片段只給 `main_image` 一張 Pillow 現造的假 PNG，不給
video；`core.preview` 的 assets 目錄換成空的暫存目錄，`bg_frame_rgba` 直接回 None。
存檔內相對路徑（`b30_datas\\...`）靠 mock `core.paths.DATA_ROOT` 指到暫存目錄，
生成物快取目錄也傳 temp `cache_dir`，不污染工作區。

跑法（在應用根，用專案自己的 .venv，環境裡沒有 streamlit）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_preview_api.py" -v
"""
from __future__ import annotations

import ast
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from app_ui.preview_api import build_preview_router  # noqa: E402
from core import paths  # noqa: E402
from core import preview as PV  # noqa: E402

JPEG_MAGIC = b"\xff\xd8"
SAVE_ID = "20261208_000000"
SAVE_DIR_REL = os.path.join("b30_datas", "player", SAVE_ID)
# 舊版 build_player_payload / _main_clip_payload 的 key（跟前端 JS 的契約）。
PAYLOAD_KEYS = {"clips", "current", "selSection", "selIdx", "autoplay"}
MAIN_CLIP_KEYS = {
    "key", "section", "idx", "id", "label", "kind", "videoRect", "boardAbove",
    "board", "text", "overlays", "src", "still", "dur", "in", "out",
}


class _FakeSession:
    """app_ui.edit_api.EditSession 的最小 duck-typed 替身。"""

    def __init__(self, save_paths=None, section="main", idx=0) -> None:
        self.username = "player"
        self.save_id = SAVE_ID
        self.section = section
        self.idx = idx
        self._save_paths = save_paths

    def paths(self):
        return self._save_paths


class _RaisingSession(_FakeSession):
    def paths(self):
        raise RuntimeError("session 還沒接好（模擬取存檔路徑失敗）")


class PreviewApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="preview_api_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.data_root = os.path.join(self._tmp, "data")
        self.assets = os.path.join(self._tmp, "assets")
        self.cache = os.path.join(self._tmp, "cache")
        self.image_root = os.path.join(self.assets, "images")
        self.bgclips = os.path.join(self.assets, "BgClips")
        self.fonts = os.path.join(self.assets, "fonts")
        for path in (self.data_root, self.cache, self.image_root, self.bgclips, self.fonts):
            os.makedirs(path, exist_ok=True)

        self._patchers = []
        self._patch(sys.modules["core.paths"], "DATA_ROOT", self.data_root)
        # 合成不依賴 ffmpeg：不讓 bg_frame_rgba 去抽 assets/BgClips/bg.mp4。
        self._patch(PV, "image_root_path", self.image_root)
        self._patch(PV, "bgclips_path", self.bgclips)
        self._patch(PV, "FONTS_DIR", self.fonts)
        self._patch(PV, "ui_font_path", os.path.join(self.fonts, "missing.otf"))

        self.media_calls: list[str] = []
        # get_data_paths 的 root 就是存檔根（正式值是相對的 "b30_datas"）；
        # 測試把它錨在 temp data root，不依賴 cwd。
        self.save_paths = paths.get_data_paths(
            "player", SAVE_ID, root=os.path.join(self.data_root, "b30_datas")
        )
        save_dir = os.path.dirname(self.save_paths["meta_file"])
        os.makedirs(os.path.join(save_dir, "images", "background"), exist_ok=True)
        board_rel = os.path.join(SAVE_DIR_REL, "images", "background", "Best_1.png")
        board_abs = os.path.join(self.data_root, board_rel)
        Image.new("RGBA", (1920, 1080), (30, 40, 50, 255)).save(board_abs, format="PNG")
        # customization.json 可以是空 dict（預覽退回預設樣式）。
        with open(self.save_paths["custom_style"], "w", encoding="utf-8") as handle:
            json.dump({}, handle)
        self._write_video_config([{
            "id": 2829,
            "clip_id": "Best_1",
            "song_name": "Test Song",
            "main_image": board_rel.replace("/", "\\"),
            "video": "videos\\downloads\\2829-MASTER.mp4",
            "duration": 10,
            "start": 46,
            "end": 56,
            "text": "",
            "overlay_images": [],
        }])
        self.board_abs = board_abs
        self.client = self._client(_FakeSession(self.save_paths))

    def tearDown(self) -> None:
        for patcher in reversed(self._patchers):
            patcher.stop()

    # ---- helpers -------------------------------------------------------
    def _patch(self, target, name, value) -> None:
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self._patchers.append(patcher)

    def _write_video_config(self, main: list) -> str:
        config = {"intro": [], "main": main, "ending": []}
        with open(self.save_paths["video_config"], "w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False)
        return self.save_paths["video_config"]

    def _media_url(self, path: str) -> str:
        self.media_calls.append(path)
        return "/media?p=" + str(path)

    def _client(self, session) -> TestClient:
        app = FastAPI()
        app.include_router(
            build_preview_router(session, self._media_url, cache_dir=self.cache)
        )
        return TestClient(app)

    # ---- 1. 沒有存檔 → 404/400（不是 500） -----------------------------
    def test_no_save_returns_404_not_500(self) -> None:
        for session in (_FakeSession(None), _RaisingSession(None)):
            client = self._client(session)
            for url in ("/api/preview/frame", "/api/player/payload"):
                response = client.get(url, params={"section": "main", "index": 0})
                self.assertIn(response.status_code, (400, 404), url)
                body = response.json()
                self.assertIn("error", body)
                self.assertFalse(body.get("ok", True))

    def test_missing_video_config_returns_404(self) -> None:
        empty_root = os.path.join(self._tmp, "empty_data", "b30_datas")
        os.makedirs(empty_root, exist_ok=True)
        session = _FakeSession(paths.get_data_paths("player", SAVE_ID, root=empty_root))
        client = self._client(session)
        for url in ("/api/preview/frame", "/api/player/payload"):
            response = client.get(url, params={"section": "main", "index": 0})
            self.assertIn(response.status_code, (400, 404), url)
            self.assertIn("error", response.json())

    # ---- 2. 正常 frame → 200 image/jpeg --------------------------------
    def test_frame_returns_jpeg(self) -> None:
        response = self.client.get(
            "/api/preview/frame", params={"section": "main", "index": 0}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(response.content[:2], JPEG_MAGIC)
        self.assertGreater(len(response.content), 1000)

    def test_frame_uses_session_defaults_and_max_w(self) -> None:
        # section/index 省略 → 用 session.section / session.idx
        response = self.client.get("/api/preview/frame", params={"max_w": 320})
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.content)) as im:
            self.assertEqual(im.size, (320, 180))

    # ---- 3. index 超界 → 404/400 --------------------------------------
    def test_frame_index_out_of_range_is_404_or_400(self) -> None:
        for index in (1, 99, -1):
            response = self.client.get(
                "/api/preview/frame", params={"section": "main", "index": index}
            )
            self.assertIn(response.status_code, (400, 404), index)
            self.assertIn("error", response.json())
            self.assertEqual(response.headers.get("content-type"), "application/json")

    def test_unknown_section_is_400(self) -> None:
        response = self.client.get(
            "/api/preview/frame", params={"section": "sandwich", "index": 0}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    # ---- 4. player payload → 200 JSON ---------------------------------
    def test_player_payload_returns_json(self) -> None:
        response = self.client.get(
            "/api/player/payload", params={"section": "main", "index": 0}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/json", response.headers["content-type"])
        payload = response.json()
        self.assertEqual(set(payload), PAYLOAD_KEYS)
        self.assertEqual(payload["selSection"], "main")
        self.assertEqual(payload["selIdx"], 0)
        self.assertEqual(payload["current"], 0)
        self.assertIsNone(payload["autoplay"])
        self.assertEqual(len(payload["clips"]), 1)

        clip = payload["clips"][0]
        self.assertTrue(MAIN_CLIP_KEYS.issubset(set(clip)), sorted(set(clip)))
        self.assertEqual(clip["key"], "main:0")
        self.assertEqual(clip["kind"], "still")  # 沒給 video → 退回靜態合成圖
        # 媒體 URL 由注入的 media_url 產生；core 只交絕對路徑。
        self.assertEqual(clip["board"], "/media?p=" + self.board_abs)
        still_path = clip["still"][len("/media?p="):]
        self.assertEqual(os.path.dirname(os.path.abspath(still_path)),
                         os.path.abspath(self.cache))
        self.assertIn(self.board_abs, self.media_calls)

    def test_player_payload_bad_section_is_400(self) -> None:
        response = self.client.get(
            "/api/player/payload", params={"section": "nope", "index": 0}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())


class PreviewApiBoundaryTest(unittest.TestCase):
    """守門：preview_api 不准 import nicegui，且路由字串固定（入口按這兩個 path 接）。"""

    def test_preview_api_has_no_nicegui_import(self) -> None:
        path = os.path.join(APP_ROOT, "app_ui", "preview_api.py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                module = (node.module or "").split(".")[0]
                if module:
                    roots.add(module)
        self.assertEqual(roots & {"nicegui", "streamlit", "utils"}, set())
        self.assertIn("fastapi", roots)

    def test_routes_are_registered(self) -> None:
        # FastAPI 0.165／Starlette 1.10 的 include_router 會掛成巢狀路由，
        # 直接檢查 build_preview_router 回傳的 APIRouter 最穩定。
        router = build_preview_router(_FakeSession(None), lambda p: p)
        registered = {getattr(route, "path", "") for route in router.routes}
        self.assertIn("/api/preview/frame", registered)
        self.assertIn("/api/player/payload", registered)


if __name__ == "__main__":
    unittest.main()
