"""渲染套件收口守門：`core/render_cpu.py` 與 `core/render_gpu/` 必須可 import 且不碰 UI／舊模組。

背景（2026-12-09）：`core/render_gpu/QuadRenderer.py` 等對 `core.render_cpu` 是延遲 import，
曾因該檔尚未搬入而「一 import 就 ModuleNotFoundError」；這個測試把「整包可 import」釘住，
避免以後又留下導入必崩的程式碼。
"""
from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

RENDER_MODULES = (
    "core.render_cpu",
    "core.render_gpu",
    "core.render_gpu.QuadAccel",
    "core.render_gpu.RenderIO",
    "core.render_gpu.QuadRenderer",
    "core.render_gpu.SafeRender",
    "core.render_gpu.IslandConcat",
)
FORBIDDEN = {"streamlit", "nicegui", "utils"}


def _render_files():
    base = os.path.join(APP_ROOT, "core")
    yield os.path.join(base, "render_cpu.py")
    gpu = os.path.join(base, "render_gpu")
    for name in sorted(os.listdir(gpu)):
        if name.endswith(".py"):
            yield os.path.join(gpu, name)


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
        """render_gpu 對 render_cpu／RenderIO 的延遲 import 目標必須存在（不然呼叫時才炸）。"""
        render_cpu = importlib.import_module("core.render_cpu")
        render_io = importlib.import_module("core.render_gpu.RenderIO")
        for name in ("gen_black_video", "render_all_video_clips", "concat_clip_list",
                     "combine_full_video_direct", "board_has_transparency", "clip_is_fresh"):
            self.assertTrue(hasattr(render_cpu, name), f"core.render_cpu 缺 {name}")
        for name in ("get_ffmpeg_binary", "resolve_encoder", "encoder_tuning",
                     "run_owned_complete", "render_checkpoint", "_measure_audio_rms"):
            self.assertTrue(hasattr(render_io, name), f"core.render_gpu.RenderIO 缺 {name}")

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
