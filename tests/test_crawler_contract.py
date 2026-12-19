"""`core.crawler` 的離線契約測試（不連網、不登入、不碰真實憑證）。

只碰純函式與工廠：關鍵字、代理歸一、時長解析、憑證檔案讀寫、下載器 ABC／工廠。
憑證的成功路徑用替身把 `Credential`／`sync`／`user` 三個外部接點換掉，
換票與網路請求一次都不會發生；憑證檔全部落在 `tempfile` 目錄。

最後 `CrawlerBoundaryTest` 是架構守門：AST 掃 `core/crawler.py`，
禁止重新 import streamlit / nicegui / utils。
"""
from __future__ import annotations

import ast
import contextlib
import io
import os
import pickle
import tempfile
import unittest
from unittest import mock

from core import crawler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_FILE = os.path.join(ROOT, "core", "crawler.py")
FORBIDDEN = {"streamlit", "nicegui", "utils"}


class _StoredCredential:
    """寫進 pickle 的假憑證資料（模組層級，才可被 pickle 還原）。"""

    def __init__(self):
        self.sessdata = "sessdata-value"
        self.bili_jct = "bili-jct-value"
        self.buvid3 = "buvid3-value"
        self.dedeuserid = "dedeuserid-value"
        self.ac_time_value = "ac-time-value"


class _FakeCredential:
    """替身：真 Credential 的方法都是 async，這裡回可辨識的哨兵值給假 sync。"""

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def check_valid(self):
        return "check_valid"

    def check_refresh(self):
        return "check_refresh"

    def refresh(self):
        raise AssertionError("離線契約測試不該刷新憑證")


class _FakeUser:
    @staticmethod
    def get_self_info(credential):
        return "get_self_info"


def _fake_sync(value):
    """把真 sync(coro) 換成純查表：驗證流程但不跑事件迴圈、不發請求。"""
    if value == "check_valid":
        return True
    if value == "check_refresh":
        return False
    if value == "get_self_info":
        return {"name": "contract-tester"}
    raise AssertionError(f"未預期的 sync 輸入: {value!r}")


class ProxyNormalizeTest(unittest.TestCase):
    def test_empty_values_become_none(self):
        for value in (None, "", "   ", "\t"):
            self.assertIsNone(crawler.normalize_proxy(value), repr(value))

    def test_bare_host_port_gets_http_scheme(self):
        self.assertEqual(crawler.normalize_proxy("127.0.0.1:7890"),
                         "http://127.0.0.1:7890")
        self.assertEqual(crawler.normalize_proxy(" 1.2.3.4:1 "), "http://1.2.3.4:1")

    def test_existing_scheme_is_preserved(self):
        self.assertEqual(crawler.normalize_proxy("socks5://h:1"), "socks5://h:1")
        self.assertEqual(crawler.normalize_proxy("http://h:2"), "http://h:2")

    def test_non_string_values_are_stringified(self):
        self.assertEqual(crawler.normalize_proxy(7890), "http://7890")


