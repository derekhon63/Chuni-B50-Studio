"""C2 搬入 core 的設定／版本選擇／OAuth／模板背景純邏輯契約測試。

涵蓋四個模組（都不連網、不碰真實存檔／憑證）：
- `core.fetch_settings`：18 個設定鍵的讀出、指紋、寫回、下載器工廠、憑證狀態。
- `core.version_picker`：版本選擇狀態、存檔同步記號、曲庫索引的失敗語義。
- `core.oauth_utils`：PKCE verifier/challenge（RFC 7636 向量）、令牌目錄錨點；
  瀏覽器登入流程（回呼結果取用）已搬到 `app_ui.oauth_login`，core 只留純資料與令牌接口。
- `core.intro_background`：模板名歸一、背景種類、路徑組、壞路徑不可用。

`SettingsBoundaryTest` 是架構守門：AST 掃這四個 core 檔，
禁止重新 import streamlit / nicegui / utils。
"""
from __future__ import annotations

import ast
import json
import os
import tempfile
import unittest
from unittest import mock

from app_ui import oauth_login
from core import fetch_settings, intro_background, oauth_utils, version_picker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN = {"streamlit", "nicegui", "utils"}


def _settings():
    settings = fetch_settings.settings_from_config({})
    settings.update({
        "downloader": "bilibili", "use_proxy": False, "proxy_address": "",
        "no_credential": False, "download_high_res": True,
        "use_oauth": False, "use_custom_po_token": False,
        "use_auto_po_token": False, "po_token": "", "visitor_data": "",
        "youtube_channel": "@chunithm_humen",
        "cookies_from_browser": "", "cookies_file": "",
        "use_youtube_api": False,
        "youtube_api_key": "", "search_max_results": 5,
        "search_scan_pages": 2, "search_wait_time": [5, 10],
        "search_concurrency": 1, "download_concurrency": 1,
    })
    return settings


class FetchSettingsTest(unittest.TestCase):
    def test_setting_keys_are_the_same_twenty(self):
        self.assertEqual(len(fetch_settings.SETTING_KEYS), 20)
        self.assertEqual(len(set(fetch_settings.SETTING_KEYS)), 20)
        self.assertEqual(set(fetch_settings.SETTING_KEYS), set(_settings()))

    def test_settings_from_empty_config_yields_documented_defaults(self):
        self.assertEqual(fetch_settings.settings_from_config({}), {
            "downloader": "bilibili",
            "use_proxy": False,
            "proxy_address": "127.0.0.1:7890",
            "no_credential": False,
            "download_high_res": True,
            "use_oauth": False,
            "use_custom_po_token": False,
            "use_auto_po_token": False,
            "po_token": "",
            "visitor_data": "",
            "youtube_channel": "@chunithm_humen",
            "cookies_from_browser": "",
            "cookies_file": "",
            "use_youtube_api": False,
            "youtube_api_key": "",
            "search_max_results": 5,
            "search_scan_pages": 2,
            "search_wait_time": [5, 10],
            "search_concurrency": 1,
            "download_concurrency": 1,
        })

    def test_search_concurrency_default_depends_on_downloader(self):
        for downloader, expected in (("yt-dlp", 3), ("youtube", 3), ("bilibili", 1)):
            with self.subTest(downloader=downloader):
                settings = fetch_settings.settings_from_config(
                    {"DOWNLOADER": downloader})
                self.assertEqual(settings["search_concurrency"], expected)
                self.assertEqual(settings["download_concurrency"], 1)

    def test_settings_from_config_maps_uppercase_keys(self):
        config = {
            "DOWNLOADER": "youtube", "USE_PROXY": True,
            "PROXY_ADDRESS": "10.0.0.1:1080", "NO_BILIBILI_CREDENTIAL": True,
            "DOWNLOAD_HIGH_RES": False, "USE_OAUTH": True,
            "SEARCH_MAX_RESULTS": 9, "SEARCH_SCAN_PAGES": 3,
            "SEARCH_WAIT_TIME": (1, 2), "YOUTUBE_CHANNEL": "@custom",
            "SEARCH_CONCURRENCY": 5, "DOWNLOAD_CONCURRENCY": 8,
            "CUSTOMER_PO_TOKEN": {"po_token": "PO", "visitor_data": "VD"},
        }
        settings = fetch_settings.settings_from_config(config)
        self.assertEqual(settings["downloader"], "youtube")
        self.assertTrue(settings["use_proxy"])
        self.assertEqual(settings["proxy_address"], "10.0.0.1:1080")
        self.assertTrue(settings["no_credential"])
        self.assertFalse(settings["download_high_res"])
        self.assertTrue(settings["use_oauth"])
        self.assertEqual(settings["search_max_results"], 9)
        self.assertEqual(settings["search_scan_pages"], 3)
        self.assertEqual(settings["search_wait_time"], (1, 2))
        self.assertEqual(settings["search_concurrency"], 5)
        self.assertEqual(settings["download_concurrency"], 8)
        self.assertEqual(settings["youtube_channel"], "@custom")
        self.assertEqual(settings["po_token"], "PO")
        self.assertEqual(settings["visitor_data"], "VD")

    def test_fingerprint_is_stable_and_normalizes_lists(self):
        settings = _settings()
        first = fetch_settings.settings_fingerprint(settings)
        self.assertEqual(first, fetch_settings.settings_fingerprint(dict(settings)))
        self.assertEqual(len(first), 20)
        as_tuple = dict(settings, search_wait_time=(5, 10))
        self.assertEqual(first, fetch_settings.settings_fingerprint(as_tuple),
                         "列表與元組要算同一個指紋")

    def test_fingerprint_changes_when_one_value_changes(self):
        settings = _settings()
        baseline = fetch_settings.settings_fingerprint(settings)
        changed = dict(settings, search_wait_time=[5, 11])
        self.assertNotEqual(baseline, fetch_settings.settings_fingerprint(changed))

    def test_fingerprint_ignores_unknown_keys(self):
        settings = _settings()
        noisy = dict(settings, not_a_setting="x")
        self.assertEqual(fetch_settings.settings_fingerprint(settings),
                         fetch_settings.settings_fingerprint(noisy))


class ApplyFetchSettingsTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(fetch_settings, "write_global_config")
        self.write = patcher.start()
        self.addCleanup(patcher.stop)

    def test_base_keys_are_written_and_config_is_returned(self):
        settings = _settings()
        config = {}
        result = fetch_settings.apply_fetch_settings(config, settings)
        self.assertIs(result, config)
        self.assertEqual(config["DOWNLOADER"], "bilibili")
        self.assertEqual(config["USE_PROXY"], False)
        self.assertEqual(config["PROXY_ADDRESS"], "")
        self.assertEqual(config["NO_BILIBILI_CREDENTIAL"], False)
        self.assertEqual(config["DOWNLOAD_HIGH_RES"], True)
        self.assertEqual(config["SEARCH_MAX_RESULTS"], 5)
        self.assertEqual(config["SEARCH_SCAN_PAGES"], 2)
        self.assertEqual(config["SEARCH_WAIT_TIME"], [5, 10])
        self.assertEqual(config["SEARCH_CONCURRENCY"], 1)
        self.assertEqual(config["DOWNLOAD_CONCURRENCY"], 1)
        self.write.assert_called_once_with(config)

    def test_wait_time_is_stored_as_a_list_copy(self):
        settings = dict(_settings(), search_wait_time=(7, 8))
        config = {}
        fetch_settings.apply_fetch_settings(config, settings)
        self.assertEqual(config["SEARCH_WAIT_TIME"], [7, 8])
        self.assertIsInstance(config["SEARCH_WAIT_TIME"], list)

    def test_yt_dlp_branch_writes_channel_and_cookies(self):
        settings = dict(_settings(), downloader="yt-dlp",
                        youtube_channel="@chan", cookies_from_browser="firefox",
                        cookies_file="D:\\cookies.txt", use_youtube_api=True)
        config = {}
        fetch_settings.apply_fetch_settings(config, settings)
        self.assertEqual(config["YOUTUBE_CHANNEL"], "@chan")
        self.assertEqual(config["COOKIES_FROM_BROWSER"], "firefox")
        self.assertEqual(config["COOKIES_FILE"], "D:\\cookies.txt")
        self.assertNotIn("USE_YOUTUBE_API", config)
        self.assertNotIn("CUSTOMER_PO_TOKEN", config)

    def test_youtube_api_branch_writes_api_credentials(self):
        settings = dict(_settings(), downloader="youtube", use_youtube_api=True,
                        youtube_api_key="KEY", use_custom_po_token=True,
                        po_token="PO", visitor_data="VD")
        config = {}
        fetch_settings.apply_fetch_settings(config, settings)
        self.assertTrue(config["USE_YOUTUBE_API"])
        self.assertEqual(config["YOUTUBE_API_KEY"], "KEY")
        self.assertNotIn("CUSTOMER_PO_TOKEN", config,
                         "走 API 時不寫 PO Token 設定")

    def test_youtube_oauth_branch_does_not_write_po_token(self):
        settings = dict(_settings(), downloader="youtube", use_youtube_api=False,
                        use_oauth=True, use_custom_po_token=True)
        config = {}
        fetch_settings.apply_fetch_settings(config, settings)
        self.assertTrue(config["USE_OAUTH"])
        self.assertNotIn("CUSTOMER_PO_TOKEN", config)

    def test_youtube_po_token_branch_writes_nested_config(self):
        settings = dict(_settings(), downloader="youtube", use_youtube_api=False,
                        use_oauth=False, use_custom_po_token=True,
                        use_auto_po_token=False, po_token="PO", visitor_data="VD")
        config = {}
        fetch_settings.apply_fetch_settings(config, settings)
        self.assertTrue(config["USE_CUSTOM_PO_TOKEN"])
        self.assertFalse(config["USE_AUTO_PO_TOKEN"])
        self.assertEqual(config["CUSTOMER_PO_TOKEN"],
                         {"po_token": "PO", "visitor_data": "VD"})

    def test_apply_then_read_is_a_round_trip(self):
        settings = _settings()
        config = {}
        fetch_settings.apply_fetch_settings(config, settings)
        self.assertEqual(fetch_settings.settings_from_config(config), settings)


