"""core/export_ops.py 的契約測試：計畫計數、run 生命週期、失敗清單、GPU／CPU 分岔、limit。

不跑真的 ffmpeg／PIL：用 unittest.mock 換掉 `render_cpu.render_all_video_clips`、
`render_cpu.combine_full_video_direct`、`SafeRender.render_full_video_safe`、
`image_utils.render_all_images` 與 GPU 探測，只驗編排層對外承諾的東西。
"""
from __future__ import annotations

import ast
import contextlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import export_ops, save_state  # noqa: E402
from core.contracts import CoreError, NotReady  # noqa: E402

FORBIDDEN_IMPORTS = {"streamlit", "nicegui", "utils"}


# ---------------------------------------------------------------------------
# 測試夾具
# ---------------------------------------------------------------------------


def _video_config(main_ids=(101, 102)):
    """intro 2s + 每首 main N 秒 + ending 2s：總時長要能被斷言，內容不重要。"""
    return {
        "intro": [{"id": "intro_1", "duration": 2, "text": "",
                   "bg_page": False, "no_overlay": False, "no_sound": False}],
        "main": [
            {"id": song_id, "clip_id": f"Best_{index}", "song_name": f"Song{index}",
             "duration": 3 + index, "start": 0, "end": 3 + index, "text": "",
             "video": f"videos\\downloads\\{song_id}-MASTER.mp4",
             "main_image": f"images\\background\\{song_id}.png",
             "overlay_images": []}
            for index, song_id in enumerate(main_ids)
        ],
        "ending": [{"id": "ending_1", "duration": 2, "text": "",
                    "bg_page": False, "no_overlay": False, "no_sound": False}],
    }


