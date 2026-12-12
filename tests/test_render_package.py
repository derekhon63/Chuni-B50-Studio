"""渲染套件收口守門：`core/render_cpu.py` 與 `core/ffmpeg.py` 必須可 import 且不碰 UI／舊模組。

背景（2026-12-09）：`core/render_gpu/`（QuadRenderer／SafeRender／QuadAccel…共 4,346 行）已
整包刪除，渲染只剩 CPU 的 FFmpeg 管線；原本 RenderIO 裡被 render_cpu 實際引用到的符號收進
`core/ffmpeg.py`。這個測試釘住三件事：

1. 兩個模組都能在乾淨子進程 import（不靠本測試進程的載入順序）。
2. `core.render_cpu` 依賴的 `core.ffmpeg` 符號都在（缺了會在渲染中途才炸）。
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

# render_cpu 依賴 core.ffmpeg 的符號（頂部 import 與函式內延遲 import 都有）：
# 缺了要到渲染時才炸。
FFMPEG_SYMBOLS = (
    "get_ffmpeg_binary", "get_ffprobe_binary", "resolve_encoder", "encoder_tuning",
    "run_owned_complete", "render_checkpoint", "measure_audio_loudnorm",
    "build_loudnorm_filter", "DEFAULT_LOUDNORM_I", "DEFAULT_LOUDNORM_TP",
    "DEFAULT_LOUDNORM_LRA",
)
RENDER_CPU_SYMBOLS = (
    "gen_black_video", "render_all_video_clips", "concat_clip_list",
    "combine_full_video_direct", "board_has_transparency", "clip_is_fresh",
)


def _workspace_tmp(prefix: str) -> str:
    """在 workspace 的 `_tmp/` 下開唯一目錄（沙箱下 tempfile 的 0o700 DACL 會被拒寫）。"""
    base = os.path.join(APP_ROOT, "_tmp")
    os.makedirs(base, exist_ok=True)
    for _ in range(100):
        path = os.path.join(base, f"{prefix}{os.urandom(4).hex()}")
        try:
            os.makedirs(path)
            return path
        except FileExistsError:
            continue
    raise RuntimeError("無法建立測試暫存目錄")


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

    def test_legacy_rms_measure_is_gone(self):
        """旧 RMS 口径必须整组下架：留着它就会有人再拿平均值当响度用。"""
        ffmpeg = importlib.import_module("core.ffmpeg")
        render_cpu = importlib.import_module("core.render_cpu")
        for name in ("_measure_audio_rms", "_audio_rms_cache"):
            self.assertFalse(hasattr(ffmpeg, name), f"core.ffmpeg 不該再有 {name}")
        for name in ("measure_audio_gain_db", "DEFAULT_AUDIO_TARGET_DBFS",
                     "GAIN_CLIP_MIN", "GAIN_CLIP_MAX"):
            self.assertFalse(hasattr(render_cpu, name), f"core.render_cpu 不該再有 {name}")

    def test_render_gpu_package_is_gone(self):
        """整包刪掉的東西不許以任何形式回來（含殘留的 __pycache__／空目錄）。"""
        self.assertIsNone(importlib.util.find_spec("core.render_gpu"))
        self.assertFalse(os.path.exists(os.path.join(APP_ROOT, "core", "render_gpu")))

    def test_moviepy_and_cv2_are_gone(self):
        """moviepy／opencv 已整套移除：底板走 lavfi、量時長走 ffprobe，兩者都不該再裝得上。"""
        for module in ("moviepy", "cv2"):
            with self.subTest(module=module):
                self.assertIsNone(
                    importlib.util.find_spec(module),
                    f"{module} 不該還在環境裡（渲染與量時長已改走 ffmpeg/ffprobe）",
                )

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


class BlackBackgroundTest(unittest.TestCase):
    """底板生成與時長探測的實跑契約：lavfi 純色源 + ffprobe，全程不經 moviepy。"""

    def _require_ffmpeg(self):
        try:
            importlib.import_module("core.ffmpeg").get_ffmpeg_binary()
        except Exception:  # noqa: BLE001 - 沒裝 ffmpeg 就跳過，不把環境缺失算成回歸
            self.skipTest("本機找不到 ffmpeg，跳過底板整合測試")

    def test_generates_black_video_and_reads_duration(self):
        import shutil
        from unittest import mock

        self._require_ffmpeg()
        render_cpu = importlib.import_module("core.render_cpu")
        paths = importlib.import_module("core.paths")
        tmp = _workspace_tmp("black_bg_ut_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        with mock.patch("core.variables.bgclips_path", tmp):
            out = render_cpu.gen_black_video(1.0, (160, 90))

        self.assertTrue(os.path.isfile(out), f"底板沒生成：{out}")
        self.assertGreater(os.path.getsize(out), 0)
        # 產物要能被 ffprobe 讀出時長（同一條探測路徑也服務 timeline／data_utils）
        duration = paths.get_video_duration(out)
        self.assertIsNotNone(duration, "ffprobe 讀不到底板時長")
        self.assertAlmostEqual(duration, 1.0, places=1)

    def test_missing_file_duration_is_none(self):
        """探不到就回 None，不能當 0 用（呼叫方都靠 is None 判斷）。"""
        import shutil

        paths = importlib.import_module("core.paths")
        tmp = _workspace_tmp("paths_ut_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        missing = os.path.join(tmp, "no_such.mp4")
        self.assertIsNone(paths.get_video_duration(missing))


class ClipPathDataRootResolutionTest(unittest.TestCase):
    """Web UI 的 cwd 在 APP_ROOT 而存檔路徑錨在 DATA_ROOT：相對路徑必須能解到 DATA_ROOT。"""

    def test_relative_paths_resolve_against_data_root(self):
        import shutil
        from unittest import mock

        render_cpu = importlib.import_module("core.render_cpu")
        tmp_data = _workspace_tmp("data_root_ut_")
        self.addCleanup(shutil.rmtree, tmp_data, ignore_errors=True)

        vid_rel = os.path.join("videos", "downloads", "2514-MASTER.mp4")
        img_rel = os.path.join("b30_datas", "player", "t1", "images", "background", "New_19.png")
        seg_rel = os.path.join("b30_datas", "player", "t1", "images", "fullbg", "New_19_s1.png")
        for rel in (vid_rel, img_rel, seg_rel):
            full = os.path.join(tmp_data, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(b"fake-bytes")

        clip = {
            "id": "2514",
            "duration": 10.0,
            "video": vid_rel,
            "main_image": img_rel,
            "full_image": "",
            "text_segments": [
                {"start": 0.0, "end": 5.0, "text": "a", "full_image": seg_rel},
                {"start": 5.0, "end": 10.0, "text": "b", "full_image": ""},
            ],
        }

        with mock.patch.object(
            render_cpu,
            "resolve_data_path",
            side_effect=lambda p: p if os.path.isabs(p) else os.path.normpath(os.path.join(tmp_data, p)),
        ):
            v = render_cpu.resolve_clip_video_path(clip)
            img = render_cpu.resolve_clip_board_image(clip)
            tl = render_cpu.resolve_clip_overlay_timeline(clip, img, 10.0)
            fp1 = render_cpu.clip_render_signature(clip)
            # 改動檔案內容後，指紋必須跟著變（驗證 _file_stamp 也走了 DATA_ROOT 解析）
            with open(os.path.join(tmp_data, img_rel), "wb") as f:
                f.write(b"fake-bytes-modified-longer")
            fp2 = render_cpu.clip_render_signature(clip)

        self.assertEqual(v, os.path.abspath(os.path.join(tmp_data, vid_rel)).replace("\\", "/"))
        self.assertEqual(img, os.path.abspath(os.path.join(tmp_data, img_rel)).replace("\\", "/"))
        self.assertEqual(tl[0][2], os.path.abspath(os.path.join(tmp_data, seg_rel)).replace("\\", "/"))
        self.assertNotEqual(fp1, fp2)


if __name__ == "__main__":
    unittest.main()