class InitDownloaderTest(unittest.TestCase):
    def test_unknown_or_missing_downloader_returns_none(self):
        self.assertIsNone(fetch_settings.init_downloader({"downloader": "nope"}))
        self.assertIsNone(fetch_settings.init_downloader({}))

    def test_known_downloader_is_delegated_to_factory(self):
        sentinel = object()
        settings = _settings()
        with mock.patch.object(fetch_settings, "create_downloader",
                               return_value=sentinel) as factory:
            self.assertIs(fetch_settings.init_downloader(settings), sentinel)
        factory.assert_called_once_with(settings)


class CredentialStateTest(unittest.TestCase):
    def test_missing_and_present_credential(self):
        with tempfile.TemporaryDirectory() as base:
            path = os.path.join(base, "cred.pkl")
            with mock.patch.object(fetch_settings, "CREDENTIAL_PATH", path):
                self.assertEqual(fetch_settings.credential_state(), (False, 0))
                with open(path, "wb") as handle:
                    handle.write(b"x")
                exists, mtime = fetch_settings.credential_state()
            self.assertTrue(exists)
            self.assertEqual(mtime, os.path.getmtime(path))


class VersionPickerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = self._tmp.name

    def _meta(self, region, save_id="20250101_120000", user="tester"):
        save_dir = os.path.join(self.base, user, save_id)
        os.makedirs(save_dir, exist_ok=True)
        meta_file = os.path.join(save_dir, "save_meta.json")
        with open(meta_file, "w", encoding="utf-8") as handle:
            json.dump({"region": region}, handle)
        return {"meta_file": meta_file}

    def test_version_state_keys_are_the_three_legacy_keys(self):
        self.assertEqual(version_picker.VERSION_STATE_KEYS,
                         ("version_ref", "version_cmp1", "version_cmp2"))

    def test_read_region_accepts_only_known_regions(self):
        for region in ("CN", "INT", "JP"):
            self.assertEqual(version_picker.read_region(self._meta(region)), region)
        self.assertEqual(version_picker.read_region(self._meta("XX")), "")
        self.assertEqual(version_picker.read_region({"meta_file": ""}), "")
        self.assertEqual(version_picker.read_region({}), "")

    def test_selection_token_is_user_save_and_region(self):
        save_paths = self._meta("JP")
        self.assertEqual(version_picker.selection_token(save_paths),
                         ("tester", "20250101_120000", "JP"))

    def test_selected_versions_filters_falsy_values_in_order(self):
        self.assertEqual(version_picker.selected_versions(None), [])
        self.assertEqual(version_picker.selected_versions({}), [])
        self.assertEqual(
            version_picker.selected_versions({
                "version_ref": "A", "version_cmp1": "", "version_cmp2": None}),
            ["A"])
        self.assertEqual(
            version_picker.selected_versions({
                "version_ref": "A", "version_cmp1": "B", "version_cmp2": "C"}),
            ["A", "B", "C"])

    def test_selected_versions_for_requires_matching_sync_token(self):
        save_paths = self._meta("CN")
        token = version_picker.selection_token(save_paths)
        state = {"version_ref": "A", "version_cmp1": "B", "_version_ref_sync_token": token}
        self.assertEqual(version_picker.selected_versions_for(save_paths, state),
                         ["A", "B"])

    def test_selected_versions_for_rejects_other_saves_selection(self):
        save_paths = self._meta("CN")
        stale = {"version_ref": "A", "_version_ref_sync_token": ("other", "save", "JP")}
        self.assertIsNone(version_picker.selected_versions_for(save_paths, stale))
        self.assertIsNone(version_picker.selected_versions_for(save_paths, {}))
        # 記號對但三個選擇都空 -> None，呼叫端走單一版面
        token = version_picker.selection_token(save_paths)
        empty = {"_version_ref_sync_token": token}
        self.assertIsNone(version_picker.selected_versions_for(save_paths, empty))

    def test_load_song_indexes_with_empty_libraries_is_an_empty_index_map(self):
        with mock.patch.object(version_picker, "load_config", return_value=[]), \
             mock.patch.object(version_picker, "_load_optional_json", return_value=[]):
            indexes = version_picker.load_song_indexes()
        self.assertIsInstance(indexes, dict)
        self.assertEqual(set(indexes), {"CN", "CN_TITLE", "JP", "INT", "INT_ID"})
        self.assertEqual(indexes, {"CN": {}, "CN_TITLE": {}, "JP": {},
                                   "INT": {}, "INT_ID": {}})

    def test_load_song_indexes_returns_none_when_library_is_missing(self):
        # 契約觀察：缺曲庫是「回 None」，不是空 dict；呼叫端要自己判 None。
        with mock.patch.object(version_picker, "load_config",
                               side_effect=FileNotFoundError("missing")):
            self.assertIsNone(version_picker.load_song_indexes())

    def test_load_song_indexes_swallows_any_library_error(self):
        with mock.patch.object(version_picker, "load_config",
                               side_effect=RuntimeError("boom")):
            self.assertIsNone(version_picker.load_song_indexes())