class KeywordTest(unittest.TestCase):
    def test_bilibili_keyword_uses_bracket_prefix(self):
        self.assertEqual(crawler.get_keyword("bilibili", "曲名", "MASTER"),
                         "【CHUNITHM/中二节奏】谱面确认 曲名 MASTER")

    def test_youtube_keywords_avoid_brackets(self):
        for downloader in ("youtube", "yt-dlp"):
            self.assertEqual(crawler.get_keyword(downloader, "曲名", 2),
                             "曲名 2 譜面確認 CHUNITHM")

    def test_missing_level_warns_but_still_returns_keyword(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            keyword = crawler.get_keyword("bilibili", "曲名", None)
        self.assertIn("具有未指定的难度", buffer.getvalue())
        self.assertIn("曲名", keyword)

    def test_fallback_bilibili_puts_title_first(self):
        self.assertEqual(crawler.get_keyword_fallback("bilibili", "曲名", "MASTER"),
                         "曲名 谱面确认 MASTER")

    def test_fallback_youtube_strips_subtitle_segments(self):
        cases = {
            "ビッグブリッヂの死闘 -Instrumental- from FINAL FANTASY V":
                "ビッグブリッヂの死闘 3 譜面確認",
            "曲名（譜面確認）": "曲名 3 譜面確認",
            "A/B": "A 3 譜面確認",
            "plain": "plain 3 譜面確認",
        }
        for title, expected in cases.items():
            self.assertEqual(crawler.get_keyword_fallback("youtube", title, 3),
                             expected, title)

    def test_fallback_keeps_full_title_when_split_yields_nothing(self):
        self.assertEqual(crawler.get_keyword_fallback("youtube", "-x", 1),
                         "-x 1 譜面確認")


class DurationTest(unittest.TestCase):
    def test_mm_ss_is_converted(self):
        self.assertEqual(crawler.convert_duration_to_seconds("03:45"), 225)
        self.assertEqual(crawler.convert_duration_to_seconds("0:59"), 59)

    def test_plain_number_is_returned_as_is(self):
        self.assertEqual(crawler.convert_duration_to_seconds("225"), 225)

    def test_unparsable_input_raises_from_int_fallback(self):
        # 契約觀察：except 分支是 naked `int(duration)`，不是「失敗回 0」。
        # 非數字、多段冒號、None 都會從 fallback 再拋，不是靜默回 0。
        with self.assertRaises(ValueError):
            crawler.convert_duration_to_seconds("abc")
        with self.assertRaises(ValueError):
            crawler.convert_duration_to_seconds("1:2:3")
        with self.assertRaises(TypeError):
            crawler.convert_duration_to_seconds(None)


class CredentialFileTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = self._tmp.name

    def test_missing_file_returns_none_pair_and_creates_nothing(self):
        path = os.path.join(self.base, "missing.pkl")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(crawler.load_credential(path), (None, None))
        self.assertFalse(os.path.exists(path))

    def test_save_credential_pickles_atomically_and_creates_parent(self):
        path = os.path.join(self.base, "nested", "cred.pkl")
        stored = _StoredCredential()
        crawler.save_credential(stored, path)
        self.assertTrue(os.path.isfile(path))
        with open(path, "rb") as handle:
            loaded = pickle.load(handle)
        self.assertEqual(loaded.sessdata, stored.sessdata)
        leftovers = [n for n in os.listdir(os.path.dirname(path)) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [], "寫回後暫存檔要清乾淨")

    def test_load_success_returns_credential_and_username_without_network(self):
        path = os.path.join(self.base, "cred.pkl")
        with mock.patch.object(crawler, "Credential", _FakeCredential), \
             mock.patch.object(crawler, "sync", _fake_sync), \
             mock.patch.object(crawler, "user", _FakeUser):
            crawler.save_credential(_StoredCredential(), path)
            with contextlib.redirect_stdout(io.StringIO()):
                credential, username = crawler.load_credential(path)
        self.assertIsInstance(credential, _FakeCredential)
        self.assertEqual(credential.sessdata, "sessdata-value")
        self.assertEqual(username, "contract-tester")

    def test_load_credential_rejects_pickled_non_credential_but_keeps_file(self):
        path = os.path.join(self.base, "dict.pkl")
        with open(path, "wb") as handle:
            pickle.dump({"not": "a credential"}, handle)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(crawler.load_credential(path), (None, None))
        self.assertTrue(os.path.isfile(path),
                        "形狀不對的憑證不該被刪掉（只有 pickle 壞掉才走刪除分支）")

    def test_load_credential_corrupt_pickle_removes_file_and_returns_none(self):
        # 2026-12-09 修掉舊 bug：刪除原本寫在 `with open(...)` 區塊內，Windows 上檔案仍被鎖住
        # 會 PermissionError，損壞的憑證永遠刪不掉。現在先關檔再刪，兩個平台行為一致。
        path = os.path.join(self.base, "corrupt.pkl")
        with open(path, "wb") as handle:
            handle.write(b"not a pickle")
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(crawler.load_credential(path), (None, None))
        self.assertFalse(os.path.exists(path), "損壞的憑證要被刪掉")

    def test_credential_path_is_absolute_and_under_app_root(self):
        self.assertTrue(os.path.isabs(crawler.CREDENTIAL_PATH))
        self.assertEqual(os.path.basename(crawler.CREDENTIAL_PATH), "bilibili_cred.pkl")
        self.assertTrue(crawler.CREDENTIAL_PATH.startswith(crawler.APP_ROOT))


class DownloaderContractTest(unittest.TestCase):
    def test_downloader_is_abstract_with_four_methods(self):
        self.assertEqual(crawler.Downloader.__abstractmethods__,
                         frozenset({"search_video", "download_video",
                                    "get_video_info", "get_video_pages"}))
        with self.assertRaises(TypeError):
            crawler.Downloader()

    def test_all_implementations_are_downloaders(self):
        for cls in (crawler.BilibiliDownloader, crawler.YtDlpDownloader):
            self.assertTrue(issubclass(cls, crawler.Downloader), cls.__name__)


class CreateDownloaderTest(unittest.TestCase):
    def test_yt_dlp_branch_returns_configured_instance(self):
        downloader = crawler.create_downloader({
            "downloader": "yt-dlp", "use_proxy": True,
            "proxy_address": "127.0.0.1:7890",
            "search_max_results": 3, "search_scan_pages": 4,
            "youtube_channel": "@c",
        })
        self.assertIsInstance(downloader, crawler.YtDlpDownloader)
        self.assertEqual(downloader.proxy, "http://127.0.0.1:7890")
        self.assertEqual(downloader.search_max_results, 3)
        self.assertEqual(downloader.search_scan_pages, 4)
        self.assertEqual(downloader.channel, "@c")

    def test_youtube_branch_maps_to_yt_dlp(self):
        downloader = crawler.create_downloader({
            "downloader": "youtube", "use_proxy": True,
            "proxy_address": "127.0.0.1:7890",
            "search_max_results": 2, "search_scan_pages": 1,
            "use_oauth": True, "use_custom_po_token": True,
            "use_auto_po_token": False, "use_youtube_api": False,
            "youtube_api_key": "",
            "youtube_channel": "@c", "cookies_from_browser": "chrome",
            "cookies_file": "D:\\yt_cookies.txt",
        })
        self.assertIsInstance(downloader, crawler.YtDlpDownloader)
        self.assertEqual(downloader.proxy, "http://127.0.0.1:7890")
        self.assertEqual(downloader.search_max_results, 2)
        self.assertEqual(downloader.search_scan_pages, 1)
        self.assertEqual(downloader.channel, "@c")
        self.assertEqual(downloader.cookies_from_browser, "chrome")
        self.assertEqual(downloader.cookies_file, "D:\\yt_cookies.txt")
        opts = downloader._opts()
        self.assertEqual(opts.get("cookiefile"), "D:\\yt_cookies.txt")
        self.assertNotIn("cookiesfrombrowser", opts)

        browser_only = crawler.YtDlpDownloader(cookies_from_browser="Firefox")
        self.assertEqual(browser_only._opts().get("cookiesfrombrowser"), ("firefox",))

    def test_bilibili_branch_can_skip_login(self):
        downloader = crawler.create_downloader({
            "downloader": "bilibili", "use_proxy": False, "proxy_address": "",
            "no_credential": True, "search_max_results": 3,
            "search_scan_pages": 2,
        })
        self.assertIsInstance(downloader, crawler.BilibiliDownloader)
        self.assertIsNone(downloader.credential)
        self.assertEqual(downloader.search_scan_pages, 2)

    def test_missing_optional_settings_fall_back_to_defaults(self):
        downloader = crawler.create_downloader({"downloader": "yt-dlp"})
        self.assertEqual(downloader.proxy, None)
        self.assertEqual(downloader.search_max_results, 5)
        self.assertEqual(downloader.search_scan_pages, 2)
        self.assertEqual(downloader.channel, "")

    def test_unknown_name_raises_value_error(self):
        # 契約觀察：工廠對未知名字是拋 ValueError；「回 None」的是
        # core.fetch_settings.init_downloader 那一層，不是這裡。
        with self.assertRaises(ValueError):
            crawler.create_downloader({"downloader": "不存在的下載器"})


class YtDlpOptionsTest(unittest.TestCase):
    def test_detect_js_runtime_prefers_bundled_quickjs(self):
        bundled = os.path.join(crawler.APP_ROOT, "qjs.exe" if os.name == "nt" else "qjs")
        node = os.path.join("path-bin", "node.exe")
        with mock.patch.object(crawler.shutil, "which", return_value=node), \
             mock.patch.object(crawler.os.path, "isfile",
                               side_effect=lambda path: path in (bundled, node)):
            self.assertEqual(crawler._detect_js_runtime(),
                             {"quickjs": {"path": bundled}})

    def test_detect_js_runtime_falls_back_to_path_runtime(self):
        deno = os.path.join("path-bin", "deno.exe")

        def fake_which(command):
            return deno if command == "deno" else None

        with mock.patch.object(crawler.shutil, "which", side_effect=fake_which), \
             mock.patch.object(crawler.os.path, "isfile",
                               side_effect=lambda path: path == deno):
            self.assertEqual(crawler._detect_js_runtime(),
                             {"deno": {"path": deno}})

    def test_opts_mounts_js_runtime_and_ffmpeg(self):
        runtime = {"node": {"path": "C:/node.exe"}}
        with mock.patch.object(crawler, "_detect_js_runtime", return_value=runtime), \
             mock.patch.object(crawler, "get_ffmpeg_binary",
                               return_value="C:/ffmpeg.exe"):
            opts = crawler.YtDlpDownloader()._opts()
        self.assertEqual(opts["js_runtimes"], runtime)
        self.assertEqual(opts["ffmpeg_location"], "C:/ffmpeg.exe")

    def test_missing_js_runtime_and_ffmpeg_fall_back_without_crashing(self):
        with mock.patch.object(crawler, "_detect_js_runtime", return_value={}), \
             mock.patch.object(crawler, "get_ffmpeg_binary",
                               side_effect=FileNotFoundError("no ffmpeg")):
            opts = crawler.YtDlpDownloader()._opts()
        self.assertNotIn("js_runtimes", opts)
        self.assertNotIn("ffmpeg_location", opts)

    def test_high_and_low_format_strings_are_valid_yt_dlp_syntax(self):
        from yt_dlp import YoutubeDL

        ydl = YoutubeDL({"quiet": True})
        for fmt in (crawler.YTDLP_FORMAT_HIGH, crawler.YTDLP_FORMAT_LOW):
            with self.subTest(fmt=fmt):
                ydl.build_format_selector(fmt)
                self.assertIn("[ext=mp4]", fmt)

    def test_low_format_has_no_invalid_best_token(self):
        self.assertNotIn("b[best]", crawler.YTDLP_FORMAT_LOW)
        self.assertTrue(crawler.YTDLP_FORMAT_LOW.endswith("/b"))


class BilibiliTempIsolationTest(unittest.TestCase):
    def test_concurrent_downloads_use_isolated_temp_files(self):
        import asyncio
        import types

        async def scenario(folder):
            downloads = {}
            merge_inputs = {}
            audio_seen = 0
            both_audio = asyncio.Event()

            class _FakeVideo:
                def __init__(self, bvid="", credential=None):
                    self.bvid = bvid

                async def get_download_url(self, p_index=0):
                    return self.bvid

            class _FakeDetecter:
                def __init__(self, data):
                    self.data = data

                def check_flv_mp4_stream(self):
                    return False

            def fake_detect(detecter, high_res):
                return [types.SimpleNamespace(url=f"{detecter.data}-v"),
                        types.SimpleNamespace(url=f"{detecter.data}-a")]

            async def fake_download(url, temp_path, label, max_retries=0, proxy=None):
                nonlocal audio_seen
                with open(temp_path, "w", encoding="utf-8") as handle:
                    handle.write(url)
                downloads.setdefault(url.split("-")[0], []).append(temp_path)
                if url.endswith("-a"):
                    audio_seen += 1
                    if audio_seen >= 2:
                        both_audio.set()
                    else:
                        await both_audio.wait()

            def fake_merge(input_files, output_file):
                for path in input_files:
                    with open(path, "r", encoding="utf-8") as handle:
                        merge_inputs.setdefault(output_file, []).append((path, handle.read()))
                with open(output_file, "w", encoding="utf-8") as handle:
                    handle.write("merged")
                return None

            with mock.patch.object(crawler.video, "Video", _FakeVideo), \
                 mock.patch.object(crawler.video, "VideoDownloadURLDataDetecter", _FakeDetecter), \
                 mock.patch.object(crawler, "_detect_bili_streams", side_effect=fake_detect), \
                 mock.patch.object(crawler, "download_url_from_bili", side_effect=fake_download), \
                 mock.patch.object(crawler, "merge_streams", side_effect=fake_merge), \
                 contextlib.redirect_stdout(io.StringIO()):
                await asyncio.gather(
                    crawler.bilibili_download("clipA", None, "clipA", folder),
                    crawler.bilibili_download("clipB", None, "clipB", folder),
                )
            return downloads, merge_inputs

        with tempfile.TemporaryDirectory() as folder:
            downloads, merge_inputs = asyncio.run(scenario(folder))
            a_paths = downloads["clipA"]
            b_paths = downloads["clipB"]
            self.assertEqual(len(a_paths), 2)
            self.assertEqual(len(b_paths), 2)
            self.assertTrue(set(a_paths).isdisjoint(b_paths),
                            "並發下載的臨時檔名必須彼此隔離")
            for path in a_paths:
                self.assertIn("clipA", os.path.basename(path))
            for path in b_paths:
                self.assertIn("clipB", os.path.basename(path))
            names = {os.path.basename(path) for path in a_paths + b_paths}
            for fixed in ("flv_temp.flv", "video_temp.m4s", "audio_temp.m4s"):
                self.assertNotIn(fixed, names)
            for clip in ("clipA", "clipB"):
                output = os.path.join(folder, f"{clip}.mp4")
                contents = {content for _path, content in merge_inputs[output]}
                self.assertEqual(contents, {f"{clip}-v", f"{clip}-a"})
            self.assertEqual(sorted(os.listdir(folder)), ["clipA.mp4", "clipB.mp4"],
                             "成功後只能清掉自己的臨時檔")


class YoutubeBotErrorTest(unittest.TestCase):
    BOT_MESSAGES = (
        "Sign in to confirm you're not a bot",
        "ERROR: Sign in to confirm you\u2019re not a bot. Use --cookies",
        "SIGN IN TO CONFIRM YOU'RE NOT A BOT",
        "BotDetection: This request was detected as a bot",
    )

    def _assert_localized(self, text, video_id="dQw4w9WgXcQ"):
        self.assertIn(video_id, text)
        self.assertIn("人机验证", text)
        self.assertIn("Bot", text)
        self.assertNotIn("Sign in", text)
        self.assertNotIn("confirm", text)
        self.assertNotIn("--cookies", text)
        self.assertLess(len(text), 120)

    def test_yt_dlp_downloader_localizes_bot_error(self):
        for message in self.BOT_MESSAGES:
            class _FailingYDL:
                def __init__(self, opts):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def download(self, urls):
                    raise RuntimeError(message)

            with self.subTest(message=message), \
                 tempfile.TemporaryDirectory() as folder, \
                 mock.patch("yt_dlp.YoutubeDL", _FailingYDL):
                with self.assertRaises(crawler.UserFacingDownloadError) as ctx:
                    crawler.YtDlpDownloader().download_video(
                        "dQw4w9WgXcQ", "clip", folder)
                self._assert_localized(str(ctx.exception))

    def test_yt_dlp_search_and_info_localize_bot_error(self):
        for message in self.BOT_MESSAGES[:2]:
            class _FailingExtractYDL:
                def __init__(self, opts):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def extract_info(self, url, download=False):
                    raise RuntimeError(message)

            with self.subTest(message=message), \
                 mock.patch("yt_dlp.YoutubeDL", _FailingExtractYDL):
                dl = crawler.YtDlpDownloader(channel="@chunithm_humen")
                with self.assertRaises(crawler.UserFacingDownloadError) as search_ctx, \
                     contextlib.redirect_stdout(io.StringIO()):
                    dl.search_video("盟月 MASTER")
                self._assert_localized(str(search_ctx.exception), video_id="盟月 MASTER")
                self.assertIn("搜索失败", str(search_ctx.exception))

                with self.assertRaises(crawler.UserFacingDownloadError) as info_ctx:
                    dl.get_video_info("dQw4w9WgXcQ")
                self._assert_localized(str(info_ctx.exception))
                self.assertIn("获取信息失败", str(info_ctx.exception))


class BilibiliBackupUrlFallbackTest(unittest.TestCase):
    def test_candidate_urls_dedupe_and_deprioritize_akamai(self):
        import types

        stream = types.SimpleNamespace(
            url="https://upos-hz-mirrorakam.akamaized.net/a.m4s",
            backup_url=[
                "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                "https://upos-hz-mirrorakam.akamaized.net/a.m4s",
                "https://upos-sz-mirrorali.bilivideo.com/a.m4s",
            ],
        )
        self.assertEqual(
            crawler._stream_candidate_urls(stream),
            [
                "https://upos-sz-mirrorcos.bilivideo.com/a.m4s",
                "https://upos-sz-mirrorali.bilivideo.com/a.m4s",
                "https://upos-hz-mirrorakam.akamaized.net/a.m4s",
            ],
        )

    def test_download_url_from_bili_falls_back_on_403(self):
        import asyncio
        import httpx

        requested = []

        class _FakeResponse:
            def __init__(self, url, status_code, payload=b""):
                self.status_code = status_code
                self._payload = payload
                self.headers = {"content-length": str(len(payload))} if payload else {}
                self._req = httpx.Request("GET", url)

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise httpx.HTTPStatusError(
                        f"Client error '{self.status_code}' for url '{self._req.url}'",
                        request=self._req,
                        response=httpx.Response(self.status_code, request=self._req),
                    )

            async def aiter_bytes(self, _chunk_size):
                yield self._payload

        class _StreamCtx:
            def __init__(self, response):
                self._response = response

            async def __aenter__(self):
                return self._response

            async def __aexit__(self, *exc):
                return False

        class _FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def stream(self, _method, url):
                requested.append(url)
                if "mirrorakam" in url:
                    return _StreamCtx(_FakeResponse(url, 403))
                return _StreamCtx(_FakeResponse(url, 200, b"video-bytes"))

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(crawler.httpx, "AsyncClient", _FakeClient), \
             contextlib.redirect_stdout(io.StringIO()):
            out_file = os.path.join(folder, "stream.m4s")
            asyncio.run(crawler.download_url_from_bili(
                "https://upos-hz-mirrorakam.akamaized.net/v.m4s",
                out_file,
                "视频流",
                max_retries=2,
                backup_urls=["https://upos-sz-mirrorcos.bilivideo.com/v.m4s"],
            ))
            with open(out_file, "rb") as handle:
                self.assertEqual(handle.read(), b"video-bytes")
        self.assertEqual(requested, [
            "https://upos-hz-mirrorakam.akamaized.net/v.m4s",
            "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
        ])

    def test_download_url_from_bili_raises_when_all_mirrors_403(self):
        import asyncio
        import httpx

        class _Always403Client:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def stream(self, _method, url):
                req = httpx.Request("GET", url)
                resp = httpx.Response(403, request=req)

                class _Resp:
                    status_code = 403
                    headers = {}

                    def raise_for_status(self):
                        raise httpx.HTTPStatusError("403", request=req, response=resp)

                class _Ctx:
                    async def __aenter__(self):
                        return _Resp()

                    async def __aexit__(self, *exc):
                        return False

                return _Ctx()

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(crawler.httpx, "AsyncClient", _Always403Client), \
             contextlib.redirect_stdout(io.StringIO()):
            out_file = os.path.join(folder, "stream.m4s")
            with self.assertRaises(httpx.HTTPStatusError):
                asyncio.run(crawler.download_url_from_bili(
                    "https://m1.example/v.m4s",
                    out_file,
                    "视频流",
                    max_retries=1,
                    backup_urls=["https://m2.example/v.m4s"],
                ))

    def test_download_url_from_bili_falls_back_on_567(self):
        import asyncio
        import httpx

        requested = []

        class _FakeResponse:
            def __init__(self, url, status_code, payload=b""):
                self.status_code = status_code
                self._payload = payload
                self.headers = {"content-length": str(len(payload))} if payload else {}
                self._req = httpx.Request("GET", url)

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise httpx.HTTPStatusError(
                        f"Server error '{self.status_code} Unknown Status' for url '{self._req.url}'",
                        request=self._req,
                        response=httpx.Response(self.status_code, request=self._req),
                    )

            async def aiter_bytes(self, _chunk_size):
                yield self._payload

        class _FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def stream(self, _method, url):
                requested.append(url)
                resp = _FakeResponse(url, 567) if "m1.example" in url else _FakeResponse(url, 200, b"ok-after-567")

                class _Ctx:
                    async def __aenter__(self):
                        return resp

                    async def __aexit__(self, *exc):
                        return False

                return _Ctx()

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(crawler.httpx, "AsyncClient", _FakeClient), \
             contextlib.redirect_stdout(io.StringIO()):
            out_file = os.path.join(folder, "stream.m4s")
            asyncio.run(crawler.download_url_from_bili(
                "https://m1.example/v.m4s",
                out_file,
                "视频流",
                max_retries=1,
                backup_urls=["https://m2.example/v.m4s"],
            ))
            with open(out_file, "rb") as handle:
                self.assertEqual(handle.read(), b"ok-after-567")
        self.assertEqual(requested, ["https://m1.example/v.m4s", "https://m2.example/v.m4s"])

    def test_download_url_from_bili_sends_range_header_from_zero(self):
        import asyncio

        seen_headers = []

        class _FakeResponse:
            status_code = 206
            headers = {"content-length": "5"}

            def raise_for_status(self):
                pass

            async def aiter_bytes(self, _chunk_size):
                yield b"hello"

        class _FakeClient:
            def __init__(self, headers=None, **_kwargs):
                seen_headers.append(dict(headers or {}))

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def stream(self, _method, url):
                class _Ctx:
                    async def __aenter__(self):
                        return _FakeResponse()

                    async def __aexit__(self, *exc):
                        return False

                return _Ctx()

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(crawler.httpx, "AsyncClient", _FakeClient), \
             contextlib.redirect_stdout(io.StringIO()):
            out_file = os.path.join(folder, "stream.m4s")
            asyncio.run(crawler.download_url_from_bili(
                "https://upos-sz-mirrorcosov.bilivideo.com/v.m4s",
                out_file,
                "视频流",
                max_retries=1,
            ))
            with open(out_file, "rb") as handle:
                self.assertEqual(handle.read(), b"hello")
        self.assertEqual(seen_headers[0].get("Range"), "bytes=0-")

    def test_download_url_from_bili_streams_chunks_and_renders_progress_bar(self):
        import asyncio

        seen_methods = []

        class _FakeResponse:
            status_code = 206
            headers = {"content-length": "10"}

            def raise_for_status(self):
                pass

            async def aiter_bytes(self, chunk_size):
                self.chunk_size = chunk_size
                yield b"12345"
                yield b"67890"

        class _FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def stream(self, method, _url):
                seen_methods.append(method)

                class _Ctx:
                    async def __aenter__(self):
                        return _FakeResponse()

                    async def __aexit__(self, *exc):
                        return False

                return _Ctx()

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(crawler.httpx, "AsyncClient", _FakeClient), \
             contextlib.redirect_stdout(output):
            out_file = os.path.join(folder, "stream.m4s")
            asyncio.run(crawler.download_url_from_bili(
                "https://upos-sz-mirrorcos.bilivideo.com/v.m4s",
                out_file,
                "2514-MASTER 视频流",
                max_retries=1,
            ))
            with open(out_file, "rb") as handle:
                self.assertEqual(handle.read(), b"1234567890")
        rendered = output.getvalue()
        self.assertEqual(seen_methods, ["GET"])
        self.assertIn("█", rendered)
        self.assertIn("100.0%", rendered)
        self.assertIn("/s", rendered)
        self.assertIn("2514-MASTER 视频流 下载完成", rendered)


class CrawlerBoundaryTest(unittest.TestCase):
    def test_crawler_imports_no_ui_or_legacy_modules(self):
        with open(CORE_FILE, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=CORE_FILE)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                roots.add((node.module or "").split(".")[0])
        self.assertEqual(roots & FORBIDDEN, set(),
                         "core/crawler.py 不准再 import UI 框架或 utils")


if __name__ == "__main__":
    unittest.main()