def _fake_save(video_config=None):
    """造一份最小存檔目錄；回 (save_paths, video_config, cleanup_root)。"""
    root = tempfile.mkdtemp(prefix="export_ops_ut_")
    save_dir = os.path.join(root, "b30_datas", "tester", "20260101_000000")
    for sub in ("images", "videos"):
        os.makedirs(os.path.join(save_dir, sub), exist_ok=True)
    paths = {
        "raw_file": os.path.join(save_dir, "b30_raw.json"),
        "data_file": os.path.join(save_dir, "b30_config.json"),
        "meta_file": os.path.join(save_dir, "save_meta.json"),
        "config_yt": os.path.join(save_dir, "b30_config_youtube.json"),
        "config_bi": os.path.join(save_dir, "b30_config_bilibili.json"),
        "custom_style": os.path.join(save_dir, "customization.json"),
        "video_config": os.path.join(save_dir, "video_configs.json"),
        "old_video_config": os.path.join(save_dir, "old_video_configs.json"),
        "exported_b30_search_config": os.path.join(save_dir, "exported.json"),
        "image_dir": os.path.join(save_dir, "images"),
        "output_video_dir": os.path.join(save_dir, "videos"),
    }
    config = video_config if video_config is not None else _video_config()
    with open(paths["video_config"], "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False)
    with open(paths["custom_style"], "w", encoding="utf-8") as fh:
        json.dump({"themes": "LUMINOUS", "darkness": 0.0,
                   "position": {"video": {"overlay": [0.5, 0.9], "height": 0.3}}}, fh)
    with open(paths["meta_file"], "w", encoding="utf-8") as fh:
        json.dump({"schema": 1}, fh)
    return paths, config, root


def _clip_pairs(video_config):
    """與 export_ops／render_cpu 一致的「位置_id.mp4」命名順序。"""
    pairs = []
    for section in ("intro", "main", "ending"):
        for config in video_config.get(section) or []:
            pairs.append((f"{len(pairs)}_{config['id']}.mp4", config))
    return pairs


def _write_clip(clips_dir, name):
    with open(os.path.join(clips_dir, name), "wb") as fh:
        fh.write(b"fake-mp4")


def _fake_cpu_renderer(record=None, paths=None, fail_ids=()):
    """假的 render_all_video_clips：寫出非零位元組檔案、回失敗清單。"""

    def fake(resources, final_clips_dir, trans_param, encoder_param, style_config,
             force_render=False, bake_fades=True, progress=None):
        if record is not None:
            record.append({"force": force_render, "bake_fades": bake_fades,
                           "dir": final_clips_dir})
        if paths is not None:
            record.append({"running": save_state.is_running(paths)})
        pairs = []
        for section in ("intro", "main", "ending"):
            for config in resources.get(section) or []:
                pairs.append((f"{len(pairs)}_{config['id']}.mp4", config))
        failed = []
        for index, (name, config) in enumerate(pairs):
            if progress is not None:
                progress(index, len(pairs), name)
            if config.get("id") in fail_ids:
                failed.append(name[:-4])
                continue
            _write_clip(final_clips_dir, name)
        return failed

    return fake


def _fake_gpu_renderer(record=None, fail=False):
    """假的 render_full_video_safe：成功時自己把片段寫到 clips 目錄。"""

    def fake(video_configs, video_output_path, trans_param, encoder_param, style_config,
             username, force_render=False, clips_only=False, progress_callback=None,
             prefer="quadrants"):
        if record is not None:
            record.append({"clips_only": clips_only, "prefer": prefer,
                           "username": username, "force": force_render})
        if fail:
            return {"status": "error", "info": "GPU 探針失敗", "backend": "none"}
        for index, (name, _config) in enumerate(_clip_pairs(video_configs)):
            if progress_callback is not None:
                progress_callback(index, 4, 0, 0, name)
            _write_clip(video_output_path, name)
        return {"status": "success", "info": "ok", "backend": "quadrants"}

    return fake


def _fake_limit_renderer(record=None):
    """模擬 render_all_video_clips 的取消語義：迴圈頂檢查取消點，被取消就整場收尾。"""

    def fake(resources, final_clips_dir, trans_param, encoder_param, style_config,
             force_render=False, bake_fades=True, progress=None):
        from core.render_gpu.RenderIO import render_checkpoint

        if record is not None:
            record.append({"force": force_render, "bake_fades": bake_fades})
        pairs = []
        for section in ("intro", "main", "ending"):
            for config in resources.get(section) or []:
                pairs.append((f"{len(pairs)}_{config['id']}.mp4", config))
        for index, (name, _config) in enumerate(pairs):
            render_checkpoint()                      # 迴圈頂：整場取消檢查
            if progress is not None:
                progress(index, len(pairs), name)
            render_checkpoint()                      # 登記 ffmpeg 前：已取消 → 這一段不產出
            _write_clip(final_clips_dir, name)
        return []

    return fake


class _EnvMixin:
    """把 GPU 探測與編碼器探測釘死，測試結果不受本機硬體影響。"""

    def env(self, *, gpu=False, gpu_reason="測試環境無可用 GPU", gpu_initialized=None):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("core.render_gpu.SafeRender.gpu_preflight",
                                       return_value=(gpu, gpu_reason)))
        stack.enter_context(mock.patch(
            "core.render_gpu.QuadAccel.is_available",
            return_value=gpu if gpu_initialized is None else gpu_initialized))
        stack.enter_context(mock.patch("core.render_gpu.RenderIO.resolve_encoder",
                                       return_value="libx264"))
        return stack


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