class PkceTest(unittest.TestCase):
    def test_verifier_length_and_charset(self):
        for _ in range(10):
            verifier = oauth_utils.generate_code_verifier()
            self.assertGreaterEqual(len(verifier), 43)
            self.assertLessEqual(len(verifier), 128)
            self.assertRegex(verifier, r"^[A-Za-z0-9_-]+$")

    def test_verifier_is_random_per_call(self):
        self.assertEqual(len({oauth_utils.generate_code_verifier() for _ in range(20)}), 20)

    def test_challenge_matches_rfc7636_test_vector(self):
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        self.assertEqual(oauth_utils.generate_code_challenge(verifier),
                         "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")

    def test_challenge_is_deterministic_and_base64url_without_padding(self):
        challenge = oauth_utils.generate_code_challenge("abc")
        self.assertEqual(challenge, oauth_utils.generate_code_challenge("abc"))
        self.assertEqual(len(challenge), 43)
        self.assertNotIn("=", challenge)
        self.assertRegex(challenge, r"^[A-Za-z0-9_-]+$")

    def test_pop_auth_result_returns_none_for_unknown_server(self):
        # 授權流程的模組狀態已搬到 app_ui.oauth_login（core 不再有 _rt / pop_auth_result）
        with mock.patch.object(oauth_login, "_rt", {"pending": None, "result": None}):
            self.assertIsNone(oauth_login.pop_auth_result("fish"))
            self.assertIsNone(oauth_login.pop_auth_result("lxns"))


