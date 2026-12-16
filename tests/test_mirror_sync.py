"""`core.sheet_constant_sync` 香港 OSS 鏡像優先、增量合併與原站回退的離線契約測試。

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


def _song(meta, data):
    return {"meta": meta, "data": data}


def _chart(const, level=None):
    return {
        "level": const if level is None else level,
        "const": const,
        "maxcombo": 500,
        "is_const_unknown": 0,
    }


def _mirror_fixtures(base=DEFAULT_MIRROR):
    jp_songs = [
        _song(
            {
                "id": "idA", "idx": "101", "title": "Song A", "genre": "GAME",
                "artist": "Artist A", "release": "2025-01-01", "bpm": 150,
                "img": "hashA", "version": "XVERSE", "deleted": False,
            },
            {"BAS": _chart(4.0, 4), "MAS": _chart(14.0, 14), "ULT": _chart(15.0, 15)},
        ),
        _song(
            {
                "id": "idB", "idx": "102", "title": "Song B", "genre": "POPS",
                "artist": "Artist B", "release": "2026-01-02", "bpm": 180,
                "img": "hashB", "version": "XVERSE PLUS", "deleted": False,
            },
            {"BAS": _chart(3.0, 3), "MAS": _chart(13.0, 13)},
        ),
        _song(
            {
                "id": "idF", "idx": "201", "title": "FLOWER", "genre": "POPS",
                "artist": "Artist F", "version": "XVERSE", "bpm": 120,
                "deleted": False,
            },
            {"MAS": _chart(13.5)},
        ),
        _song(
            {
                "id": "idf", "idx": "202", "title": "Flower", "genre": "POPS",
                "artist": "Artist f", "version": "XVERSE", "bpm": 120,
                "deleted": False,
            },
            {"MAS": _chart(12.5)},
        ),
        _song(
            {
                "id": "weA", "idx": None, "title": "Song A", "genre": "WORLD'S END",
                "artist": "Artist A", "version": "XVERSE", "bpm": 150,
                "deleted": False,
            },
            {"WE": _chart(0.0)},
        ),
        _song(
            {
                "id": "idDel", "idx": "103", "title": "Deleted Song", "genre": "GAME",
                "artist": "Artist D", "version": "XVERSE", "bpm": 140,
                "deleted": True,
            },
            {"MAS": _chart(13.3)},
        ),
    ]
    intl_songs = [
        _song(
            {
                "id": "idA", "idx": "101", "title": "Song A", "genre": "GAME",
                "artist": "Artist A", "release": "2025-01-01", "bpm": 150,
                "img": "hashA", "version": "XVERSE", "deleted": False,
            },
            {"BAS": _chart(4.0, 4), "MAS": _chart(14.0, 14)},
        ),
        _song(
            {
                "id": "idB", "idx": "102", "title": "Song B", "genre": "POPS",
                "artist": "Artist B", "version": "XVERSE", "bpm": 180,
                "deleted": False,
            },
            {"MAS": _chart(13.0, 13)},
        ),
    ]
    manifest = {
        "updated_at": "2026-12-15T15:29:30Z",
        "jp_version": "XVERSE PLUS",
        "int_version": "XVERSE",
        "same_version": False,
        "jp_songs_count": len(jp_songs),
        "intl_songs_count": len(intl_songs),
        "jp_deleted_count": 1,
        "intl_deleted_count": 0,
    }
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
            "Song A": {"BAS": 4.0, "MAS": 14.1},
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
            }
        ],
    }
    return {
        base + "manifest.json": manifest,
        base + "jp_songs_info.json": jp_songs,
        base + "intl_songs_info.json": intl_songs,
        base + "sheet_constants.json": constants,
    }


def _origin_fixtures():
    origin_songs = [
        _song(
            {
                "id": "idA", "idx": "101", "title": "Song A", "genre": "GAME",
                "artist": "Artist A", "release": "2025-01-01", "bpm": 150,
                "img": "hashA", "version": "XVERSE", "deleted": False,
            },
            {"BAS": _chart(4.0, 4), "MAS": _chart(13.9, 14)},
        ),
        _song(
            {
                "id": "idN", "idx": "105", "title": "Song New", "genre": "GAME",
                "artist": "Artist N", "version": "XVERSE PLUS", "bpm": 160,
                "deleted": False,
            },
            {"EXP": _chart(10.0, 10)},
        ),
    ]
    nuxt = [
        {
            "from": "XVERSE",
            "to": "XVERSE PLUS",
            "rows": [
                {
                    "title": "Song A", "difficulty": "MAS", "genre": "GAME",
                    "oldConstant": 14.1, "newConstant": 14.2,
                },
                {
                    "title": "Song New", "difficulty": "EXP", "genre": "GAME",
                    "oldConstant": 10.0, "newConstant": 10.5,
                },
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


def _write_existing_local(base_dir):
    """本機尚未更新的舊格式：日服全名難度鍵、國際服扁平 {title, difficulty}。"""
    music_dir = os.path.join(base_dir, "music_datasets")
    os.makedirs(music_dir, exist_ok=True)
    existing_jp = [
        {
            "meta": {
                "id": "idA", "idx": "101", "title": "Song A", "artist": "Old Artist A",
                "genre": "GAME", "img": "oldhashA", "bpm": 150,
                "release": "2025-01-01", "version": "XVERSE",
            },
            "data": {
                "BASIC": _chart(4.0, 4),
                "MASTER": _chart(13.9, 14),
            },
            "aliases": ["Alias A"],
        },
        {
            "meta": {
                "id": "idOld", "idx": "901", "title": "Local Only",
                "artist": "Old Artist", "genre": "GAME", "version": "XVERSE",
            },
            "data": {"MAS": _chart(11.0)},
        },
    ]
    with open(os.path.join(music_dir, "jp_songs_info.json"), "w", encoding="utf-8") as f:
        json.dump(existing_jp, f, ensure_ascii=False)
    existing_intl = [
        {
            "id": "101",
            "title": "Song A",
            "artist": "Old Artist A",
            "difficulty": {"BASIC": "4.0", "MASTER": "14.5"},
            "genre": "GAME",
            "version": "XVERSE",
            "bpm": "150",
            "note_designers": {"MASTER": "Designer"},
        },
        {
            "id": "902",
            "title": "Intl Only",
            "artist": "Old Artist I",
            "difficulty": {"EXPERT": "9.0"},
            "genre": "GAME",
            "version": "XVERSE",
            "bpm": "150",
        },
    ]
    with open(os.path.join(music_dir, "intl_songs_info.json"), "w", encoding="utf-8") as f:
        json.dump(existing_intl, f, ensure_ascii=False)


def _read_json(base_dir, name):
    with open(os.path.join(base_dir, "music_datasets", name), encoding="utf-8") as f:
        return json.load(f)


def _by_title(songs):
    out = {}
    for song in songs:
        meta = song.get("meta") or {}
        out.setdefault(meta.get("title"), []).append(song)
    return out


class MirrorSyncTest(unittest.TestCase):
    def test_mirror_success_downloads_all_unified_files_and_merges_locally(self):
        with _temp_dir("mirror_sync_ok_") as base_dir, _mirror_env(None):
            _write_existing_local(base_dir)
            requested = []
            routes = _mirror_fixtures()
            with mock.patch("urllib.request.urlopen", _router(routes, requested)):
                meta = SCS.sync_constants_from_sheet(base_dir=base_dir)

            expected_urls = [
                DEFAULT_MIRROR + "manifest.json",
                DEFAULT_MIRROR + "jp_songs_info.json",
                DEFAULT_MIRROR + "intl_songs_info.json",
                DEFAULT_MIRROR + "sheet_constants.json",
            ]
            self.assertEqual(requested, expected_urls)
            self.assertTrue(all(url.startswith(DEFAULT_MIRROR) for url in requested))
            for forbidden in (
                SCS.JP_OFFICIAL_URL, SCS.INT_OFFICIAL_URL,
                SCS.CHUNIREC_JP_URL, SCS.KICHI_CHANGES_URL, "docs.google.com",
            ):
                self.assertFalse(any(forbidden in url for url in requested), forbidden)

            self.assertIs(meta["mirror_used"], True)
            self.assertEqual(meta["mirror_url"], DEFAULT_MIRROR)
            self.assertEqual(meta["mirror_fallback_reason"], "")
            self.assertEqual(meta["errors"], [])
            self.assertEqual(meta["jp_version"], "XVERSE PLUS")
            self.assertEqual(meta["int_version"], "XVERSE")
            self.assertEqual(meta["mirror_updated_at"], "2026-12-15T15:29:30Z")
            self.assertEqual(meta["mirror_jp_songs_count"], 6)
            self.assertEqual(meta["mirror_intl_songs_count"], 2)
            self.assertEqual(meta["jp_source"], "mirror")
            self.assertEqual(meta["int_source"], "mirror")

            jp_songs = _read_json(base_dir, "jp_songs_info.json")
            jp_by_title = _by_title(jp_songs)
            # 新制：統一 meta + data 縮寫難度鍵，上游資料直接更新
            song_a = jp_by_title["Song A"][0]
            self.assertEqual(song_a["meta"]["id"], "idA")
            self.assertEqual(song_a["meta"]["idx"], "101")
            self.assertIs(song_a["meta"]["deleted"], False)
            self.assertEqual(set(song_a["data"]), {"BAS", "MAS", "ULT"})
            self.assertAlmostEqual(song_a["data"]["MAS"]["const"], 14.0)
            # 本機舊欄位（aliases）保留，舊全名鍵被正規化成縮寫
            self.assertEqual(song_a["aliases"], ["Alias A"])
            self.assertNotIn("MASTER", song_a["data"])
            self.assertEqual(jp_by_title["Song B"][0]["meta"]["version"], "XVERSE PLUS")

            # 同名不同大小寫／WE 不互蓋
            self.assertAlmostEqual(jp_by_title["FLOWER"][0]["data"]["MAS"]["const"], 13.5)
            self.assertAlmostEqual(jp_by_title["Flower"][0]["data"]["MAS"]["const"], 12.5)
            song_a_entries = jp_by_title["Song A"]
            self.assertEqual(len(song_a_entries), 2)
            we_entry = next(s for s in song_a_entries if "WE" in s["data"])
            self.assertIsNone(we_entry["meta"]["idx"])
            self.assertEqual(we_entry["meta"]["id"], "weA")

            # 上游已刪曲保留刪曲前最後定數，不改成 0.0
            deleted = jp_by_title["Deleted Song"][0]
            self.assertIs(deleted["meta"]["deleted"], True)
            self.assertAlmostEqual(deleted["data"]["MAS"]["const"], 13.3)
            # 本機既有但上游消失：整筆保留原定數並標 deleted=true
            local_only = jp_by_title["Local Only"][0]
            self.assertIs(local_only["meta"]["deleted"], True)
            self.assertAlmostEqual(local_only["data"]["MAS"]["const"], 11.0)
            self.assertEqual(local_only["meta"]["idx"], "901")

            # 國際服同樣落成標準 meta + data，舊扁平檔可正常升級合併
            intl_songs = _read_json(base_dir, "intl_songs_info.json")
            intl_by_title = _by_title(intl_songs)
            intl_a = intl_by_title["Song A"][0]
            self.assertEqual(intl_a["meta"]["id"], "idA")
            self.assertEqual(intl_a["meta"]["idx"], "101")
            self.assertIs(intl_a["meta"]["deleted"], False)
            self.assertEqual(set(intl_a["data"]), {"BAS", "MAS"})
            self.assertAlmostEqual(intl_a["data"]["BAS"]["const"], 4.0)
            self.assertAlmostEqual(intl_a["data"]["MAS"]["const"], 14.0)
            self.assertEqual(intl_a["note_designers"], {"MASTER": "Designer"})
            self.assertNotIn("difficulty", intl_a)
            self.assertIs(intl_by_title["Intl Only"][0]["meta"]["deleted"], True)
            self.assertAlmostEqual(intl_by_title["Intl Only"][0]["data"]["EXP"]["const"], 9.0)
            self.assertEqual(intl_songs[0]["meta"]["title"], "Song A")

            # 定數表仍同步到覆蓋表與變動歷史（狀態顯示用 manifest，不再叫定數表）
            override = _read_json(base_dir, "level_override.json")
            self.assertAlmostEqual(override["Song A"]["MASTER"], 14.2)
            self.assertNotIn("MAS", override["Song A"])
            self.assertAlmostEqual(override["Song New"]["EXPERT"], 10.5)
            self.assertNotIn("Song A", _by_title(jp_songs).get("Song New", []))

            history = _read_json(base_dir, "const_history.json")
            entries = history["Song A"]["MASTER"]
            self.assertEqual(entries[0]["from_ver"], "XVERSE")
            self.assertEqual(entries[0]["to_ver"], "XVERSE PLUS")
            self.assertAlmostEqual(entries[0]["from"], 14.1)
            self.assertAlmostEqual(entries[0]["to"], 14.2)

            saved_meta = _read_json(base_dir, "sheet_sync_meta.json")
            self.assertEqual(saved_meta, meta)

    def test_mirror_failure_falls_back_to_origin_and_writes_standard_format(self):
        mirror_urls = (DEFAULT_MIRROR + "manifest.json",)
        modes = {
            "network": OSError("mirror unreachable"),
            "http500": _FakeResponse("server error", status=500),
            "bad_json": _FakeResponse("not-json", status=200),
        }

        for name, mirror_behavior in modes.items():
            with self.subTest(mode=name), _temp_dir("mirror_sync_fb_") as base_dir, _mirror_env(None):
                _write_existing_local(base_dir)
                requested = []
                routes = _origin_fixtures()
                routes.update({url: mirror_behavior for url in mirror_urls})

                with mock.patch("urllib.request.urlopen", _router(routes, requested)):
                    meta = SCS.sync_constants_from_sheet(base_dir=base_dir)

                self.assertEqual(requested[0], DEFAULT_MIRROR + "manifest.json")
                self.assertIn(SCS.JP_OFFICIAL_URL, requested)
                self.assertIn(SCS.INT_OFFICIAL_URL, requested)
                self.assertIn(SCS.CHUNIREC_JP_URL, requested)
                self.assertIn(SCS.KICHI_CHANGES_URL, requested)
                self.assertFalse(any("docs.google.com" in url for url in requested))
                self.assertFalse(any("intl_songs_info.json" in url and "mirror" in url
                                     for url in requested))

                self.assertIs(meta["mirror_used"], False)
                self.assertTrue(meta["mirror_fallback_reason"].strip())
                self.assertTrue(
                    any("鏡像讀取失敗，回退原站流程" in err for err in meta["errors"]),
                    meta["errors"],
                )
                self.assertEqual(meta["jp_source"], "chunisupport+kichi")
                self.assertEqual(meta["int_source"], "kichi+chunisupport")
                self.assertEqual(meta["jp_version"], "XVERSE PLUS")
                self.assertEqual(meta["int_version"], "XVERSE")

                jp_songs = _read_json(base_dir, "jp_songs_info.json")
                jp_by_title = _by_title(jp_songs)
                song_a = jp_by_title["Song A"][0]
                self.assertEqual(set(song_a["data"]), {"BAS", "MAS"})
                self.assertAlmostEqual(song_a["data"]["MAS"]["const"], 14.2)
                self.assertEqual(song_a["aliases"], ["Alias A"])
                self.assertNotIn("MASTER", song_a["data"])

                # 回退分支保留：由日服曲庫套用國際服定數（Song New 補進國際服）
                intl_songs = _read_json(base_dir, "intl_songs_info.json")
                intl_by_title = _by_title(intl_songs)
                intl_a = intl_by_title["Song A"][0]
                self.assertEqual(intl_a["meta"]["idx"], "101")
                self.assertEqual(set(intl_a["data"]), {"BAS", "MAS"})
                self.assertAlmostEqual(intl_a["data"]["MAS"]["const"], 14.1)
                self.assertNotIn("MASTER", intl_a["data"])
                self.assertIn("Song New", intl_by_title)
                self.assertAlmostEqual(
                    intl_by_title["Song New"][0]["data"]["EXP"]["const"], 10.0
                )
                self.assertEqual(
                    intl_by_title["Song New"][0]["meta"]["artist"], "Artist N"
                )

                saved_meta = _read_json(base_dir, "sheet_sync_meta.json")
                self.assertEqual(saved_meta, meta)

    def test_mirror_env_override_and_blank_disables_mirror(self):
        with _temp_dir("mirror_sync_env_") as base_dir:
            _write_existing_local(base_dir)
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
                    CUSTOM_MIRROR + "intl_songs_info.json",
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
            self.assertFalse(any("鏡像" in err for err in meta["errors"]), meta["errors"])
            self.assertEqual(meta["jp_source"], "chunisupport+kichi")


class SongLibraryMergeTest(unittest.TestCase):
    def test_incremental_merge_keeps_local_deleted_and_separates_same_names(self):
        existing = [
            # 沒有 ID：只能用精確曲名（區分大小寫）＋是否 WE 對齊
            {
                "meta": {"title": "FLOWER", "deleted": False},
                "data": {"MAS": _chart(13.0)},
            },
            {
                "meta": {"title": "Flower", "deleted": False},
                "data": {"MAS": _chart(12.0)},
            },
            {
                "meta": {"title": "RANDOM【分】", "deleted": False},
                "data": {"MAS": _chart(10.0)},
            },
            {
                "meta": {"id": "gone-id", "idx": "999", "title": "Gone", "deleted": False},
                "data": {"MAS": _chart(11.5)},
            },
        ]
        upstream = [
            {
                "meta": {"id": "f1", "idx": "1", "title": "FLOWER", "deleted": False},
                "data": {"MAS": _chart(13.5)},
            },
            {
                "meta": {"id": "f2", "idx": "2", "title": "Flower", "deleted": False},
                "data": {"MAS": _chart(12.5)},
            },
            {
                "meta": {"id": "r1", "title": "RANDOM【分】", "deleted": False},
                "data": {"BAS": _chart(6.0)},
            },
            {
                "meta": {"id": "r2", "title": "RANDOM【分】", "deleted": False},
                "data": {"MAS": _chart(9.0)},
            },
            {
                "meta": {"id": "we1", "idx": None, "title": "FLOWER",
                         "genre": "WORLD'S END", "deleted": False},
                "data": {"WE": _chart(0.0)},
            },
            {
                "meta": {"id": "del", "idx": "3", "title": "Deleted", "deleted": True},
                "data": {"MAS": _chart(12.2)},
            },
        ]
        merged = SCS.merge_song_library(existing, upstream)
        self.assertEqual([s["meta"].get("id") for s in merged[:5]],
                         ["f1", "f2", "r1", "r2", "we1"])
        # 同名帶 ID 的兩首 RANDOM【分】不互蓋
        random_entries = [s for s in merged if s["meta"]["title"] == "RANDOM【分】"]
        self.assertTrue(any(s["meta"]["id"] == "r1" and "BAS" in s["data"] for s in random_entries))
        self.assertTrue(any(s["meta"]["id"] == "r2" and "MAS" in s["data"] for s in random_entries))
        # 上游已刪曲保留最後定數
        deleted = next(s for s in merged if s["meta"]["title"] == "Deleted")
        self.assertIs(deleted["meta"]["deleted"], True)
        self.assertAlmostEqual(deleted["data"]["MAS"]["const"], 12.2)
        # 本機消失曲保留整筆並標 deleted
        gone = next(s for s in merged if s["meta"]["title"] == "Gone")
        self.assertIs(gone["meta"]["deleted"], True)
        self.assertAlmostEqual(gone["data"]["MAS"]["const"], 11.5)
        # 無 ID 舊檔對不上帶 ID 的上游同名曲時保留原曲並另收上游曲，不互相覆蓋
        flower_entries = [s for s in merged if s["meta"]["title"] == "FLOWER"]
        self.assertTrue(any(s.get("data", {}).get("WE") for s in flower_entries))
        self.assertTrue(any(s.get("data", {}).get("MAS", {}).get("const") == 13.5
                            for s in flower_entries))

    def test_old_flat_intl_entries_are_normalized_and_readable(self):
        old = {
            "id": "515", "title": "Old Song", "artist": "A", "genre": "GAME",
            "version": "STAR+", "bpm": "140",
            "difficulty": {"BASIC": "4.0", "MASTER": "13.3"},
            "note_designers": {"MASTER": "ND"},
        }
        normalized = SCS.normalize_song_entry(old)
        self.assertEqual(normalized["meta"]["idx"], "515")
        self.assertIs(normalized["meta"]["deleted"], False)
        self.assertEqual(set(normalized["data"]), {"BAS", "MAS"})
        self.assertAlmostEqual(normalized["data"]["MAS"]["const"], 13.3)
        self.assertEqual(normalized["note_designers"], {"MASTER": "ND"})
        self.assertAlmostEqual(SCS.song_const_for_diff(old, "MASTER"), 13.3)
        self.assertAlmostEqual(SCS.song_const_for_diff(normalized, "MAS"), 13.3)
        self.assertAlmostEqual(SCS.song_const_for_diff(normalized, 3), 13.3)


if __name__ == "__main__":
    unittest.main()
