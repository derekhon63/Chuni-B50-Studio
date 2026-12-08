"""core/nle_payload.py 的離線單元測試（標準庫 unittest，不需 pytest、不碰真實存檔）。

原則（與 `tests/test_preview.py` 同一套）：
- 素材一律用 Pillow／位元組在 tempfile 現造；不讀、不寫真實 `b30_datas/` 與
  `videos/downloads/`。
- 生成物快取目錄顯式傳 temp `cache_dir`，不污染工作區的 `cache/nle_player/`。
- 不看 cwd：存檔內相對路徑（`b30_datas\\...`）靠 mock `core.paths.DATA_ROOT` 指到
  暫存目錄；測試會刻意 chdir 到別處，證明解析結果與 cwd 無關。
- 不要求 ffmpeg：`core.preview` 的 `assets/images`、`assets/BgClips` 換成空的暫存目錄，
  `bg_frame_rgba` 直接回 None，`compose_program_frame` 只做 Pillow 合成。
- 假 `media_url`（`lambda p: "/media?p=" + p`）會記錄被呼叫的路徑，用來斷言 core
  只交「解析後的絕對檔案路徑」、不自己組 URL。

跑法（在應用根，用專案自己的 .venv，環境裡沒有 streamlit）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_nle_payload.py" -v
"""
from __future__ import annotations

import ast
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import nle_payload as NP  # noqa: E402
from core import preview as PV  # noqa: E402

# 舊版 build_player_payload 的回傳 key（逐字照抄，前端 JS 直接吃）。
PAYLOAD_KEYS = {"clips", "current", "selSection", "selIdx", "autoplay"}
# 舊版 _main_clip_payload（非過場、有影片）回的 key；過場提前 return，所以沒有 bgStill。
MAIN_CLIP_KEYS = {
    "key", "section", "idx", "id", "label", "kind", "videoRect", "boardAbove",
    "board", "text", "overlays", "src", "still", "dur", "in", "out", "bgStill",
}
MAIN_TRANSITION_KEYS = MAIN_CLIP_KEYS - {"bgStill"}
# 舊版 _oped_clip_payload（片頭／片尾）的 key 集合與過場 clip 相同。
OPED_CLIP_KEYS = MAIN_TRANSITION_KEYS


def _write_bytes(path: str, data: bytes) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


class NlePayloadTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="nle_payload_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.case = self._mkdir("case")
        self.cache = self._mkdir("cache")
        self.data_root = self._mkdir("data")
        self.assets = self._mkdir("assets")
        self.image_root = os.path.join(self.assets, "images")
        self.bgclips = os.path.join(self.assets, "BgClips")
        self.fonts = os.path.join(self.assets, "fonts")
        for path in (self.image_root, self.bgclips, self.fonts):
            os.makedirs(path, exist_ok=True)

        # 存檔內相對路徑錨在 DATA_ROOT；assets 錨在 APP_ROOT（這裡換成空暫存目錄，
        # 避免真的去抽 assets/BgClips/bg.mp4，測試就不依賴 ffmpeg）。
        self._patchers = []
        self._patch(sys.modules["core.paths"], "DATA_ROOT", self.data_root)
        self._patch(PV, "image_root_path", self.image_root)
        self._patch(PV, "bgclips_path", self.bgclips)
        self._patch(PV, "FONTS_DIR", self.fonts)
        self._patch(PV, "ui_font_path", os.path.join(self.fonts, "missing.otf"))

        self.calls: list[str] = []

    def tearDown(self) -> None:
        for patcher in reversed(self._patchers):
            patcher.stop()

    # ---- helpers -------------------------------------------------------
    def _mkdir(self, name: str) -> str:
        path = os.path.join(self._tmp, name)
        os.makedirs(path, exist_ok=True)
        return path

    def _patch(self, target, name, value) -> None:
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self._patchers.append(patcher)

    def _media_url(self, path: str) -> str:
        """假媒體供應器：記錄 core 交過來的路徑（斷言它一定是絕對路徑）。"""
        self.calls.append(path)
        return "/media?p=" + str(path)

    def _make_png(self, rel_path: str, size=(1920, 1080), rgba: bool = True) -> str:
        """在 DATA_ROOT 下造一張（相對路徑的）假卡片 PNG。"""
        path = os.path.join(self.data_root, *rel_path.split("\\"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "RGBA" if rgba else "RGB"
        color = (30, 40, 50, 255) if rgba else (30, 40, 50)
        Image.new(mode, size, color).save(path, format="PNG")
        return path

    def _make_media(self, rel_path: str, data: bytes = b"fake-media-bytes") -> str:
        return _write_bytes(os.path.join(self.data_root, *rel_path.split("\\")), data)

    def _main_item(self, **overrides) -> dict:
        item = {
            "id": 2829,
            "clip_id": "Best_1",
            "song_name": "Test Song",
            "main_image": "b30_datas\\player\\20261208_000000\\images\\background\\Best_1.png",
            "video": "videos\\downloads\\2829-MASTER.mp4",
            "duration": 10,
            "start": 46,
            "end": 56,
            "text": "",
            "overlay_images": [],
        }
        item.update(overrides)
        return item

    def _intro_item(self, **overrides) -> dict:
        item = {
            "id": "intro_1",
            "duration": 12,
            "text": "",
            "bg_page": False,
            "no_overlay": False,
            "no_sound": False,
            "overlay_images": [],
        }
        item.update(overrides)
        return item

    def _build(self, video_config=None, sel_section="main", sel_idx=0, **kwargs):
        config = video_config or {"intro": [], "main": [], "ending": []}
        return NP.build_player_payload(
            config,
            sel_section,
            sel_idx,
            kwargs.pop("style_cfg", None),
            self._media_url,
            cache_dir=self.cache,
            **kwargs,
        )

    # ---- payload 形狀（與舊版逐 key 對齊） -----------------------------
    def test_payload_and_clip_keys_match_legacy(self) -> None:
        self._make_png("b30_datas\\player\\20261208_000000\\images\\background\\Best_1.png")
        self._make_media("videos\\downloads\\2829-MASTER.mp4")
        config = {
            "intro": [self._intro_item()],
            "main": [self._main_item()],
            "ending": [],
        }
        payload = self._build(config, "main", 0)

        self.assertEqual(set(payload), PAYLOAD_KEYS)
        self.assertEqual(payload["selSection"], "main")
        self.assertEqual(payload["selIdx"], 0)
        self.assertIsNone(payload["autoplay"])

        intro_clip, main_clip = payload["clips"]
        self.assertEqual(set(intro_clip), OPED_CLIP_KEYS)
        self.assertEqual(intro_clip["key"], "intro:0")
        self.assertEqual(intro_clip["id"], "intro_0")
        self.assertEqual(intro_clip["label"], "片头 #1")
        self.assertEqual(intro_clip["kind"], "still")
        self.assertEqual(intro_clip["dur"], 12)
        self.assertEqual((intro_clip["in"], intro_clip["out"]), (0.0, 12.0))

        self.assertEqual(set(main_clip), MAIN_CLIP_KEYS)
        self.assertEqual(main_clip["key"], "main:0")
        self.assertEqual(main_clip["id"], "Best_1")
        self.assertEqual(main_clip["label"], "Test Song")
        self.assertEqual(main_clip["kind"], "video")
        self.assertEqual(main_clip["dur"], 10)
        self.assertEqual((main_clip["in"], main_clip["out"]), (46.0, 56.0))
        self.assertEqual(main_clip["videoRect"], {"l": 0.02135, "t": 0.03056, "h": 742})
        # current 指向「選中 clip 在整條序列裡的位置」（intro 佔了第 0 個）
        self.assertEqual(payload["current"], 1)

        # autoplay 照舊原樣透傳（None 或 dict）。
        payload2 = self._build(config, "main", 0, autoplay={"nonce": "n1", "mode": "sequence"})
        self.assertEqual(payload2["autoplay"], {"nonce": "n1", "mode": "sequence"})

    def test_current_points_at_selected_clip(self) -> None:
        self._make_png("b30_datas\\player\\20261208_000000\\images\\background\\Best_1.png")
        self._make_png("b30_datas\\player\\20261208_000000\\images\\background\\Best_2.png")
        self._make_media("videos\\downloads\\2829-MASTER.mp4")
        self._make_media("videos\\downloads\\2830-MASTER.mp4")
        main1 = self._main_item()
        main2 = self._main_item(clip_id="Best_2", video="videos\\downloads\\2830-MASTER.mp4",
                                start=0, end=10)
        payload = self._build(
            {"intro": [self._intro_item()], "main": [main1, main2], "ending": []},
            "main",
            1,
        )
        self.assertEqual(payload["current"], 2)
        self.assertEqual(payload["clips"][2]["key"], "main:1")
        self.assertEqual(payload["clips"][2]["label"], "Test Song")

    # ---- 路徑分流與 media_url 注入 -------------------------------------
    def test_media_url_gets_resolved_absolute_paths_ignoring_cwd(self) -> None:
        board_abs = self._make_png(
            "b30_datas\\player\\20261208_000000\\images\\background\\Best_1.png"
        )
        video_abs = self._make_media("videos\\downloads\\2829-MASTER.mp4")
        overlay_abs = self._make_png(
            "b30_datas\\player\\20261208_000000\\images\\overlays\\ov1.png", size=(200, 100)
        )
        item = self._main_item(overlay_images=[{
            "id": "o1", "path": "b30_datas\\player\\20261208_000000\\images\\overlays\\ov1.png",
            "x": 0.3, "y": 0.4, "scale": 0.2, "opacity": 0.9,
        }])
        old_cwd = os.getcwd()
        os.chdir(self.case)  # 證明相對路徑不是靠 cwd 解析
        try:
            payload = self._build({"intro": [], "main": [item], "ending": []}, "main", 0)
        finally:
            os.chdir(old_cwd)

        clip = payload["clips"][0]
        self.assertEqual(clip["src"], "/media?p=" + video_abs)
        self.assertEqual(clip["board"], "/media?p=" + board_abs)
        self.assertEqual(clip["overlays"], [{
            "id": "o1",
            "src": "/media?p=" + overlay_abs,
            "x": 0.3,
            "y": 0.4,
            "scale": 0.2,
            "opacity": 0.9,
        }])
        # core 只交絕對路徑；URL 組裝是注入端的事。
        for path in (board_abs, video_abs, overlay_abs):
            self.assertIn(path, self.calls)
        self.assertTrue(all(os.path.isabs(path) for path in self.calls), self.calls)

    def test_missing_media_falls_back_to_still_and_never_crashes(self) -> None:
        item = self._main_item(
            main_image="b30_datas\\player\\20261208_000000\\images\\background\\missing.png",
            video="videos\\downloads\\missing.mp4",
            duration="not-a-number",
            overlay_images=[{"id": "gone", "path": "b30_datas\\nope\\gone.png"}],
        )
        payload = self._build({"intro": [], "main": [item], "ending": []}, "main", 0)
        clip = payload["clips"][0]

        self.assertEqual(clip["kind"], "still")
        self.assertEqual(clip["src"], "")
        self.assertEqual(clip["board"], "")
        self.assertEqual(clip["overlays"], [])
        # 沒影片 → 靜態合成圖；檔名落在注入的 temp cache_dir，不碰工作區。
        self.assertTrue(clip["still"].startswith("/media?p="))
        still_path = clip["still"][len("/media?p="):]
        self.assertTrue(os.path.isfile(still_path), still_path)
        self.assertEqual(os.path.dirname(os.path.abspath(still_path)),
                         os.path.abspath(self.cache))
        # duration 壞值照舊版退回 10 秒；沒影片走 still 模式，入出點歸零成 0..10。
        self.assertEqual(clip["dur"], 10)
        self.assertEqual((clip["in"], clip["out"]), (0.0, 10.0))
        # 不存在的檔案不會被丟去 media_url。
        self.assertFalse(any("missing" in path or "gone" in path for path in self.calls))

    def test_transition_clip_returns_early_without_bgstill(self) -> None:
        video_abs = self._make_media("videos\\downloads\\transition.mp4")
        item = self._main_item(is_transition=True, video="videos\\downloads\\transition.mp4")
        payload = self._build({"intro": [], "main": [item], "ending": []}, "main", 0)
        clip = payload["clips"][0]

        self.assertEqual(set(clip), MAIN_TRANSITION_KEYS)
        self.assertNotIn("bgStill", clip)
        self.assertEqual(clip["kind"], "transition")
        self.assertEqual(clip["src"], "/media?p=" + video_abs)

    # ---- 快取 ----------------------------------------------------------
    def test_generated_cache_dir_is_isolated_and_reused(self) -> None:
        item = self._main_item(
            main_image="b30_datas\\player\\20261208_000000\\images\\background\\missing.png",
            video="videos\\downloads\\missing.mp4",
        )
        config = {"intro": [], "main": [item], "ending": []}
        first = self._build(config, "main", 0)
        files_after_first = sorted(os.listdir(self.cache))
        calls_after_first = list(self.calls)
        self.assertTrue(files_after_first, "沒生成任何快取檔（still 應該至少一張）")

        second = self._build(config, "main", 0)
        self.assertEqual(second["clips"][0]["still"], first["clips"][0]["still"])
        # 同鍵命中快取：不再重建檔案，只重新給一次 URL（media_url 每趟都要被呼叫）。
        self.assertEqual(sorted(os.listdir(self.cache)), files_after_first)
        self.assertEqual(len(self.calls), len(calls_after_first) + 1)
        self.assertEqual(self.calls[-1], calls_after_first[0])
        # 所有生成物都在注入的目錄底下。
        for path in calls_after_first:
            self.assertEqual(os.path.dirname(os.path.abspath(path)),
                             os.path.abspath(self.cache))

    # ---- 私有小工具（照舊語義） ---------------------------------------
    def test_video_rect_and_clip_duration_fallbacks(self) -> None:
        self.assertEqual(NP._video_rect(None), {"l": 0.02135, "t": 0.03056, "h": 742})
        rect = NP._video_rect({
            "position": {"video": {"overlay": ["0.1", "0.2"], "height": "800"}},
        })
        self.assertEqual(rect, {"l": 0.1, "t": 0.2, "h": 800})
        self.assertEqual(
            NP._video_rect({"position": {"video": {"overlay": [], "height": "bad"}}}),
            {"l": 0.02135, "t": 0.03056, "h": 742},
        )

        self.assertEqual(NP._clip_duration({}), 10)
        self.assertEqual(NP._clip_duration({"duration": "bad"}), 10)
        self.assertEqual(NP._clip_duration({"duration": 0}), 10)  # 0 是 falsy，舊版退回預設
        self.assertEqual(NP._clip_duration({"duration": -5}), 1)
        self.assertEqual(NP._clip_duration({"duration": 7}), 7)

    def test_no_text_layer_when_text_empty(self) -> None:
        self._make_png("b30_datas\\player\\20261208_000000\\images\\background\\Best_1.png")
        self._make_media("videos\\downloads\\2829-MASTER.mp4")
        payload = self._build(
            {"intro": [], "main": [self._main_item(text="")], "ending": []}, "main", 0
        )
        self.assertEqual(payload["clips"][0]["text"], "")

    def test_helpers_and_public_api_present(self) -> None:
        for name in (
            "build_player_payload",
            "_video_rect", "_overlays_payload", "_clip_duration",
            "_main_clip_payload", "_oped_clip_payload",
            "_still_url", "_bg_still_url", "_text_layer_url", "_text_layer_png",
            "_cached_media_file", "_hash_key", "_cache_dir",
        ):
            self.assertTrue(callable(getattr(NP, name, None)), name)


class NlePayloadBoundaryTest(unittest.TestCase):
    """守門：nle_payload 留在 core 邊界內（不 import UI、舊 utils 或 web 框架）。"""

    def test_nle_payload_has_no_forbidden_imports(self) -> None:
        path = os.path.join(APP_ROOT, "core", "nle_payload.py")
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
        self.assertEqual(
            roots & {"streamlit", "nicegui", "utils", "fastapi", "starlette"}, set()
        )
        self.assertIn("core", roots)


if __name__ == "__main__":
    unittest.main()