class PlanTest(_EnvMixin, unittest.TestCase):
    def test_counts_theme_and_estimate(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        result = export_ops.plan(paths)
        self.assertEqual(result["clips_total"], 4)
        self.assertEqual(result["fresh"], 0)
        self.assertEqual(result["stale"], 0)
        self.assertEqual(result["missing"], 4)
        self.assertEqual(result["to_render"], 4)
        self.assertAlmostEqual(result["estimated_seconds"], 11.0, places=3)
        self.assertAlmostEqual(result["duration_total"], 11.0, places=3)
        self.assertEqual(result["theme"], "LUMINOUS")
        self.assertFalse(result["gpu_available"])
        self.assertEqual(result["mode"], "bake")
        self.assertIsInstance(result["stage"], str)
        self.assertEqual([item["status"] for item in result["items"]],
                         ["missing"] * 4)

    def test_fresh_counts_with_shared_freshness_judgement(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        # 直接用渲染器共用的判據決定「新鮮」，避免測試重算指紋（那是 render_cpu 的契約）。
        with mock.patch("core.render_cpu.clip_is_fresh",
                        side_effect=lambda *a, **kw: not kw.get("force_render")):
            fresh = export_ops.plan(paths)
            forced = export_ops.plan(paths, force=True)
        self.assertEqual(fresh["fresh"], 4)
        self.assertEqual(fresh["to_render"], 0)
        self.assertEqual(forced["fresh"], 0)
        self.assertEqual(forced["to_render"], 4)
        # 檔案不存在：強制重渲時全部算 missing（不是 stale）
        self.assertEqual(forced["missing"], 4)

    def test_missing_video_config_is_not_ready(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        os.remove(paths["video_config"])
        with self.assertRaises(NotReady):
            export_ops.plan(paths)

    def test_empty_main_is_not_ready(self):
        config = _video_config()
        config["main"] = []
        paths, _config, root = _fake_save(config)
        self.addCleanup(shutil.rmtree, root, True)
        with self.assertRaises(NotReady):
            export_ops.plan(paths)

    def test_missing_style_config_is_not_ready(self):
        """渲染器會直接下標 style_config 的鍵：空 dict 要在入口就擋，不要每段各炸一次。"""
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        os.remove(paths["custom_style"])
        with self.assertRaises(NotReady):
            export_ops.plan(paths)


# ---------------------------------------------------------------------------
# bake_backgrounds
# ---------------------------------------------------------------------------


class BakeTest(_EnvMixin, unittest.TestCase):
    def test_ok_counts_and_warnings(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)

        def fake_render(video_config_file, style_path, save_paths, force_regen=False,
                        on_warning=None):
            self.assertTrue(save_state.is_running(save_paths))
            on_warning("success", "本次生成 1 張文字圖 + 2 張完整背景圖")
            on_warning("warning", "背景圖不存在，跳過合併: X.png")
            return (["a.png"], ["b.png", "c.png"])

        with mock.patch("core.image_utils.render_all_images", fake_render):
            result = export_ops.bake_backgrounds(paths, force=True)
        self.assertEqual(result["ok"], 3)
        self.assertEqual(result["text"], 1)
        self.assertEqual(result["fullbg"], 2)
        self.assertEqual(result["failed"], [])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertFalse(save_state.is_running(paths))
        self.assertEqual(save_state.load_manifest(paths)["last_run"]["step"], "bake")

    def test_error_messages_become_failed_list(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)

        def fake_render(video_config_file, style_path, save_paths, force_regen=False,
                        on_warning=None):
            on_warning("error", "生成失败：配置文件加载失败")
            return ([], [])

        with mock.patch("core.image_utils.render_all_images", fake_render):
            result = export_ops.bake_backgrounds(paths)
        self.assertEqual(result["ok"], 0)
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("配置文件加载失败", result["failed"][0])
        self.assertFalse(save_state.is_running(paths))

    def test_exception_is_wrapped_and_run_closed(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)

        def boom(*a, **kw):
            raise RuntimeError("PIL 爆炸")

        with mock.patch("core.image_utils.render_all_images", boom):
            with self.assertRaises(CoreError):
                export_ops.bake_backgrounds(paths)
        self.assertFalse(save_state.is_running(paths))
        self.assertIn("error", json.dumps(save_state.load_manifest(paths)["last_run"],
                                          ensure_ascii=False))


# ---------------------------------------------------------------------------
# render_clips
# ---------------------------------------------------------------------------


class RenderClipsTest(_EnvMixin, unittest.TestCase):
    def test_run_lifecycle_counts_and_failed_items(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        record = []
        fake = _fake_cpu_renderer(record=record, paths=paths, fail_ids={101})
        with mock.patch("core.render_cpu.render_all_video_clips", fake):
            result = export_ops.render_clips(paths, force=True)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["ok"], 3)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["backend"], "cpu")
        self.assertIn("101", result["failed_items"][0])
        # 渲染期間 manifest 的 run 必須是「跑著」的（進度唯一來源是這個檔案）
        self.assertTrue(any(item.get("running") for item in record))
        self.assertFalse(save_state.is_running(paths))
        last_run = save_state.load_manifest(paths)["last_run"]
        self.assertEqual(last_run["kind"], "export")
        self.assertEqual(last_run["step"], "render")
        self.assertEqual(last_run["total"], 4)
        self.assertEqual(last_run["ok"], 3)
        # CPU 經典路要烘淡變（拼接靠 concat，不是 xfade）
        self.assertTrue(any(item.get("bake_fades") for item in record if "bake_fades" in item))

    def test_progress_callback_per_segment(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        seen = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_cpu_renderer()):
            export_ops.render_clips(
                paths, on_progress=lambda step, done, total, msg: seen.append((step, done, total, msg)))
        self.assertTrue(seen)
        self.assertEqual(seen[0][0], "render")
        self.assertEqual(seen[-1][1], 4)   # 收尾時 done == total

    def test_force_flag_is_passed_to_renderer(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_cpu_renderer(record=record)):
            export_ops.render_clips(paths, force=True)
        self.assertTrue(all(item["force"] for item in record if "force" in item))

    def test_limit_renders_only_first_pending_segments(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        clips_dir = paths["output_video_dir"]
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_limit_renderer(record=record)):
            result = export_ops.render_clips(paths, limit=1)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["mode"], "bake")
        self.assertTrue(record[0]["bake_fades"])   # CPU 經典路：淡變烘在片段內
        self.assertTrue(os.path.isfile(os.path.join(clips_dir, "0_intro_1.mp4")))
        self.assertFalse(os.path.isfile(os.path.join(clips_dir, "1_101.mp4")))
        self.assertFalse(save_state.is_running(paths))

    def test_limit_forces_cpu_even_when_gpu_available(self):
        """--limit 是試渲：GPU 路沒有中途停止機制，所以一律走 CPU 且在片段內烘淡變。"""
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=True)
        record = []
        with mock.patch("core.render_gpu.SafeRender.render_full_video_safe",
                        side_effect=AssertionError("--limit 時不該嘗試 GPU 路")), \
                mock.patch("core.render_cpu.render_all_video_clips",
                           _fake_limit_renderer(record=record)):
            result = export_ops.render_clips(paths, limit=1)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(result["mode"], "bake")
        self.assertEqual(result["backend"], "cpu")
        self.assertTrue(record[0]["bake_fades"])

    def test_limit_larger_than_pending_renders_everything(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        with mock.patch("core.render_cpu.render_all_video_clips", _fake_limit_renderer()):
            result = export_ops.render_clips(paths, limit=9)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["ok"], 4)

    def test_invalid_limit_is_core_error(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        with self.assertRaises(CoreError):
            export_ops.render_clips(paths, limit=0)
        with self.assertRaises(CoreError):
            export_ops.render_clips(paths, limit="x")

    def test_nothing_to_render_returns_empty_result(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        with mock.patch("core.render_cpu.clip_is_fresh", return_value=True):
            result = export_ops.render_clips(paths)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["backend"], "none")
        self.assertFalse(save_state.is_running(paths))

    def test_gpu_available_takes_gpu_path(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=True)
        record = []
        with mock.patch("core.render_gpu.SafeRender.render_full_video_safe",
                        _fake_gpu_renderer(record=record)), \
                mock.patch("core.render_cpu.render_all_video_clips",
                           side_effect=AssertionError("GPU 可用時不該走 CPU 路")):
            result = export_ops.render_clips(paths)
        self.assertEqual(result["backend"], "quadrants")
        self.assertEqual(result["ok"], 4)
        self.assertEqual(result["mode"], "xfade")
        self.assertTrue(record)
        self.assertTrue(record[0]["clips_only"])       # 只渲片段，拼接交給 combine()
        self.assertEqual(record[0]["prefer"], "quadrants")

    def test_gpu_unavailable_falls_back_to_cpu(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False, gpu_reason="沒有可用 GPU 後端")
        with mock.patch("core.render_gpu.SafeRender.render_full_video_safe",
                        side_effect=AssertionError("GPU 不可用時不該呼叫")), \
                mock.patch("core.render_cpu.render_all_video_clips",
                           _fake_cpu_renderer()):
            result = export_ops.render_clips(paths)
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["ok"], 4)

    def test_gpu_failure_falls_back_to_cpu(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=True)
        with mock.patch("core.render_gpu.SafeRender.render_full_video_safe",
                        _fake_gpu_renderer(fail=True)), \
                mock.patch("core.render_cpu.render_all_video_clips",
                           _fake_cpu_renderer()):
            result = export_ops.render_clips(paths)
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["ok"], 4)


