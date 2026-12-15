"""`core.sheet_constant_sync` 香港 OSS 鏡像優先與原站回退的離線契約測試。

全部用假 `urllib.request.urlopen` 路由，不依賴外網；每個案例各自使用
工作區 `_tmp/` 下的獨立目錄，不碰真實 `music_datasets/`。
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import sheet_constant_sync as SCS  # noqa: E402

DEFAULT_MIRROR = "https://chuni-data-mirror.oss-cn-hongkong.aliyuncs.com/chunithm/"
CUSTOM_MIRROR = "https://mirror.example.test/custom/"
TMP_ROOT = os.path.join(APP_ROOT, "_tmp")


@contextlib.contextmanager
def _temp_dir(prefix):
    """在工作區 `_tmp/` 下開唯一目錄（沙箱下 tempfile 目錄 ACL 會拒絕寫入）。"""
    os.makedirs(TMP_ROOT, exist_ok=True)
    path = os.path.join(TMP_ROOT, f"{prefix}{os.getpid()}_{os.urandom(4).hex()}")
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


class _FakeResponse:
    def __init__(self, body, status=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
        elif not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


@contextlib.contextmanager
def _mirror_env(value):
    old = os.environ.get("CHUGEN_MIRROR_URL")
    if value is None:
        os.environ.pop("CHUGEN_MIRROR_URL", None)
    else:
        os.environ["CHUGEN_MIRROR_URL"] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("CHUGEN_MIRROR_URL", None)
        else:
            os.environ["CHUGEN_MIRROR_URL"] = old


def _mirror_fixtures(base=DEFAULT_MIRROR):
    manifest = {
        "updated_at": "2026-12-15T15:29:30Z",
        "jp_version": "XVERSE PLUS",
        "int_version": "XVERSE",
        "same_version": False,
    }
    jp_songs = [
        {
            "meta": {
                "id": "idA",
                "title": "Song A",
                "genre": "GAME",
                "artist": "Artist A",
                "release": "2025-01-01",
                "bpm": 150,
                "img": "hashA",
                "idx": "101",
            },
            "data": {
                "BAS": {"level": 4, "const": 4.0, "maxcombo": 100, "is_const_unknown": 0},
                "MAS": {"level": 14, "const": 13.9, "maxcombo": 900, "is_const_unknown": 0},
                "ULT": {"level": 15, "const": 15.0, "maxcombo": 1000, "is_const_unknown": 0},
            },
        },
        {
            "meta": {
                "id": "idB",
                "title": "Song B",
                "genre": "POPS",
                "artist": "Artist B",
                "release": "2026-01-02",
                "bpm": 180,
                "img": "hashB",
                "idx": "102",
                "version": "XVERSE PLUS",
            },
            "data": {
                "BAS": {"level": 3, "const": 3.0, "maxcombo": 80, "is_const_unknown": 0},
                "MAS": {"level": 13, "const": 13.0, "maxcombo": 700, "is_const_unknown": 0},
            },
        },
    ]
    constants = {
        "source": "kichi2004+chunisupport",
        "jp_version": "XVERSE PLUS",
        "int_version": "XVERSE",
        "same_version": False,
        "prev_col": "XVERSE",
        "curr_col": "XVERSE PLUS",
        "versions": [
            {"id": 1, "name": "XVERSE", "tag": "XVERSE", "releaseDate": "2025-01-01"},
            {"id": 2, "name": "XVERSE PLUS", "tag": "XVERSE+", "releaseDate": "2025-06-01"},
        ],
        "prev_map": {
            "Song A": {"BAS": 4.0, "MAS": 14.1, "ULT": 15.0},
            "Song B": {"BAS": 3.0, "MAS": 13.0},
            "Song New": {"EXP": 10.0},
        },
        "curr_map": {
            "Song A": {"BAS": 4.0, "MAS": 14.2},
            "Song B": {"BAS": 3.0, "MAS": 13.0},
            "Song New": {"EXP": 10.5},
        },
        "changes": [
            {
                "title": "Song A",
                "diff": "MAS",
                "from_ver": "XVERSE",
                "to_ver": "XVERSE PLUS",
                "old_const": 14.1,
                "new_const": 14.2,
                "delta": 0.1,
            }
        ],
    }
    return {
        base + "manifest.json": manifest,
        base + "jp_songs_info.json": jp_songs,
        base + "sheet_constants.json": constants,
    }


def _origin_fixtures():
    origin_songs = [
        {
            "meta": {
                "id": "idA",
                "title": "Song A",
                "genre": "GAME",
                "artist": "Artist A",
                "release": "2025-01-01",
                "bpm": 150,
                "img": "hashA",
                "idx": "101",
            },
            "data": {
                "BAS": {"level": 4, "const": 4.0, "maxcombo": 100, "is_const_unknown": 0},
                "MAS": {"level": 14, "const": 14.0, "maxcombo": 900, "is_const_unknown": 0},
            },
        }
    ]
    nuxt = [
        {
            "from": "XVERSE",
            "to": "XVERSE PLUS",
            "rows": [
                {
                    "title": "Song A",
                    "difficulty": "MAS",
                    "genre": "GAME",
                    "oldConstant": 14.1,
                    "newConstant": 14.2,
                }
            ],
            "versions": [
                {"id": 1, "name": "XVERSE", "releaseDate": "2025-01-01"},
                {"id": 2, "name": "XVERSE PLUS", "releaseDate": "2025-06-01"},
            ],
        }
    ]
    return {
        SCS.JP_OFFICIAL_URL: "<html><head><title>CHUNITHM XVERSE PLUS</title></head></html>",
        SCS.INT_OFFICIAL_URL: (
            "<html><body>The New Elements in CHUNITHM XVERSE "
            "International Version</body></html>"
        ),
        SCS.CHUNIREC_JP_URL: origin_songs,
        SCS.KICHI_CHANGES_URL: (
            '<html><script id="__NUXT_DATA__">'
            + json.dumps(nuxt, ensure_ascii=False)
            + "</script></html>"
        ),
    }


def _router(routes, requested):
    def fake_urlopen(req, timeout=None):
        url = getattr(req, "full_url", req)
        requested.append(url)
        if url not in routes:
            raise AssertionError(f"未預期的 URL 請求: {url}")
        value = routes[url]
        if isinstance(value, BaseException):
            raise value
        if isinstance(value, _FakeResponse):
            return value
        return _FakeResponse(value, status=200)

    return fake_urlopen


def _write_existing_jp(base_dir):
    music_dir = os.path.join(base_dir, "music_datasets")
    os.makedirs(music_dir, exist_ok=True)
    existing_jp = [
        {
            "meta": {
                "id": "idA",
                "idx": "101",
                "title": "Song A",
                "artist": "Artist A",
                "genre": "GAME",
                "img": "hashA",
                "bpm": 150,
                "release": "2025-01-01",
                "version": "XVERSE",
            },
            "data": {
                "BASIC": {"level": 4, "const": 4.0, "maxcombo": 100, "is_const_unknown": 0},
                "MASTER": {"level": 14, "const": 13.9, "maxcombo": 900, "is_const_unknown": 0},
                "ULTIMA": {"level": 15, "const": 15.0, "maxcombo": 1000, "is_const_unknown": 0},
            },
            "aliases": ["Alias A"],
        }
    ]
    with open(os.path.join(music_dir, "jp_songs_info.json"), "w", encoding="utf-8") as f:
        json.dump(existing_jp, f, ensure_ascii=False)
    existing_intl = [
        {
            "id": "101",
            "title": "Song A",
            "artist": "Artist A",
            "difficulty": {"BASIC": "4.0", "MASTER": "14.0"},
            "genre": "GAME",
            "version": "XVERSE",
            "bpm": "150",
            "note_designers": {"MASTER": "Designer"},
        }
    ]
    with open(os.path.join(music_dir, "intl_songs_info.json"), "w", encoding="utf-8") as f:
        json.dump(existing_intl, f, ensure_ascii=False)


def _read_json(base_dir, name):
    with open(os.path.join(base_dir, "music_datasets", name), encoding="utf-8") as f:
        return json.load(f)


class MirrorSyncTest(unittest.TestCase):
    def test_mirror_success_uses_only_mirror_and_keeps_local_formats(self):
        with _temp_dir("mirror_sync_ok_") as base_dir, _mirror_env(None):
            _write_existing_jp(base_dir)
            requested = []
            routes = _mirror_fixtures()
            with mock.patch("urllib.request.urlopen", _router(routes, requested)):
                meta = SCS.sync_constants_from_sheet(base_dir=base_dir)

            expected_urls = [
                DEFAULT_MIRROR + "manifest.json",
                DEFAULT_MIRROR + "jp_songs_info.json",
                DEFAULT_MIRROR + "sheet_constants.json",
            ]
            self.assertEqual(requested, expected_urls)
            self.assertTrue(all(url.startswith(DEFAULT_MIRROR) for url in requested))
            for forbidden in (
                SCS.JP_OFFICIAL_URL,
                SCS.INT_OFFICIAL_URL,
                SCS.CHUNIREC_JP_URL,
                SCS.KICHI_CHANGES_URL,
                "docs.google.com",
            ):
                self.assertFalse(any(forbidden in url for url in requested), forbidden)

            self.assertIs(meta["mirror_used"], True)
            self.assertEqual(meta["mirror_url"], DEFAULT_MIRROR)
            self.assertEqual(meta["mirror_fallback_reason"], "")
            self.assertEqual(meta["errors"], [])
            self.assertEqual(meta["jp_version"], "XVERSE PLUS")
            self.assertEqual(meta["int_version"], "XVERSE")
            self.assertIs(meta["same_version"], False)
            self.assertEqual(meta["sheet_prev_col"], "XVERSE")
            self.assertEqual(meta["sheet_curr_col"], "XVERSE PLUS")
            self.assertEqual(meta["jp_col_used"], "XVERSE PLUS")
            self.assertEqual(meta["int_col_used"], "XVERSE")
            self.assertEqual(meta["jp_source"], "mirror")
            self.assertEqual(meta["int_source"], "mirror")
            self.assertEqual(meta["tabs_parsed"], ["mirror:XVERSE->XVERSE PLUS"])

            jp_songs = _read_json(base_dir, "jp_songs_info.json")
            by_title = {s["meta"]["title"]: s for s in jp_songs}
            self.assertEqual(by_title["Song A"]["meta"]["id"], "idA")
            self.assertEqual(by_title["Song A"]["meta"]["version"], "XVERSE")
            self.assertEqual(by_title["Song A"]["aliases"], ["Alias A"])
            data_a = by_title["Song A"]["data"]
            self.assertTrue(
                set(data_a).issubset({"BASIC", "ADVANCED", "EXPERT", "MASTER", "ULTIMA"})
            )
            self.assertIn("BASIC", data_a)
            self.assertIn("MASTER", data_a)
            self.assertIn("ULTIMA", data_a)
            self.assertNotIn("BAS", data_a)
            self.assertAlmostEqual(data_a["MASTER"]["const"], 14.2)
            self.assertAlmostEqual(data_a["ULTIMA"]["const"], 15.0)
            self.assertEqual(by_title["Song B"]["meta"]["version"], "XVERSE PLUS")
            self.assertIn("BASIC", by_title["Song B"]["data"])
            self.assertIn("MASTER", by_title["Song B"]["data"])
            self.assertIn("Song New", by_title)
            self.assertTrue(by_title["Song New"]["meta"]["id"].startswith("sheet_"))
            self.assertIn("EXPERT", by_title["Song New"]["data"])
            self.assertAlmostEqual(by_title["Song New"]["data"]["EXPERT"]["const"], 10.5)

            intl_songs = _read_json(base_dir, "intl_songs_info.json")
            intl_by_title = {s["title"]: s for s in intl_songs}
            song_a_intl = intl_by_title["Song A"]
            self.assertEqual(song_a_intl["id"], "101")
            self.assertEqual(song_a_intl["note_designers"], {"MASTER": "Designer"})
            self.assertEqual(song_a_intl["bpm"], "150")
            self.assertEqual(song_a_intl["difficulty"]["BASIC"], "4.0")
            self.assertEqual(song_a_intl["difficulty"]["MASTER"], "14.1")
            self.assertEqual(song_a_intl["difficulty"]["ULTIMA"], "15.0")
            for title in ("Song B", "Song New"):
                entry = intl_by_title[title]
                self.assertTrue(
                    {"id", "title", "artist", "difficulty", "genre", "version", "bpm", "note_designers"}
                    .issubset(entry.keys())
                )
                self.assertIsInstance(entry["note_designers"], dict)
            self.assertEqual(intl_by_title["Song B"]["difficulty"]["MASTER"], "13.0")
            self.assertEqual(intl_by_title["Song New"]["difficulty"]["EXPERT"], "10.0")

            override = _read_json(base_dir, "level_override.json")
            self.assertAlmostEqual(override["Song A"]["MASTER"], 14.2)
            self.assertAlmostEqual(override["Song A"]["BASIC"], 4.0)
            self.assertAlmostEqual(override["Song New"]["EXPERT"], 10.5)
            self.assertNotIn("MAS", override["Song A"])

            history = _read_json(base_dir, "const_history.json")
            entries = history["Song A"]["MASTER"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["from_ver"], "XVERSE")
            self.assertEqual(entries[0]["to_ver"], "XVERSE PLUS")
            self.assertAlmostEqual(entries[0]["from"], 14.1)
            self.assertAlmostEqual(entries[0]["to"], 14.2)
            self.assertAlmostEqual(entries[0]["delta"], 0.1)

            saved_meta = _read_json(base_dir, "sheet_sync_meta.json")
            self.assertEqual(saved_meta, meta)

    def test_mirror_failure_falls_back_to_origin_and_records_reason(self):
        mirror_urls = (DEFAULT_MIRROR + "manifest.json",)
        modes = {
            "network": OSError("mirror unreachable"),
            "http500": _FakeResponse("server error", status=500),
            "bad_json": _FakeResponse("not-json", status=200),
        }

        for name, mirror_behavior in modes.items():
            with self.subTest(mode=name), _temp_dir("mirror_sync_fb_") as base_dir, _mirror_env(None):
                requested = []
                routes = _origin_fixtures()
                routes.update({url: mirror_behavior for url in mirror_urls})

                def fake_urlopen(req, timeout=None, _routes=routes, _requested=requested):
                    url = getattr(req, "full_url", req)
                    _requested.append(url)
                    if url not in _routes:
                        raise AssertionError(f"未預期的 URL 請求: {url}")
                    value = _routes[url]
                    if isinstance(value, BaseException):
                        raise value
                    if isinstance(value, _FakeResponse):
                        return value
                    return _FakeResponse(value, status=200)

                with mock.patch("urllib.request.urlopen", fake_urlopen):
                    meta = SCS.sync_constants_from_sheet(base_dir=base_dir)

                self.assertEqual(requested[0], DEFAULT_MIRROR + "manifest.json")
                self.assertIn(SCS.JP_OFFICIAL_URL, requested)
                self.assertIn(SCS.INT_OFFICIAL_URL, requested)
                self.assertIn(SCS.CHUNIREC_JP_URL, requested)
                self.assertIn(SCS.KICHI_CHANGES_URL, requested)
                self.assertFalse(any("docs.google.com" in url for url in requested))

                self.assertIs(meta["mirror_used"], False)
                self.assertTrue(meta["mirror_fallback_reason"])
                self.assertTrue(meta["mirror_fallback_reason"].strip())
                self.assertTrue(
                    any("鏡像讀取失敗，回退原站流程" in err for err in meta["errors"]),
                    meta["errors"],
                )
                self.assertIn(meta["jp_source"], ("chunisupport+kichi",))
                self.assertEqual(meta["int_source"], "kichi+chunisupport")
                self.assertEqual(meta["jp_version"], "XVERSE PLUS")
                self.assertEqual(meta["int_version"], "XVERSE")

                jp_songs = _read_json(base_dir, "jp_songs_info.json")
                self.assertTrue(jp_songs)
                data = jp_songs[0]["data"]
                self.assertIn("MASTER", data)
                self.assertNotIn("MAS", data)
                self.assertAlmostEqual(data["MASTER"]["const"], 14.2)

                saved_meta = _read_json(base_dir, "sheet_sync_meta.json")
                self.assertEqual(saved_meta, meta)

    def test_mirror_env_override_and_blank_disables_mirror(self):
        with _temp_dir("mirror_sync_env_") as base_dir:
            _write_existing_jp(base_dir)
            requested = []
            routes = _mirror_fixtures(CUSTOM_MIRROR)
            with _mirror_env("https://mirror.example.test/custom"), mock.patch(
                "urllib.request.urlopen", _router(routes, requested)
            ):
                meta = SCS.sync_constants_from_sheet(base_dir=base_dir)

            self.assertEqual(
                requested,
                [
                    CUSTOM_MIRROR + "manifest.json",
                    CUSTOM_MIRROR + "jp_songs_info.json",
                    CUSTOM_MIRROR + "sheet_constants.json",
                ],
            )
            self.assertTrue(all(url.startswith(CUSTOM_MIRROR) for url in requested))
            self.assertIs(meta["mirror_used"], True)
            self.assertEqual(meta["mirror_url"], CUSTOM_MIRROR)
            self.assertEqual(meta["errors"], [])

        with _temp_dir("mirror_sync_blank_") as base_dir, _mirror_env("   "):
            requested = []
            routes = _origin_fixtures()
            with mock.patch("urllib.request.urlopen", _router(routes, requested)):
                meta = SCS.sync_constants_from_sheet(base_dir=base_dir)

            self.assertTrue(requested)
            self.assertFalse(
                any(url.startswith(DEFAULT_MIRROR) or "mirror" in url for url in requested),
                requested,
            )
            self.assertIn(SCS.JP_OFFICIAL_URL, requested)
            self.assertIn(SCS.CHUNIREC_JP_URL, requested)
            self.assertIn(SCS.KICHI_CHANGES_URL, requested)
            self.assertIs(meta["mirror_used"], False)
            self.assertEqual(meta["mirror_url"], "")
            self.assertEqual(meta["mirror_fallback_reason"], "")
            self.assertFalse(
                any("鏡像" in err for err in meta["errors"]), meta["errors"]
            )
            self.assertEqual(meta["jp_source"], "chunisupport+kichi")


if __name__ == "__main__":
    unittest.main()
