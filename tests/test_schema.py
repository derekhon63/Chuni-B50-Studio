"""core/schema.py 的契約測試：型別／驗證／入口把關。

原則：fixture 的形狀全部從 2026-12-08 真實存檔逐鍵抄下來；用 tempfile 或唯讀真實檔，
不寫真實存檔。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import schema  # noqa: E402
from core.contracts import CoreError  # noqa: E402
from core.paths import DATA_ROOT  # noqa: E402
from core import timeline_ops as TLO  # noqa: E402


def _main_clip(**over):
    clip = {
        "id": 2829, "clip_id": "New_19", "song_name": "Daydreama", "artist": "HiTECH NINJA",
        "level_cn": 14.6, "level_jp": 14.6, "level_int": 14.6, "level": 14.6, "level_next": 14.6,
        "level_index": 3, "score": 941617, "rating": 12.59702,
        "full_combo": None, "full_chain": None,
        "main_image": "b30_datas/player/20261208_193404/images/background/New_19.png",
        "full_image": None, "video": "videos/downloads/2829-MASTER.mp4",
        "duration": 10, "start": 46, "end": 56, "text": "", "overlay_images": [],
    }
    clip.update(over)
    return clip


def _oped_clip(**over):
    clip = {"id": "intro_1", "duration": 10, "text": "1234567", "bg_page": False,
            "no_overlay": False, "no_sound": False, "full_image": "", "overlay_images": []}
    clip.update(over)
    return clip


def _video_config():
    return {"intro": [_oped_clip()], "ending": [_oped_clip(id="ending_1", text="ED")],
            "main": [_main_clip()]}


def _manifest():
    return {
        "schema": 1,
        "sources": {"b30_raw.json": 1796729645.03, "theme": "default"},
        "artifacts": {"cards": {"count": 49, "stale": 0, "total": 49},
                      "videos": {"count": 49, "total": 49},
                      "edit": "missing", "export": "missing",
                      "versions": ["CN", "JP"], "theme": "default"},
        "songs": {"Best_1": {"card": "ok", "video": "ok", "video_label": "✅ 已缓存",
                             "card_at": "2026-12-08T20:31:05",
                             "video_at": "2026-12-08T20:31:23"}},
    }


class SchemaShapesTest(unittest.TestCase):
    def test_video_config_ok(self):
        self.assertEqual(schema.validate_video_config(_video_config()), [])

    def test_video_config_missing_section(self):
        cfg = _video_config()
        del cfg["ending"]
        errors = schema.validate_video_config(cfg)
        self.assertTrue(any("ending" in e for e in errors))

    def test_video_config_wrong_types(self):
        cfg = _video_config()
        cfg["main"][0]["duration"] = "ten"
        cfg["intro"][0]["id"] = 3
        errors = schema.validate_video_config(cfg)
        self.assertTrue(any("duration" in e for e in errors))
        self.assertTrue(any("id" in e for e in errors))

    def test_video_config_root_type(self):
        self.assertTrue(schema.validate_video_config([]))

    def test_save_meta(self):
        meta = {"schema": 1, "server": "lxns", "region": "CN",
                "region_source": "build", "created": "2026-12-08T19:34:05"}
        self.assertEqual(schema.validate_save_meta(meta), [])
        self.assertTrue(schema.validate_save_meta({"schema": 2}))
        self.assertTrue(schema.validate_save_meta({"region": 1}))

    def test_manifest(self):
        self.assertEqual(schema.validate_manifest(_manifest()), [])
        self.assertTrue(schema.validate_manifest({"schema": 9}))
        self.assertTrue(schema.validate_manifest({"songs": []}))

    def test_customization(self):
        cfg = {"themes": "default", "darkness": -0.25,
               "position": {"video": {"height": 668}},
               "styleConfig": {"content": {"font": "X.OTF", "size": 32}},
               "layoutConfig": {"content": {"width": 406}}}
        self.assertEqual(schema.validate_customization(cfg), [])
        self.assertTrue(schema.validate_customization({"themes": 1}))
        self.assertTrue(schema.validate_customization([]))

    def test_b30_records(self):
        records = [{"clip_id": "Best_1", "id": 2829, "song_name": "Daydreama",
                    "score": 941617, "rating": 12.59, "level_index": 3}]
        self.assertEqual(schema.validate_b30_records(records), [])
        self.assertTrue(schema.validate_b30_records([{"level_index": 3}]))
        self.assertTrue(schema.validate_b30_records({"x": 1}))


class EntryPointTest(unittest.TestCase):
    def test_parse_video_config_raises_core_error(self):
        with self.assertRaises(CoreError) as ctx:
            schema.parse_video_config({"main": "not-a-list"})
        self.assertEqual(ctx.exception.code, "video_config_invalid")

    def test_parse_manifest_raises_core_error(self):
        with self.assertRaises(CoreError) as ctx:
            schema.parse_manifest({"schema": 2})
        self.assertEqual(ctx.exception.code, "manifest_invalid")

    def test_timeline_load_validates(self):
        tmp = tempfile.mkdtemp(prefix="schema_ut_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "video_configs.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(_video_config(), f, ensure_ascii=False)
        cfg = TLO.load_video_config(path)
        self.assertEqual(len(cfg["main"]), 1)

        bad = os.path.join(tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            json.dump({"main": "oops"}, f)
        with self.assertRaises(CoreError) as ctx:
            TLO.load_video_config(bad)
        self.assertEqual(ctx.exception.code, "video_config_invalid")

    def test_timeline_save_validates(self):
        tmp = tempfile.mkdtemp(prefix="schema_ut_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "video_configs.json")
        TLO.save_video_config(path, _video_config())
        self.assertTrue(os.path.isfile(path))
        with self.assertRaises(CoreError):
            TLO.save_video_config(path, {"main": 1})


class RealSaveTest(unittest.TestCase):
    """對真實存檔跑一次驗證（唯讀）；資料根不在時跳過。"""

    def test_real_save_files_validate(self):
        save_dir = os.path.join(DATA_ROOT, "b30_datas", "player", "20261208_193404")
        if not os.path.isdir(save_dir):
            self.skipTest(f"找不到真實存檔：{save_dir}")

        def _load(name):
            with open(os.path.join(save_dir, name), "r", encoding="utf-8") as f:
                return json.load(f)

        self.assertEqual(schema.validate_video_config(_load("video_configs.json")), [])
        self.assertEqual(schema.validate_save_meta(_load("save_meta.json")), [])
        manifest = _load("save_manifest.json")
        self.assertEqual(schema.validate_manifest(manifest), [])
        self.assertEqual(manifest["schema"], schema.MANIFEST_SCHEMA)


if __name__ == "__main__":
    unittest.main()
