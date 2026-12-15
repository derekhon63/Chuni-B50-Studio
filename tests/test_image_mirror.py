"""`core.image_utils` 曲繪鏡像優先與既有 CDN 回退的離線契約測試。

全部以假 `urllib.request.urlopen` 路由提供圖片位元組，不連外網；
`jp_songs_info.json` 落在工作區 `_tmp/` 暫存目錄，不讀寫真實資料檔。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import unittest
from unittest import mock

from PIL import Image

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import image_utils as IMG  # noqa: E402

DEFAULT_MIRROR = "https://chuni-data-mirror.oss-cn-hongkong.aliyuncs.com/chunithm/"
CUSTOM_MIRROR = "https://mirror.example.test/custom/"
IMG_HASH = "hashA"
SONG_ID = "id1"
TMP_ROOT = os.path.join(APP_ROOT, "_tmp")


def _mkdtemp(prefix):
    """在工作區 `_tmp/` 下開唯一目錄（沙箱下 tempfile 目錄 ACL 會拒絕寫入）。"""
    os.makedirs(TMP_ROOT, exist_ok=True)
    path = os.path.join(TMP_ROOT, f"{prefix}{os.getpid()}_{os.urandom(4).hex()}")
    os.makedirs(path)
    return path


class _FakeResponse:
    def __init__(self, body, status=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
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


def _make_jpeg_bytes():
    width = height = 160
    img = Image.new("RGB", (width, height))
    pixels = [
        ((x * 7 + y) % 256, (y * 11 + x) % 256, ((x + y) * 13) % 256)
        for y in range(height)
        for x in range(width)
    ]
    img.putdata(pixels)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    data = buf.getvalue()
    if len(data) < 2500:
        # 極端情況下補足到既有門檻以上（>2000 bytes），避免測到 too small 分支。
        data = data + b"\x00" * (2500 - len(data))
    return data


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


class ImageMirrorTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = _mkdtemp("image_mirror_")
        self.addCleanup(shutil.rmtree, self.base_dir, ignore_errors=True)
        music_dir = os.path.join(self.base_dir, "music_datasets")
        os.makedirs(music_dir)
        self.jp_path = os.path.join(music_dir, "jp_songs_info.json")
        with open(self.jp_path, "w", encoding="utf-8") as f:
            json.dump(
                [
                    {
                        "meta": {
                            "id": SONG_ID,
                            "title": "Song One",
                            "idx": "101",
                            "img": IMG_HASH,
                        }
                    }
                ],
                f,
                ensure_ascii=False,
            )
        self._orig_jp_path = IMG._JP_SONGS_INFO_PATH
        self._orig_cache = IMG._CHUNIREC_IMG_CACHE
        IMG._JP_SONGS_INFO_PATH = self.jp_path
        IMG._CHUNIREC_IMG_CACHE = None

        def restore():
            IMG._JP_SONGS_INFO_PATH = self._orig_jp_path
            IMG._CHUNIREC_IMG_CACHE = self._orig_cache

        self.addCleanup(restore)
        self.jpeg = _make_jpeg_bytes()
        self.dest_path = os.path.join(self.base_dir, "jackets", f"{SONG_ID}.png")
        self.mirror_url = f"{DEFAULT_MIRROR}jackets/{IMG_HASH}.jpg"
        self.lxns_url = IMG.MMJ_JACKET_CDN.format(song_id=SONG_ID)
        self.sega_jp_url = IMG.MMJ_SEGA_JP_JACKET_CDN.format(img=IMG_HASH)
        self.sega_int_url = IMG.MMJ_SEGA_INT_JACKET_CDN.format(img=IMG_HASH)

    def _assert_saved_png(self):
        self.assertTrue(os.path.exists(self.dest_path))
        with Image.open(self.dest_path) as im:
            self.assertEqual(im.format, "PNG")
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(im.size, (160, 160))
        self.assertFalse(os.path.exists(self.dest_path + ".missing"))

    def test_mirror_jacket_is_preferred_and_stops_before_origin_cdns(self):
        requested = []
        routes = {self.mirror_url: self.jpeg}
        with _mirror_env(None), mock.patch(
            "urllib.request.urlopen", _router(routes, requested)
        ):
            ok = IMG._mmj_fetch_jacket(SONG_ID, self.dest_path, song_name="Song One")

        self.assertTrue(ok)
        self.assertEqual(requested, [self.mirror_url])
        for url in (self.lxns_url, self.sega_jp_url, self.sega_int_url):
            self.assertNotIn(url, requested)
        self._assert_saved_png()

    def test_mirror_env_override_rewrites_jacket_url(self):
        requested = []
        custom_url = f"{CUSTOM_MIRROR}jackets/{IMG_HASH}.jpg"
        routes = {custom_url: self.jpeg}
        with _mirror_env("https://mirror.example.test/custom"), mock.patch(
            "urllib.request.urlopen", _router(routes, requested)
        ):
            ok = IMG._mmj_fetch_jacket(SONG_ID, self.dest_path, song_name="Song One")

        self.assertTrue(ok)
        self.assertEqual(requested, [custom_url])
        self._assert_saved_png()

    def test_mirror_blank_env_disables_mirror(self):
        requested = []
        routes = {self.lxns_url: self.jpeg}
        with _mirror_env("   "), mock.patch(
            "urllib.request.urlopen", _router(routes, requested)
        ):
            ok = IMG._mmj_fetch_jacket(SONG_ID, self.dest_path, song_name="Song One")

        self.assertTrue(ok)
        self.assertEqual(requested, [self.lxns_url])
        self._assert_saved_png()

    def test_mirror_404_falls_back_to_lxns_then_sega_jp(self):
        modes = {
            "http404": _FakeResponse("not found", status=404),
            "exception": OSError("mirror down"),
        }
        for name, mirror_failure in modes.items():
            with self.subTest(mode=name):
                requested = []
                dest_path = os.path.join(self.base_dir, "jackets", f"{name}_{SONG_ID}.png")
                routes = {
                    self.mirror_url: mirror_failure,
                    self.lxns_url: self.jpeg,
                }
                with _mirror_env(None), mock.patch(
                    "urllib.request.urlopen", _router(routes, requested)
                ):
                    ok = IMG._mmj_fetch_jacket(SONG_ID, dest_path, song_name="Song One")

                self.assertTrue(ok)
                self.assertEqual(requested, [self.mirror_url, self.lxns_url])
                self.assertNotIn(self.sega_jp_url, requested)
                self.assertNotIn(self.sega_int_url, requested)
                self.assertTrue(os.path.exists(dest_path))
                self.assertFalse(os.path.exists(dest_path + ".missing"))

    def test_mirror_and_lxns_failure_preserves_sega_fallback_order(self):
        requested = []
        routes = {
            self.mirror_url: _FakeResponse("not found", status=404),
            self.lxns_url: _FakeResponse("not found", status=404),
            self.sega_jp_url: self.jpeg,
        }
        with _mirror_env(None), mock.patch(
            "urllib.request.urlopen", _router(routes, requested)
        ):
            ok = IMG._mmj_fetch_jacket(SONG_ID, self.dest_path, song_name="Song One")

        self.assertTrue(ok)
        self.assertEqual(requested, [self.mirror_url, self.lxns_url, self.sega_jp_url])
        self._assert_saved_png()

    def test_unresolvable_img_uses_existing_cdn_order_and_writes_missing(self):
        requested = []
        lxns_unknown = IMG.MMJ_JACKET_CDN.format(song_id="unknown")
        routes = {lxns_unknown: _FakeResponse("not found", status=404)}
        dest_path = os.path.join(self.base_dir, "jackets", "unknown.png")
        with _mirror_env(None), mock.patch(
            "urllib.request.urlopen", _router(routes, requested)
        ):
            ok = IMG._mmj_fetch_jacket("unknown", dest_path, song_name="Unknown Song")

        self.assertFalse(ok)
        self.assertEqual(requested, [lxns_unknown])
        self.assertTrue(os.path.exists(dest_path + ".missing"))
        self.assertFalse(os.path.exists(dest_path))


if __name__ == "__main__":
    unittest.main()