class OAuthSplitTest(unittest.TestCase):
    """硬規則 2：core 只留純資料與令牌接口，回呼監聽留在 app_ui。"""

    def test_core_oauth_utils_keeps_only_token_interface(self):
        for name in ("generate_code_verifier", "generate_code_challenge",
                     "exchange_lxns_token", "refresh_lxns_token", "save_lxns_token",
                     "load_lxns_token", "clear_lxns_token", "get_lxns_access_token",
                     "is_lxns_logged_in", "exchange_fish_token", "refresh_fish_token",
                     "save_fish_token", "load_fish_token", "clear_fish_token",
                     "get_fish_access_token", "is_fish_logged_in"):
            self.assertTrue(callable(getattr(oauth_utils, name, None)), name)
        for name in ("begin_auth", "pop_auth_result", "_CallbackHandler",
                     "_IPv4CallbackServer", "_IPv6CallbackServer", "_page",
                     "_ensure_callback_server", "_handle_callback"):
            self.assertFalse(hasattr(oauth_utils, name), f"{name} 應已搬到 app_ui.oauth_login")
        self.assertTrue(callable(oauth_login.begin_auth))
        self.assertTrue(callable(oauth_login.pop_auth_result))
        for name in ("_CallbackHandler", "_IPv4CallbackServer", "_IPv6CallbackServer",
                     "_page", "_port_holder_hint", "_ensure_callback_server",
                     "_handle_callback"):
            self.assertTrue(hasattr(oauth_login, name), name)

    def test_core_oauth_utils_has_no_callback_server_imports(self):
        path = os.path.join(ROOT, "core", "oauth_utils.py")
        with open(path, "r", encoding="utf-8") as handle:
            source = handle.read()
        for token in ("http.server", "socketserver", "webbrowser",
                      "BaseHTTPRequestHandler", "ThreadingHTTPServer"):
            self.assertNotIn(token, source, f"core/oauth_utils.py 不准出現 {token}")

    def test_login_module_imports_no_ui_framework(self):
        path = os.path.join(ROOT, "app_ui", "oauth_login.py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                roots.add((node.module or "").split(".")[0])
        self.assertEqual(roots & {"streamlit", "nicegui"}, set(),
                         "app_ui/oauth_login.py 不准 import UI 框架（測試要能不起 UI）")

    def test_cred_dir_is_anchored_on_app_root(self):
        self.assertTrue(os.path.isabs(oauth_utils.CRED_DIR))
        self.assertEqual(os.path.realpath(oauth_utils.CRED_DIR),
                         os.path.realpath(os.path.join(ROOT, "cred_datas")))
        self.assertEqual(os.path.dirname(oauth_utils.LXNS_TOKEN_FILE),
                         oauth_utils.CRED_DIR)
        self.assertEqual(os.path.dirname(oauth_utils.FISH_TOKEN_FILE),
                         oauth_utils.CRED_DIR)


class IntroBackgroundTest(unittest.TestCase):
    def test_theme_name_strips_one_custom_prefix_and_defaults(self):
        self.assertEqual(intro_background.theme_name("custom_default"), "default")
        self.assertEqual(intro_background.theme_name("custom_mmj"), "mmj")
        self.assertEqual(intro_background.theme_name("default"), "default")
        self.assertEqual(intro_background.theme_name(""), "default")
        self.assertEqual(intro_background.theme_name(None), "default")
        # 只剝一層：custom_custom_x -> custom_x，不是 x
        self.assertEqual(intro_background.theme_name("custom_custom_x"), "custom_x")

    def test_unknown_theme_uses_shared_background(self):
        theme = "c2_contract_no_such_theme"
        self.assertEqual(intro_background.theme_bg_kind(theme), "")
        self.assertEqual(intro_background.intro_bg_still(theme), "")
        self.assertEqual(intro_background.intro_bg_video(theme), "")

    def test_is_video_usable_rejects_nonexistent_path_without_probing(self):
        missing = os.path.join(tempfile.gettempdir(), "c2_contract_no_such_video.mp4")
        with mock.patch.object(intro_background.subprocess, "run") as runner:
            self.assertFalse(intro_background.is_video_usable(missing))
        runner.assert_not_called()

    def test_is_video_usable_rejects_empty_file_without_probing(self):
        with tempfile.TemporaryDirectory() as base:
            path = os.path.join(base, "empty.mp4")
            open(path, "wb").close()
            with mock.patch.object(intro_background.subprocess, "run") as runner:
                self.assertFalse(intro_background.is_video_usable(path))
            runner.assert_not_called()

    def test_bg_paths_shape_and_custom_prefix_stripping(self):
        paths = intro_background._bg_paths("custom_mmj")
        self.assertEqual(set(paths), {"dir", "img", "img_bak", "vid", "vid_bak", "cache"})
        self.assertTrue(paths["dir"].endswith(os.path.join("Base", "intro", "mmj")))
        self.assertTrue(paths["img"].endswith("Background.png"))
        self.assertTrue(paths["img_bak"].endswith("Background_bak.png"))
        self.assertTrue(paths["vid"].endswith("Background.mp4"))
        self.assertTrue(paths["vid_bak"].endswith("Background_bak.mp4"))
        self.assertTrue(paths["cache"].endswith("bg_intro_mmj.mp4"))
        self.assertEqual(intro_background._bg_paths("mmj"), paths)

    def test_bg_paths_reject_empty_theme_names(self):
        for theme in ("", None, "   ", "custom_"):
            self.assertEqual(intro_background._bg_paths(theme), {}, repr(theme))


class SettingsBoundaryTest(unittest.TestCase):
    MODULES = ("fetch_settings.py", "version_picker.py", "oauth_utils.py",
               "intro_background.py")

    def test_settings_modules_import_no_ui_or_legacy_modules(self):
        for name in self.MODULES:
            path = os.path.join(ROOT, "core", name)
            with open(path, "r", encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            roots = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    roots.add((node.module or "").split(".")[0])
            self.assertEqual(roots & FORBIDDEN, set(), f"core/{name} 不准 import UI 框架或 utils")


if __name__ == "__main__":
    unittest.main()