# ---------------------------------------------------------------------------
# combine
# ---------------------------------------------------------------------------


class CombineTest(_EnvMixin, unittest.TestCase):
    def test_output_duration_and_segments(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        clips_dir = paths["output_video_dir"]
        output = os.path.join(clips_dir, "tester_Best50.mp4")

        def fake_combine(final_clips_dir, username):
            _write_clip(final_clips_dir, f"{username}_Best50.mp4")
            return output

        with mock.patch("core.render_cpu.combine_full_video_direct", fake_combine), \
                mock.patch("core.render_cpu._probe_duration", return_value=12.5), \
                mock.patch("core.render_cpu.concat_clip_list",
                           return_value=["0_intro_1.mp4", "1_101.mp4"]):
            result = export_ops.combine(paths)
        self.assertEqual(result["output"], output)
        self.assertEqual(result["duration"], 12.5)
        self.assertEqual(result["segments"], 2)
        self.assertFalse(save_state.is_running(paths))
        self.assertEqual(save_state.load_manifest(paths)["last_run"]["step"], "combine")

    def test_failure_becomes_core_error_and_run_closed(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        with mock.patch("core.render_cpu.combine_full_video_direct",
                        side_effect=ValueError("Error: 沒有有效的視頻片段文件！")):
            with self.assertRaises(CoreError):
                export_ops.combine(paths)
        self.assertFalse(save_state.is_running(paths))
        self.assertIn("error", json.dumps(save_state.load_manifest(paths)["last_run"],
                                          ensure_ascii=False))

    def test_missing_clips_dir_is_not_ready(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        shutil.rmtree(paths["output_video_dir"])
        with self.assertRaises(NotReady):
            export_ops.combine(paths)

    def test_xfade_convention_is_reported_as_warning(self):
        """GPU／SafeRender 回退路徑渲的片段（不烘淡變）用 CPU concat 拼會沒有轉場，必須講出來。"""
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        clips_dir = paths["output_video_dir"]
        output = os.path.join(clips_dir, "tester_Best50.mp4")

        def fake_combine(final_clips_dir, username):
            _write_clip(final_clips_dir, f"{username}_Best50.mp4")
            return output

        with mock.patch("core.render_cpu.read_render_manifest",
                        return_value={"global": "sig-xfade", "clips": {}}), \
                mock.patch("core.render_cpu.global_render_signature",
                           side_effect=["sig-bake", "sig-xfade"]), \
                mock.patch("core.render_cpu.combine_full_video_direct", fake_combine), \
                mock.patch("core.render_cpu._probe_duration", return_value=1.0), \
                mock.patch("core.render_cpu.concat_clip_list", return_value=["0_a.mp4"]):
            result = export_ops.combine(paths)
        self.assertEqual(result["convention"], "xfade")
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("轉場", result["warnings"][0])


# ---------------------------------------------------------------------------
# export_all
# ---------------------------------------------------------------------------


class ExportAllTest(_EnvMixin, unittest.TestCase):
    def _patch_pipeline(self, record=None, fail_ids=(), gpu_render=None):
        clips_dir_holder = {}

        def fake_combine(final_clips_dir, username):
            clips_dir_holder["dir"] = final_clips_dir
            output = os.path.join(final_clips_dir, f"{username}_Best50.mp4")
            _write_clip(final_clips_dir, f"{username}_Best50.mp4")
            return output

        def fake_bake(video_config_file, style_path, save_paths, force_regen=False,
                      on_warning=None):
            on_warning("success", "本次生成 0 張文字圖 + 0 張完整背景圖")
            return ([], [])

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("core.image_utils.render_all_images", fake_bake))
        stack.enter_context(mock.patch("core.render_cpu.render_all_video_clips",
                                       _fake_cpu_renderer(record=record, fail_ids=fail_ids)))
        stack.enter_context(mock.patch("core.render_cpu.combine_full_video_direct",
                                       fake_combine))
        stack.enter_context(mock.patch("core.render_cpu._probe_duration",
                                       return_value=11.0))
        stack.enter_context(mock.patch("core.render_cpu.concat_clip_list",
                                       return_value=[name for name, _ in
                                                     _clip_pairs(_video_config())]))
        return clips_dir_holder

    def test_steps_structure_on_success(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        self._patch_pipeline()
        result = export_ops.export_all(paths, force=True)
        self.assertTrue(result["ok"])
        self.assertEqual([step["step"] for step in result["steps"]],
                         ["bake", "render", "combine"])
        self.assertTrue(all(step["ok"] for step in result["steps"]))
        self.assertTrue(result["output"].endswith("tester_Best50.mp4"))
        self.assertEqual(result["duration"], 11.0)
        self.assertEqual(result["segments"], 4)
        self.assertFalse(save_state.is_running(paths))
        last_run = save_state.load_manifest(paths)["last_run"]
        self.assertEqual(last_run["step"], "all")
        self.assertTrue(last_run["ok"])

    def test_render_failure_is_reported_and_combine_skipped(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        self._patch_pipeline(fail_ids={101})
        combine_calls = []

        def boom(final_clips_dir, username):
            combine_calls.append(1)
            raise AssertionError("渲染有失敗時不該拼接")

        with mock.patch("core.render_cpu.combine_full_video_direct", boom):
            result = export_ops.export_all(paths, force=True)
        self.assertFalse(result["ok"])
        steps = {step["step"]: step for step in result["steps"]}
        self.assertFalse(steps["render"]["ok"])
        self.assertIn("沒有產出檔案", steps["render"]["error"])
        self.assertTrue(steps["combine"]["skipped"])
        self.assertEqual(combine_calls, [])
        self.assertIsNone(result["output"])

    def test_bake_failure_is_recorded_but_pipeline_continues(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env(gpu=False)
        self._patch_pipeline()

        def failing_bake(video_config_file, style_path, save_paths, force_regen=False,
                         on_warning=None):
            on_warning("error", "生成失败：磁碟滿了")
            return ([], [])

        with mock.patch("core.image_utils.render_all_images", failing_bake):
            result = export_ops.export_all(paths, force=True)
        steps = {step["step"]: step for step in result["steps"]}
        self.assertFalse(steps["bake"]["ok"])
        self.assertIn("磁碟滿了", steps["bake"]["error"])
        # 既有圖還可能能用：渲染與拼接照跑，但整體結論是未完成（不裝成功）
        self.assertTrue(steps["render"]["ok"])
        self.assertTrue(steps["combine"]["ok"])
        self.assertFalse(result["ok"])


# ---------------------------------------------------------------------------
# 邊界守門：AST 掃 import
# ---------------------------------------------------------------------------


class BoundaryTest(unittest.TestCase):
    def test_export_ops_has_no_ui_or_legacy_imports(self):
        path = os.path.join(APP_ROOT, "core", "export_ops.py")
        with open(path, "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        offenders = []
        for node in ast.walk(tree):
            roots = []
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                roots = [(node.module or "").split(".")[0]]
            for root in roots:
                if root in FORBIDDEN_IMPORTS:
                    offenders.append(f"{node.lineno}: {root}")
        self.assertEqual(offenders, [], "core/export_ops.py 不准 import UI 框架或舊 utils")


if __name__ == "__main__":
    unittest.main()
