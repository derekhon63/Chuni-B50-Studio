"""UI 結構守門測試：把 UI 紅線變成可執行的檢查（現行 `ui_nicegui/`，舊包 `app_ui/` 同樣受檢）。

不是測功能，是防架構回退：

1. `app_ui/**/*.py` 不准直接檔案 I/O／叫外部命令：`open()`、`json.load/dump`、
   `read_text/write_text`、`os` 的 stat／刪改、`shutil`、`subprocess`、`yt_dlp`、`pathlib`。
   資料一律經 core（`/media` 的檔案大小也走 `core.media.file_size`）。
2. `on_*` 事件回呼 ≤30 行（回呼只改狀態＋調單個 core 入口＋回饋 UI）。
3. `on_click=`／`on_change=` 不准內聯 lambda（要具名函式，失敗才有棧可查）。
4. 頁面檔 ≤400 行（超過就拆子面板，不為湊行數拆碎）。
5. 五個頁面真的有接上：`app.py` 要有五個 `register(...)`，且五個路由都有 decorator。
6. 前端資產由 `core.frontend_assets` 讀（UI 不開檔）。
7. core 與 cli 不准 import `app_ui`（拔掉 UI 皮，CLI 要能單獨跑）。
"""
from __future__ import annotations

import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(ROOT, "ui_nicegui")
LEGACY_UI_DIR = os.path.join(ROOT, "app_ui")
PAGES_DIR = os.path.join(UI_DIR, "pages")
UI_DIRS = (UI_DIR, LEGACY_UI_DIR)
SKIP_DIRS = {"__pycache__"}
CALLBACK_MAX_LINES = 30
PAGE_MAX_LINES = 400
FORBIDDEN_IMPORT_ROOTS = {"subprocess", "yt_dlp", "shutil", "pathlib"}
# os 底下「會碰檔案內容或狀態」的動作；純路徑運算（abspath／join／normcase…）不在內。
OS_SIDE_EFFECTS = {
    "system", "popen", "remove", "unlink", "rename", "replace", "rmdir", "mkdir",
    "makedirs", "chmod", "startfile", "scandir", "listdir", "walk", "stat",
    "getsize", "getmtime", "getctime", "isfile", "isdir", "exists",
    "execv", "execvp", "spawnl", "spawnv",
}
FILE_IO_ATTRS = {"read_text", "write_text", "read_bytes", "write_bytes"}
JSON_FILE_ATTRS = {"load", "dump"}
CALLBACK_KEYWORDS = {"on_click", "on_change", "on_value_change"}
EXPECTED_ROUTES = {"/save", "/prepare", "/edit", "/export", "/settings"}
EXPECTED_PAGES = ("save", "prepare", "edit", "export", "settings")


def _ui_files():
    for base in UI_DIRS:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if name.endswith(".py"):
                    yield os.path.join(dirpath, name)


def _parse(path):
    with open(path, "r", encoding="utf-8") as handle:
        return ast.parse(handle.read(), filename=path)


def _rel(path):
    return os.path.relpath(path, ROOT)


