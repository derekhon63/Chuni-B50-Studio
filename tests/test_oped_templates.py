"""片頭／片尾結構化模板單測（5 套模板渲染、存檔讀寫、預覽與出片整合）。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest

from PIL import Image

from core import clip_edit_ops, oped_templates, preview
from core.contracts import CoreError
from core.image_utils import render_all_images


class OpedTemplatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.video_cfg = os.path.join(self.root, "video_configs.json")
        self.data_file = os.path.join(self.root, "b30_config.json")
        self.meta_file = os.path.join(self.root, "save_meta.json")
        self.image_dir = os.path.join(self.root, "images")
        os.makedirs(self.image_dir, exist_ok=True)

        # 建立一張透明去背自訂貼圖（模擬參考圖右欄的去背 PNG）
        self.custom_png = os.path.join(self.root, "sticker.png")
        st = Image.new("RGBA", (180, 120), (0, 0, 0, 0))
        for x in range(30, 150):
            for y in range(20, 100):
                st.putpixel((x, y), (40, 160, 240, 255))
        st.save(self.custom_png)

        with open(self.video_cfg, "w", encoding="utf-8") as f:
            json.dump({
                "intro": [{"id": "intro_1", "duration": 6, "text": ""}],
                "main": [{
                    "id": 3, "clip_id": "Best_1", "song_name": "B.B.K.K.B.K.K.",
                    "artist": "nora2r", "level_index": 3, "score": 1008000, "rating": 16.5,
                    "duration": 10, "start": 0, "end": 10, "text": "",
                }],
                "ending": [{"id": "ending_1", "duration": 6, "text": ""}],
            }, f, ensure_ascii=False)

        with open(self.data_file, "w", encoding="utf-8") as f:
            json.dump([
                {"clip_id": "Best_1", "rating": 16.5},
                {"clip_id": "Best_2", "rating": 16.3},
                {"clip_id": "New_1", "rating": 16.8},
            ], f, ensure_ascii=False)

        with open(self.meta_file, "w", encoding="utf-8") as f:
            json.dump({"region": "JP", "username": "TesterA"}, f, ensure_ascii=False)

        self.paths = {
            "video_config": self.video_cfg,
            "data_file": self.data_file,
            "meta_file": self.meta_file,
            "image_dir": self.image_dir,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_five_templates_render_1920x1080_non_empty(self):
        style_cfg = preview.load_style_config(None)
        palette = oped_templates._extract_theme_palette(style_cfg)
        self.assertTrue(os.path.exists(palette["font_path"]), f"字體路徑應存在：{palette['font_path']}")
        for kind in oped_templates.TEMPLATE_KINDS:
            tpl = oped_templates.default_template_data(kind, self.paths)
            if kind == "two_col_showcase":
                tpl["right_items"][0] = {
                    "image_kind": "file",
                    "image_path": self.custom_png,
                    "label": "大量雅迪",
                }
            img = oped_templates.render_oped_template(tpl, style_cfg, allow_fetch=False)
            self.assertIsNotNone(img, kind)
            self.assertEqual(img.size, (1920, 1080), kind)
            self.assertEqual(img.mode, "RGBA", kind)
            self.assertIsNotNone(img.getbbox(), f"{kind} 渲染結果不應為全透明")

    def test_prefill_player_overview_reads_save_stats(self):
        data = oped_templates.prefill_player_overview(self.paths)
        self.assertEqual(data["player_name"], "TesterA")
        self.assertEqual(data["region"], "JP")
        self.assertEqual(data["b30_avg"], "16.4000")
        self.assertEqual(data["n20_avg"], "16.8000")

    def test_set_oped_template_persists_and_clears(self):
        tpl = oped_templates.default_template_data("two_col_showcase")
        res = clip_edit_ops.set_oped_template(self.paths, "intro", "intro_1", tpl)
        self.assertEqual(res["oped_template"]["kind"], "two_col_showcase")

        detail = clip_edit_ops.get_clip_detail(self.paths, "intro", "intro_1")
        self.assertEqual(detail["oped_template"]["kind"], "two_col_showcase")

        # 主軌不允許套用片頭／片尾模板
        with self.assertRaises(CoreError):
            clip_edit_ops.set_oped_template(self.paths, "main", "Best_1", tpl)

        # 傳 None 清除模板
        cleared = clip_edit_ops.set_oped_template(self.paths, "intro", "intro_1", None)
        self.assertIsNone(cleared["oped_template"])
        detail2 = clip_edit_ops.get_clip_detail(self.paths, "intro", "intro_1")
        self.assertIsNone(detail2["oped_template"])

    def test_preview_compose_program_frame_with_template(self):
        style_cfg = preview.load_style_config(None)
        item = {
            "id": "intro_1",
            "duration": 6,
            "text": "",
            "oped_template": oped_templates.default_template_data("credits_list"),
        }
        jpeg, w, h = preview.compose_program_frame(item, "intro", style_cfg, "", max_w=960)
        self.assertGreater(len(jpeg), 2000)
        self.assertEqual(w, 960)
        self.assertGreater(h, 400)

    def test_render_all_images_exports_fullbg_for_template_with_empty_text(self):
        tpl = oped_templates.default_template_data("credits_list")
        clip_edit_ops.set_oped_template(self.paths, "intro", "intro_1", tpl)
        style_path = os.path.join("assets", "themes", "default.json")
        res = render_all_images(self.video_cfg, style_path, self.paths, force_regen=True)
        self.assertTrue(res)

        out_png = os.path.join(self.image_dir, "fullbg", "intro_1.png")
        self.assertTrue(os.path.exists(out_png), "應為啟用模板的 intro_1 產出 fullbg PNG")
        with open(self.video_cfg, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertTrue(saved["intro"][0].get("full_image"), "video_configs.json 應寫回 full_image")

    def test_search_songs_for_template_finds_known_song(self):
        hits = oped_templates.search_songs_for_template("B.B.K.K.B.K.K.", limit=5)
        self.assertTrue(any("B.B.K.K.B.K.K." in h["title"] for h in hits))

    def test_get_template_preview_data_url_for_all_kinds(self):
        style_cfg = preview.load_style_config(None)
        for kind in ("none", *oped_templates.TEMPLATE_KINDS):
            url = oped_templates.get_template_preview_data_url(kind, style_cfg, width=240)
            self.assertTrue(url.startswith("data:image/jpeg;base64,"), kind)
            self.assertGreater(len(url), 500, kind)


if __name__ == "__main__":
    unittest.main()
