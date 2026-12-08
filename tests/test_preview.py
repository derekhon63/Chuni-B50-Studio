"""core/preview.py 的離線單元測試（標準庫 unittest，不需 pytest、不碰真實存檔）。

原則：
- 素材一律用 Pillow 在 tempfile 現造；不讀、不寫真實 `b30_datas/` 與 `videos/downloads/`。
- 不看 cwd：`assets/images`、`assets/BgClips` 用 mock 換成暫存目錄，字體複製一份到暫存目錄
  再 patch，測試跑起來不必依賴 repo 裡的真圖片。
- 不要求 ffmpeg 存在：只驗「檔案不存在 → None」這條短路径；真 ffmpeg 抽幀留手動冒煙。
- 存檔內相對路徑（`b30_datas\\...`、`videos\\downloads\\...`）靠 mock `core.paths.DATA_ROOT`
  指到暫存目錄，驗證不依賴 cwd 的解析。

跑法（在應用根，用專案自己的 .venv，環境裡沒有 streamlit）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_preview.py" -v
"""
from __future__ import annotations

import ast
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from io import BytesIO
from unittest import mock

from PIL import Image, ImageDraw

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import preview as PV  # noqa: E402

JPEG_MAGIC = b"\xff\xd8"
FONT_NAME = "SOURCEHANSANSSC-BOLD.OTF"


