"""貼連結換源：平台判斷、影片 ID 解析、下載落盤（下載器用假的，不打真網路）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import video_source_ops as VSO  # noqa: E402
from core.contracts import CoreError  # noqa: E402


class PlatformTest(unittest.TestCase):
    def test_youtube_forms(self):
        for url, vid in (
            ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://youtu.be/dQw4w9WgXcQ?t=10", "dQw4w9WgXcQ"),
            ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ):
            with self.subTest(url=url):
                self.assertEqual(VSO.detect_platform(url), "youtube")
                self.assertEqual(VSO.extract_video_id(url), vid)

    def test_bilibili_bv(self):
        url = "https://www.bilibili.com/video/BV1xx411c7mD?p=2"
        self.assertEqual(VSO.detect_platform(url), "bilibili")
        self.assertEqual(VSO.extract_video_id(url), "BV1xx411c7mD")

    def test_unsupported_and_invalid(self):
        with self.assertRaises(CoreError) as ctx:
            VSO.detect_platform("https://vimeo.com/12345")
        self.assertEqual(ctx.exception.code, "url_unsupported")
        with self.assertRaises(CoreError) as ctx:
            VSO.detect_platform("ftp://youtube.com/watch?v=x")
        self.assertEqual(ctx.exception.code, "url_invalid")
        with self.assertRaises(CoreError) as ctx:
            VSO.detect_platform("")
        self.assertEqual(ctx.exception.code, "url_invalid")

    def test_bilibili_short_link_rejected_with_hint(self):
        with self.assertRaises(CoreError) as ctx:
            VSO.extract_video_id("https://b23.tv/abcd")
        self.assertEqual(ctx.exception.code, "url_invalid")
        self.assertIn("b23", ctx.exception.message)


class DownloadTest(unittest.TestCase):
    def test_download_writes_expected_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            class FakeDownloader:
                def download_video(self, video_id, output_name, output_path,
                                   high_res=False, p_index=0):
                    with open(os.path.join(output_path, output_name + ".mp4"), "wb") as h:
                        h.write(b"video")

            with mock.patch.object(VSO, "_settings", return_value={}), \
                    mock.patch.object(VSO, "_build_downloader", return_value=FakeDownloader()):
                result = VSO.download_url("https://youtu.be/dQw4w9WgXcQ", dest_dir=tmp)
            self.assertEqual(result["platform"], "youtube")
            self.assertEqual(result["video_id"], "dQw4w9WgXcQ")
            self.assertTrue(os.path.isfile(result["path"]))
            self.assertEqual(os.path.dirname(os.path.abspath(result["path"])),
                             os.path.abspath(tmp))

    def test_downloader_returns_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            class SilentDownloader:
                def download_video(self, *args, **kwargs):
                    return None

            with mock.patch.object(VSO, "_settings", return_value={}), \
                    mock.patch.object(VSO, "_build_downloader", return_value=SilentDownloader()):
                with self.assertRaises(CoreError) as ctx:
                    VSO.download_url("https://youtu.be/dQw4w9WgXcQ", dest_dir=tmp)
            self.assertEqual(ctx.exception.code, "download_failed")

    def test_downloader_exception_is_wrapped(self):
        with tempfile.TemporaryDirectory() as tmp:
            class BrokenDownloader:
                def download_video(self, *args, **kwargs):
                    raise RuntimeError("網絡斷了")

            with mock.patch.object(VSO, "_settings", return_value={}), \
                    mock.patch.object(VSO, "_build_downloader", return_value=BrokenDownloader()):
                with self.assertRaises(CoreError) as ctx:
                    VSO.download_url("https://youtu.be/dQw4w9WgXcQ", dest_dir=tmp)
            self.assertEqual(ctx.exception.code, "download_failed")
            self.assertIn("網絡斷了", ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
