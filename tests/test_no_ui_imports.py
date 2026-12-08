"""守門測試：切分邊界的硬性檢查。

這幾條不是測功能，是防止架構回退：
1. `core/` 與 `cli`（`cli.py` 或 `cli/`）不准 import streamlit、nicegui、utils。
2. 全倉任何 .py 不准 import streamlit（舊模組已從 v2 刪除，要對照去凍結舊倉庫）。
3. requirements.txt 不准出現 streamlit（首跑鏈不裝它）。
"""
from __future__ import annotations

import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN_UI = {"streamlit", "nicegui"}
FORBIDDEN_LEGACY = {"utils"}
SKIP_DIRS = {".git", ".venv", "tools", "_tmp", "__pycache__", ".pytest_cache"}


def _python_files(*paths):
    for base in paths:
        if os.path.isfile(base):
            yield base
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if name.endswith(".py"):
                    yield os.path.join(dirpath, name)


def _imported_roots(path):
    """回傳一個檔案 import 到的所有頂層模組名（含 `import a, b as c` 這種寫法）。"""
    with open(path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # 相對 import，不關外部框架
                continue
            module = (node.module or "").split(".")[0]
            if module:
                roots.add(module)
    return roots


class CoreBoundaryTest(unittest.TestCase):
    def test_core_has_no_ui_or_legacy_imports(self):
        core_dir = os.path.join(ROOT, "core")
        self.assertTrue(os.path.isdir(core_dir), "core/ 不存在")
        offenders = []
        for path in _python_files(core_dir):
            bad = _imported_roots(path) & (FORBIDDEN_UI | FORBIDDEN_LEGACY)
            if bad:
                offenders.append(f"{os.path.relpath(path, ROOT)} -> {sorted(bad)}")
        self.assertEqual(offenders, [], "core/ 不准 import UI 框架或 utils")

    def test_cli_has_no_ui_or_legacy_imports(self):
        targets = [os.path.join(ROOT, "cli.py"), os.path.join(ROOT, "cli")]
        existing = [p for p in targets if os.path.exists(p)]
        self.assertTrue(existing, "找不到 cli.py 或 cli/")
        offenders = []
        for path in _python_files(*existing):
            bad = _imported_roots(path) & (FORBIDDEN_UI | FORBIDDEN_LEGACY)
            if bad:
                offenders.append(f"{os.path.relpath(path, ROOT)} -> {sorted(bad)}")
        self.assertEqual(offenders, [], "cli 不准 import UI 框架或 utils")

    def test_no_streamlit_import_anywhere(self):
        offenders = []
        for path in _python_files(ROOT):
            if _imported_roots(path) & {"streamlit"}:
                offenders.append(os.path.relpath(path, ROOT))
        self.assertEqual(offenders, [], "v2 已不再裝 streamlit，任何檔案都不准 import 它")

    def test_requirements_have_no_streamlit(self):
        req = os.path.join(ROOT, "requirements.txt")
        with open(req, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f]
        # 只看真正的依賴行；註解可以提到 streamlit（說明為什麼移除）。
        requirements = [ln for ln in lines if ln and not ln.startswith("#")]
        offenders = [ln for ln in requirements if "streamlit" in ln.lower()]
        self.assertEqual(offenders, [], "requirements.txt 不准再有 streamlit 依賴")


if __name__ == "__main__":
    unittest.main()