def _dotted(node) -> str:
    """把 `a.b.c` 這種呼叫目標還原成點號字串（支援被 import as 別名的寫法）。"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _import_offences(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_IMPORT_ROOTS:
                    found.append((node.lineno, f"import {alias.name}"))
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level:
                continue
            if root in FORBIDDEN_IMPORT_ROOTS:
                found.append((node.lineno, f"from {node.module} import ..."))
            elif root == "os":
                for alias in node.names:
                    if alias.name in OS_SIDE_EFFECTS:
                        found.append((node.lineno, f"from os import {alias.name}"))
    return found


def _file_io_offences(tree):
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open":
            found.append((node.lineno, "open()"))
            continue
        name = _dotted(func)
        if not name:
            continue
        leaf = name.rsplit(".", 1)[-1]
        root = name.split(".", 1)[0]
        if leaf in FILE_IO_ATTRS:
            found.append((node.lineno, f"{leaf}()"))
        elif root == "json" and leaf in JSON_FILE_ATTRS:
            found.append((node.lineno, f"json.{leaf}()"))
        elif root == "io" and leaf == "open":
            found.append((node.lineno, "io.open()"))
        elif root == "os" and leaf in OS_SIDE_EFFECTS:
            found.append((node.lineno, f"{name}()"))
        elif root in FORBIDDEN_IMPORT_ROOTS:
            found.append((node.lineno, f"{name}()"))
    return found


def _is_docstring(stmt) -> bool:
    return (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str))


def _callback_lines(func) -> int:
    body = [stmt for stmt in func.body if not _is_docstring(stmt)]
    if not body:
        return 0
    return body[-1].end_lineno - body[0].lineno + 1


def _callback_offences(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("on_"):
            lines = _callback_lines(node)
            if lines > CALLBACK_MAX_LINES:
                found.append((node.lineno,
                              f"{node.name} 有 {lines} 行（上限 {CALLBACK_MAX_LINES}）"))
    return found


def _lambda_offences(tree):
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg in CALLBACK_KEYWORDS and isinstance(keyword.value, ast.Lambda):
                found.append((node.lineno, f"{keyword.arg}=lambda（要改成具名函式）"))
    return found


def _registered_routes(tree):
    routes = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            if call is None or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr != "page" or not call.args:
                continue
            arg = call.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                routes.add(arg.value)
    return routes


def _app_register_calls(tree):
    """`app.py` 裡有幾個 `xxx.register(...)`（頁面接線）。"""
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "register":
            count += 1
    return count


class UiFileIOTest(unittest.TestCase):
    def test_app_ui_has_no_direct_file_io_or_commands(self):
        offenders = []
        for path in _ui_files():
            tree = _parse(path)
            for lineno, detail in _file_io_offences(tree) + _import_offences(tree):
                offenders.append(f"{_rel(path)}:{lineno} {detail}")
        self.assertEqual(offenders, [], "UI 層不准直接檔案 I/O／叫外部命令（一律走 core）")


class UiCallbackTest(unittest.TestCase):
    def test_callbacks_are_short(self):
        offenders = []
        for path in _ui_files():
            for lineno, detail in _callback_offences(_parse(path)):
                offenders.append(f"{_rel(path)}:{lineno} {detail}")
        self.assertEqual(offenders, [], f"on_* 回呼要 ≤{CALLBACK_MAX_LINES} 行")

    def test_callbacks_are_named(self):
        offenders = []
        for path in _ui_files():
            for lineno, detail in _lambda_offences(_parse(path)):
                offenders.append(f"{_rel(path)}:{lineno} {detail}")
        self.assertEqual(offenders, [], "事件回呼要具名（不准內聯 lambda）")


class UiPageTest(unittest.TestCase):
    def test_page_files_are_not_too_long(self):
        offenders = []
        for name in sorted(os.listdir(PAGES_DIR)):
            if not name.endswith(".py"):
                continue
            path = os.path.join(PAGES_DIR, name)
            with open(path, "r", encoding="utf-8") as handle:
                count = sum(1 for _ in handle)
            if count > PAGE_MAX_LINES:
                offenders.append(f"{_rel(path)} 有 {count} 行（上限 {PAGE_MAX_LINES}）")
        self.assertEqual(offenders, [], "頁面檔超過上限要拆子面板")

    def test_all_five_routes_are_registered(self):
        routes = set()
        for path in _ui_files():
            routes |= _registered_routes(_parse(path))
        missing = EXPECTED_ROUTES - routes
        self.assertEqual(sorted(missing), [], f"缺少頁面路由註冊：{sorted(missing)}")

    def test_app_py_wires_all_five_pages(self):
        app_path = os.path.join(ROOT, "app.py")
        tree = _parse(app_path)
        count = _app_register_calls(tree)
        self.assertGreaterEqual(count, 5, "app.py 沒有把五個頁面 register 起來")
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                    "ui_nicegui.pages"):
                modules |= {alias.name for alias in node.names}
        for name in EXPECTED_PAGES:
            self.assertIn(name, modules, f"app.py 沒有 import {name}")


class UiBoundaryTest(unittest.TestCase):
    def test_core_and_cli_do_not_import_app_ui(self):
        targets = [os.path.join(ROOT, "cli.py"), os.path.join(ROOT, "core")]
        offenders = []
        for base in targets:
            paths = [base] if os.path.isfile(base) else [
                os.path.join(dirpath, name)
                for dirpath, dirnames, filenames in os.walk(base)
                for name in filenames if name.endswith(".py")
                and not set(dirpath.split(os.sep)) & SKIP_DIRS
            ]
            for path in paths:
                tree = _parse(path)
                for node in ast.walk(tree):
                    roots = set()
                    if isinstance(node, ast.Import):
                        roots = {alias.name.split(".")[0] for alias in node.names}
                    elif isinstance(node, ast.ImportFrom) and not node.level:
                        roots = {(node.module or "").split(".")[0]}
                    if "app_ui" in roots:
                        offenders.append(_rel(path))
        self.assertEqual(offenders, [], "core／cli 不准 import app_ui（拔掉 UI 皮要能單獨跑）")


class UiImportTest(unittest.TestCase):
    """五頁模組要真的 import 得起來（只 import，不建頁、不起 server）。"""

    MODULES = (
        "ui_nicegui.session",
        "ui_nicegui.status",
        "ui_nicegui.widgets",
        "ui_nicegui.shell",
        "ui_nicegui.api_edit",
        "ui_nicegui.api_media",
        "ui_nicegui.api_preview",
        "ui_nicegui.oauth",
        "ui_nicegui.pages.save",
        "ui_nicegui.pages.save_library",
        "ui_nicegui.pages.prepare",
        "ui_nicegui.pages.prepare_sources",
        "ui_nicegui.pages.edit",
        "ui_nicegui.pages.export",
        "ui_nicegui.pages.settings",
        "ui_nicegui.pages.settings_downloader_panel",
    )

    def test_modules_import(self):
        import importlib

        if ROOT not in os.sys.path:
            os.sys.path.insert(0, ROOT)
        for name in self.MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)


class FrontendAssetTest(unittest.TestCase):
    def test_assets_exist_and_are_readable(self):
        from core import frontend_assets

        names = set(frontend_assets.list_assets())
        for expected in ("timeline.js", "timeline.css", "player.js", "player.css"):
            self.assertIn(expected, names)
        self.assertIn("chugenTimeline", frontend_assets.read_asset("timeline.js"))
        # Program 監視器的單一 16:9 叠加舞台：入口函式與入出點夾制都要在資產裡。
        player_js = frontend_assets.read_asset("player.js")
        self.assertIn("chugenPlayer", player_js)
        self.assertIn("chugenRefreshPreview", player_js)

    def test_asset_name_cannot_escape_directory(self):
        from core import frontend_assets
        from core.contracts import CoreError

        for bad in ("", "../app.py", "sub/timeline.js", "app.py", "timeline.exe"):
            with self.subTest(name=bad):
                with self.assertRaises(CoreError):
                    frontend_assets.asset_path(bad)


class PlayerStageIsolationTest(unittest.TestCase):
    """P2／暗雷一：`<video id="pl-video">` 舞台不能被 0.6 秒輪詢的 refreshable 重建。

    這一條不是測畫面，是把「舞台只掛一次」變成可執行的檢查：
    - `edit.py` 任何 `@ui.refreshable` 的函式裡都不准再呼叫 `monitor_card`（那會重建舞台）；
    - 舞台骨架只由 `edit_player.py` 提供，`edit_panels.py` 不再持有。
    """

    def _refreshable_names(self, tree) -> set:
        names = set()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(target, ast.Attribute) and target.attr == "refreshable":
                    names.add(node.name)
        return names

    def _source(self, name: str) -> str:
        with open(os.path.join(PAGES_DIR, name), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_stage_is_not_built_inside_a_refreshable(self):
        tree = _parse(os.path.join(PAGES_DIR, "edit.py"))
        refreshables = self._refreshable_names(tree)
        self.assertTrue(refreshables, "edit.py 找不到任何 refreshable（結構改動後要更新這條測試）")
        offenders = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name not in refreshables:
                continue
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call):
                    target = _dotted(inner.func)
                elif isinstance(inner, ast.Name):
                    target = inner.id
                else:
                    continue
                if target.endswith("monitor_card") or target == "PLAYER_STAGE_HTML":
                    offenders.append(f"edit.py:{inner.lineno} 在 {node.name}() 內建立舞台")
        self.assertEqual(offenders, [], "舞台要建在 refreshable 之外，否則輪詢會銷毀 <video>")

    def test_stage_skeleton_lives_in_edit_player_only(self):
        self.assertIn("PLAYER_STAGE_HTML", self._source("edit_player.py"))
        self.assertIn('id="pl-video"', self._source("edit_player.py"))
        self.assertNotIn("PLAYER_STAGE_HTML", self._source("edit_panels.py"))
        self.assertTrue(os.path.isfile(os.path.join(PAGES_DIR, "edit_player.py")))

    def test_poll_only_refreshes_handles(self):
        """0.15 秒輪詢必須走 `_sync_panels` 的把手刷新，不准再呼叫 `.refresh()` 全部重來。"""
        source = self._source("edit.py")
        self.assertIn("ui.timer(0.15", source)
        self.assertIn("monitor[\"header\"]", source)
        self.assertIn("monitor[\"source\"]", source)


class PlayerContractTest(unittest.TestCase):
    """P3 的播放器契約（靜態檢查；互動行為由 `_tmp/smoke_player_goal.py` 實跑驗）。"""

    def _asset(self, name: str) -> str:
        with open(os.path.join(ROOT, "web", "components", name), "r", encoding="utf-8") as f:
            return f.read()

    def test_bug_b_single_playhead_exit(self):
        js = self._asset("player.js")
        self.assertIn("function pushPlayhead(", js)
        self.assertIn("chugen-nle-playhead", js)
        # 影片與靜態段都必須走同一個出口：loop 內只准呼叫 pushPlayhead，不准各自 dispatch。
        self.assertEqual(js.count("new CustomEvent('chugen-nle-playhead'"), 1)

    def test_bug_a_has_no_stop_playback_seek_back(self):
        js = self._asset("player.js")
        self.assertNotIn("stopPlayback", js)
        self.assertIn("function pauseHere(", js)
        # 暫停不得把時間寫回入點：pauseHere 本體不准出現 currentTime 或 clipIn。
        start = js.index("function pauseHere(")
        end = js.index("function settleAtEnd(")
        body = js[start:end]
        self.assertNotIn("currentTime", body)
        self.assertNotIn("clipIn", body)

    def test_three_zones_and_trim_controls(self):
        js = self._asset("player.js")
        for token in ("'PRE_IN'", "'IN_RANGE'", "'POST_OUT'", "var EPS = 0.05",
                      "type: 'set_trim'", "video_duration", "function setTrim("):
            self.assertIn(token, js)
        from ui_nicegui.pages import edit_player

        html = edit_player.PLAYER_STAGE_HTML
        for element_id in ("pl-transport", "pl-scrub", "pl-mark-in", "pl-mark-out",
                           "pl-playhead"):
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn("id=\"pl-video\"", html)

    def test_sequence_select_sync_compares_player_state(self):
        with open(os.path.join(PAGES_DIR, "edit.py"), "r", encoding="utf-8") as f:
            source = f.read()
        self.assertIn("chugenPlayer", source)
        self.assertIn("player.current()", source)


if __name__ == "__main__":
    unittest.main()