class PreviewTest(unittest.TestCase):
    def setUp(self):
        self._patchers = []
        # 資產沙盒：assets/images、assets/BgClips、assets/fonts 全部指到暫存目錄。
        self.assets = self._mkdtemp("assets_")
        self.image_root = os.path.join(self.assets, "images")
        self.bgclips = os.path.join(self.assets, "BgClips")
        self.fonts = os.path.join(self.assets, "fonts")
        for path in (self.image_root, self.bgclips, self.fonts):
            os.makedirs(path)
        self.ui_font = os.path.join(self.fonts, FONT_NAME)
        font_src = os.path.join(APP_ROOT, "assets", "fonts", FONT_NAME)
        self.font_ok = os.path.isfile(font_src)
        if self.font_ok:
            shutil.copy2(font_src, self.ui_font)
        self.data_root = self._mkdtemp("data_")
        self.case = self._mkdtemp("case_")

        self._patch(PV, "image_root_path", self.image_root)
        self._patch(PV, "bgclips_path", self.bgclips)
        self._patch(PV, "FONTS_DIR", self.fonts)
        self._patch(PV, "ui_font_path", self.ui_font)
        self._patch(sys.modules["core.paths"], "DATA_ROOT", self.data_root)

    def tearDown(self):
        for patcher in reversed(self._patchers):
            patcher.stop()

    # ---- helpers -------------------------------------------------------
    def _mkdtemp(self, prefix):
        path = tempfile.mkdtemp(prefix=f"preview_{prefix}")
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path

    def _patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self._patchers.append(patcher)

    def _case_path(self, name):
        return os.path.join(self.case, name)

    def _make_board(self, path, size=(1920, 1080), transparent_rows=0):
        """造一張假成績板：預設全不透明；`transparent_rows` 指定頂部透明列數。"""
        im = Image.new("RGBA", size, (30, 40, 50, 255))
        if transparent_rows > 0:
            ImageDraw.Draw(im).rectangle(
                [0, 0, size[0] - 1, transparent_rows - 1], fill=(0, 0, 0, 0))
        im.save(path, format="PNG")
        return path

    def _make_theme_background(self, theme, size=(1920, 1080), name="Background.png"):
        theme_dir = os.path.join(self.image_root, "Base", "intro", theme)
        os.makedirs(theme_dir, exist_ok=True)
        path = os.path.join(theme_dir, name)
        Image.new("RGB", size, (12, 34, 56)).save(path, format="PNG")
        return path

    # ---- rgb_to_hex ----------------------------------------------------
    def test_rgb_to_hex_clamps_and_defaults(self):
        self.assertEqual(PV.rgb_to_hex([255, 0, 0]), "#ff0000")
        self.assertEqual(PV.rgb_to_hex((10, 20, 30)), "#0a141e")
        # 超界 clamp（不是取模）
        self.assertEqual(PV.rgb_to_hex([300, -20, 128]), "#ff0080")
        # 小數 int() 截斷，不是四捨五入
        self.assertEqual(PV.rgb_to_hex([127.9, 0.4, 255]), "#7f00ff")
        # 壞輸入一律白
        for bad in (None, "abc", 123, [1, 2], [], {}):
            self.assertEqual(PV.rgb_to_hex(bad), "#FFFFFF", repr(bad))

    # ---- board_has_transparency ---------------------------------------
    def test_board_has_transparency_20_percent_threshold(self):
        opaque = self._make_board(self._case_path("opaque.png"))
        self.assertFalse(PV.board_has_transparency(opaque))

        # 100x100 剛好 20% 透明 → 不算（判據是嚴格大於 0.2）
        exact = self._make_board(self._case_path("exact20.png"), size=(100, 100), transparent_rows=20)
        self.assertFalse(PV.board_has_transparency(exact))
        # 多一個透明像素 → 過門檻
        over = self._case_path("over20.png")
        with Image.open(exact) as im:
            bigger = im.copy()
        ImageDraw.Draw(bigger).rectangle([0, 20, 0, 20], fill=(0, 0, 0, 0))
        bigger.save(over, format="PNG")
        self.assertTrue(PV.board_has_transparency(over))

        half = self._make_board(self._case_path("half.png"), transparent_rows=540)
        self.assertTrue(PV.board_has_transparency(half))
        ten = self._make_board(self._case_path("ten.png"), transparent_rows=108)
        self.assertFalse(PV.board_has_transparency(ten))

        # 只有 RGBA/LA 才算；RGB 板永遠沒有洞
        rgb_path = self._case_path("rgb.png")
        Image.new("RGB", (64, 64), (1, 2, 3)).save(rgb_path, format="PNG")
        self.assertFalse(PV.board_has_transparency(rgb_path))

        self.assertFalse(PV.board_has_transparency(None))
        self.assertFalse(PV.board_has_transparency(""))
        self.assertFalse(PV.board_has_transparency(self._case_path("missing.png")))

    def test_board_has_transparency_resolves_save_relative_path(self):
        """存檔內的相對路徑（b30_datas\\...）要錨在 DATA_ROOT，不吃 cwd。"""
        board_rel = os.path.join("b30_datas", "player", "x", "images", "background", "board.png")
        board_abs = os.path.join(self.data_root, board_rel)
        os.makedirs(os.path.dirname(board_abs))
        self._make_board(board_abs, transparent_rows=540)
        self.assertTrue(PV.board_has_transparency(board_rel.replace("/", "\\")))
        self.assertTrue(PV.board_has_transparency(board_abs))

    # ---- bg_frame_rgba -------------------------------------------------
    def test_bg_frame_rgba_none_when_no_assets(self):
        # 沒主題底圖、也沒有 bg.mp4 → None，不炸
        self.assertIsNone(PV.bg_frame_rgba(None))
        self.assertIsNone(PV.bg_frame_rgba({"themes": "default"}))
        self.assertIsNone(PV.bg_frame_rgba({"themes": "no_such_theme"}))

    def test_bg_frame_rgba_uses_theme_background(self):
        self._make_theme_background("mmj", size=(640, 360))
        frame = PV.bg_frame_rgba({"themes": "custom_mmj"})
        self.assertIsNotNone(frame)
        self.assertEqual(frame.mode, "RGBA")
        self.assertEqual(frame.size, (1920, 1080))
        # custom_ 前綴剝掉後對到 mmj 目錄；沒這張圖的 default 仍走 bg.mp4 → None
        self.assertIsNone(PV.bg_frame_rgba({"themes": "default"}))
        # 尺寸照呼叫端
        self.assertEqual(PV.bg_frame_rgba({"themes": "mmj"}, width=320, height=180).size, (320, 180))

    # ---- 影片抽幀 / 貼圖編碼 -------------------------------------------
    def test_extract_video_frame_bytes_missing_file_returns_none(self):
        # 沒有 ffmpeg 也要安全：檔案不存在就是 None（不呼叫 ffmpeg）
        self.assertIsNone(PV.extract_video_frame_bytes("", 0))
        self.assertIsNone(PV.extract_video_frame_bytes(self._case_path("missing.mp4"), 5))
        self.assertIsNone(PV.extract_video_frame_bytes(
            self._case_path("missing.mp4"), 3, mtime=123.0))
        # 存檔內相對路徑同樣適用
        self.assertIsNone(PV.extract_video_frame_bytes("videos\\downloads\\missing.mp4", 0))

    def test_encode_overlay_layer_data_url(self):
        src = self._case_path("overlay.png")
        im = Image.new("RGBA", (800, 400), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle([200, 100, 599, 299], fill=(200, 30, 40, 255))
        im.save(src, format="PNG")

        url = PV.encode_overlay_layer_data_url(src, max_w=200)
        self.assertTrue(url.startswith("data:image/png;base64,"))
        raw = base64.b64decode(url.split(",", 1)[1])
        with Image.open(BytesIO(raw)) as out:
            self.assertEqual(out.mode, "RGBA")
            self.assertEqual(out.size, (200, 100))
            # 透明度要保留（左上角是透明洞）
            self.assertLess(out.getpixel((0, 0))[3], 20)

        self.assertIsNone(PV.encode_overlay_layer_data_url(self._case_path("missing.png")))
        self.assertIsNone(PV.encode_overlay_layer_data_url(""))

    # ---- compose_program_frame：main ----------------------------------
    def test_compose_main_returns_jpeg_with_max_width(self):
        board = self._make_board(self._case_path("board.png"))
        item = {
            "id": 1, "clip_id": "New_1", "main_image": board,
            "video": self._case_path("missing.mp4"),
            "duration": 10, "start": 46, "end": 56, "text": "",
            "overlay_images": [],
        }
        jpeg, w, h = PV.compose_program_frame(item, "main", {"themes": "default"}, "", max_w=480)
        self.assertTrue(jpeg.startswith(JPEG_MAGIC))
        self.assertEqual((w, h), (480, 270))
        self.assertGreater(len(jpeg), 1000)

        # 預設 max_w=960；preview_sec 也吃
        jpeg2, w2, h2 = PV.compose_program_frame(item, "main", None, "", preview_sec=0)
        self.assertTrue(jpeg2.startswith(JPEG_MAGIC))
        self.assertEqual((w2, h2), (960, 540))

    def test_compose_main_resolves_save_relative_media(self):
        """同一張板：相對路徑（DATA_ROOT 下）與絕對路徑要合出同一張圖。"""
        board_rel = os.path.join("b30_datas", "player", "x", "images", "background", "board.png")
        board_abs = os.path.join(self.data_root, board_rel)
        os.makedirs(os.path.dirname(board_abs))
        self._make_board(board_abs)
        base = {"id": 1, "video": self._case_path("missing.mp4"), "duration": 10,
                "start": 3, "overlay_images": []}
        rel_jpeg, rel_w, rel_h = PV.compose_program_frame(
            dict(base, main_image=board_rel.replace("/", "\\")), "main", None, "", max_w=320)
        abs_jpeg, abs_w, abs_h = PV.compose_program_frame(
            dict(base, main_image=board_abs), "main", None, "", max_w=320)
        self.assertEqual((rel_w, rel_h), (320, 180))
        self.assertEqual((abs_w, abs_h), (320, 180))
        self.assertEqual(rel_jpeg, abs_jpeg)

    def test_compose_main_with_transparent_board(self):
        board = self._make_board(self._case_path("holes.png"), transparent_rows=540)
        item = {"id": 2, "main_image": board, "video": self._case_path("missing.mp4"),
                "duration": 10, "start": 10, "overlay_images": []}
        jpeg, w, h = PV.compose_program_frame(item, "main", None, "", max_w=480)
        self.assertTrue(jpeg.startswith(JPEG_MAGIC))
        self.assertEqual((w, h), (480, 270))

    # ---- compose_program_frame：intro ---------------------------------
    def test_compose_intro_with_text_returns_jpeg(self):
        if not self.font_ok:
            self.skipTest(f"缺少隨包字體 assets/fonts/{FONT_NAME}")
        self._make_theme_background("smoke")
        item = {"id": "intro_1", "duration": 10, "text": "", "bg_page": False,
                "no_overlay": False, "no_sound": False}
        cfg = {"themes": "smoke"}
        jpeg, w, h = PV.compose_program_frame(item, "intro", cfg, "片頭文字 123", max_w=480)
        self.assertTrue(jpeg.startswith(JPEG_MAGIC))
        self.assertEqual((w, h), (480, 270))
        self.assertGreater(len(jpeg), 1000)

        # 沒文字也要能合成（純底圖那一幀）
        jpeg2, w2, h2 = PV.compose_program_frame(item, "intro", cfg, "", max_w=480)
        self.assertTrue(jpeg2.startswith(JPEG_MAGIC))
        self.assertEqual((w2, h2), (480, 270))

    # ---- 樣式配置 -----------------------------------------------------
    def test_load_style_config_safe_on_missing_or_broken(self):
        valid = self._case_path("customization.json")
        data = {"themes": "mmj", "darkness": -0.2,
                "position": {"video": {"overlay": [0.1, 0.2]}}}
        with open(valid, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        self.assertEqual(PV.load_style_config(valid), data)

        broken = self._case_path("broken.json")
        with open(broken, "w", encoding="utf-8") as f:
            f.write("{ not json ")
        self.assertEqual(PV.load_style_config(broken), {})

        not_mapping = self._case_path("list.json")
        with open(not_mapping, "w", encoding="utf-8") as f:
            json.dump([1, 2, 3], f)
        self.assertEqual(PV.load_style_config(not_mapping), {})

        self.assertEqual(PV.load_style_config(self._case_path("missing.json")), {})
        self.assertEqual(PV.load_style_config(None), {})
        self.assertEqual(PV.load_style_config(""), {})

    def test_load_style_config_resolves_save_relative_path(self):
        save_dir = os.path.join(self.data_root, "b30_datas", "player", "x")
        os.makedirs(save_dir)
        path = os.path.join(save_dir, "customization.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"themes": "default"}, f)
        self.assertEqual(
            PV.load_style_config("b30_datas\\player\\x\\customization.json"),
            {"themes": "default"})

    def test_base_render_config_defaults_and_overrides(self):
        params, ratio = PV.base_render_config(None, "main")
        self.assertEqual(params["width"], 436)
        self.assertEqual(params["font_size"], 29)
        self.assertEqual(ratio, (0.748, 0.139))
        self.assertIsNone(params["stroke_color"])
        self.assertEqual(params["stroke_width"], 0)
        self.assertEqual(params["horizontal_align"], "left")
        self.assertEqual(params["vertical_align"], "top")
        self.assertTrue(os.path.isabs(params["font_path"]))

        intro_params, intro_ratio = PV.base_render_config(None, "intro")
        self.assertEqual(intro_params["width"], 1080)
        self.assertEqual(intro_params["font_size"], 44)
        self.assertEqual(intro_ratio, (0.155, 0.09))

        cfg = {
            "position": {"video": {"content": [0.5, 0.25], "intro": [0.1, 0.2]}},
            "styleConfig": {
                "content": {
                    "size": 40, "color": [300, -5, 128],
                    "stroke": {"enable": True, "color": [0, 0, 0], "width": 3},
                },
                "intro": {"color": [1, 2, 3]},
            },
            "layoutConfig": {
                "content": {
                    "width": 500, "padding": [1, 2, 3, 4], "lineSpacing": 12,
                    "AlignConfig": {"horizontal": "center", "vertical": "bottom"},
                    "autoHeight": False,
                },
            },
        }
        over, over_ratio = PV.base_render_config(cfg, "main")
        self.assertEqual(over["font_size"], 40)
        self.assertEqual(over["color"], "#ff0080")
        self.assertEqual(over["stroke_color"], "#000000")
        self.assertEqual(over["stroke_width"], 3)
        self.assertEqual(over["width"], 500)
        self.assertEqual(over["padding"], (1, 2, 3, 4))
        self.assertEqual(over["line_spacing"], 12)
        self.assertEqual(over["horizontal_align"], "center")
        self.assertEqual(over["vertical_align"], "bottom")
        self.assertFalse(over["auto_height"])
        self.assertEqual(over_ratio, (0.5, 0.25))


class PreviewBoundaryTest(unittest.TestCase):
    """守門：preview 留在 core 邊界內（不 import UI/舊 utils），公開 API 名字固定。"""

    def test_preview_has_no_forbidden_imports(self):
        path = os.path.join(APP_ROOT, "core", "preview.py")
        with open(path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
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
        self.assertEqual(roots & {"streamlit", "nicegui", "utils"}, set())
        self.assertIn("core", roots)

    def test_public_api_names(self):
        for name in (
            "board_has_transparency", "rgb_to_hex", "extract_video_frame_bytes",
            "encode_overlay_layer_data_url", "bg_frame_rgba", "base_render_config",
            "compose_program_frame", "load_style_config",
        ):
            self.assertTrue(callable(getattr(PV, name, None)), name)


if __name__ == "__main__":
    unittest.main()
