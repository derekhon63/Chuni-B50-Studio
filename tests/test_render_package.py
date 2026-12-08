"""渲染套件收口守門：`core/render_cpu.py` 與 `core/ffmpeg.py` 必須可 import 且不碰 UI／舊模組。

背景（2026-12-09）：`core/render_gpu/`（QuadRenderer／SafeRender／QuadAccel…共 4,346 行）已
整包刪除，渲染只剩 CPU 的 FFmpeg 管線；原本 RenderIO 裡被 render_cpu 實際引用到的符號收進
`core/ffmpeg.py`。這個測試釘住三件事：

1. 兩個模組都能在乾淨子進程 import（不靠本測試進程的載入順序）。
2. `core.render_cpu` 依賴的延遲 import 目標都在 `core.ffmpeg` 裡（缺了會在渲染中途才炸）。
3. `core.render_gpu` 不會回來——以前的版本把「整包可 import」當守門，結果守的是一個
   本來就該消失的套件。
"""
from __future__ import annotations

import ast
import importlib
import importlib.util
import os
import subprocess
import sys
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

RENDER_MODULES = (
    "core.render_cpu",
    "core.ffmpeg",
)
FORBIDDEN = {"streamlit", "nicegui", "utils"}

# render_cpu 在函式內延遲 import 的符號：模組本身 import 不會碰到，缺了要到渲染時才炸。
FFMPEG_SYMBOLS = (
    "get_ffmpeg_binary", "resolve_encoder", "encoder_tuning", "run_owned_complete",
    "render_checkpoint", "_measure_audio_rms", "is_transient_lock_error",
)
RENDER_CPU_SYMBOLS = (
    "gen_black_video", "render_all_video_clips", "concat_clip_list",
    "combine_full_video_direct", "board_has_transparency", "clip_is_fresh",
)


def _render_files():
    base = os.path.join(APP_ROOT, "core")
    yield os.path.join(base, "render_cpu.py")
    yield os.path.join(base, "ffmpeg.py")


class RenderPackageImportTest(unittest.TestCase):
    def test_all_render_modules_import(self):
        for module in RENDER_MODULES:
            with self.subTest(module=module):
                importlib.import_module(module)

    def test_fresh_process_imports_each_module(self):
        """乾淨子進程逐一 import：證明不是靠本測試進程的載入順序才成立。"""
        for module in RENDER_MODULES:
            with self.subTest(module=module):
                proc = subprocess.run(
                    [sys.executable, "-c", f"import {module}"],
                    cwd=APP_ROOT, capture_output=True, text=True, timeout=120,
                )
                self.assertEqual(
                    proc.returncode, 0,
                    f"{module} 在乾淨進程 import 失敗：{proc.stderr[-800:]}",
                )

    def test_delayed_symbols_exist(self):
        """render_cpu 對 core.ffmpeg 的延遲 import 目標必須存在（不然呼叫時才炸）。"""
        render_cpu = importlib.import_module("core.render_cpu")
        ffmpeg = importlib.import_module("core.ffmpeg")
        for name in RENDER_CPU_SYMBOLS:
            self.assertTrue(hasattr(render_cpu, name), f"core.render_cpu 缺 {name}")
        for name in FFMPEG_SYMBOLS:
            self.assertTrue(hasattr(ffmpeg, name), f"core.ffmpeg 缺 {name}")

    def test_render_gpu_package_is_gone(self):
        """整包刪掉的東西不許以任何形式回來（含殘留的 __pycache__／空目錄）。"""
        self.assertIsNone(importlib.util.find_spec("core.render_gpu"))
        self.assertFalse(os.path.exists(os.path.join(APP_ROOT, "core", "render_gpu")))

    def test_no_ui_or_legacy_imports(self):
        offenders = []
        for path in _render_files():
            with open(path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
            for node in ast.walk(tree):
                roots = []
                if isinstance(node, ast.Import):
                    roots = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    roots = [(node.module or "").split(".")[0]]
                for root in roots:
                    if root in FORBIDDEN:
                        offenders.append(f"{os.path.basename(path)}:{node.lineno} {root}")
        self.assertEqual(offenders, [], "render 套件不准 import UI 框架或舊 utils")


if __name__ == "__main__":
    unittest.main()
