"""core/export_ops.py 的契約測試：計畫計數、run 生命週期、失敗清單、limit、拼接。

不跑真的 ffmpeg／PIL：用 unittest.mock 換掉 `render_cpu.render_all_video_clips`、
`render_cpu.combine_full_video_direct`、`image_utils.render_all_images` 與編碼器探測，
只驗編排層對外承諾的東西。GPU 路徑已於 2026-12-09 隨 `core/render_gpu/` 刪除，
原本那幾條「GPU 可用／失敗回退」的測試也一併下架。
"""
from __future__ import annotations

import ast
import contextlib
import json
import os
import shutil
import sys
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
    root = _workspace_tmp("export_ops_ut_")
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


def _fake_limit_renderer(record=None):
    """模擬 render_all_video_clips 的取消語義：迴圈頂檢查取消點，被取消就整場收尾。"""

    def fake(resources, final_clips_dir, trans_param, encoder_param, style_config,
             force_render=False, bake_fades=True, progress=None):
        from core.ffmpeg import render_checkpoint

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
    """把編碼器探測釘死，測試結果不受本機硬體影響。

    `plan()`／`render_clips()` 會走 `core.ffmpeg.resolve_encoder` 實探（沒有顯示卡也能跑，
    但會真的 spawn ffmpeg）。釘成 libx264 讓指紋穩定、也不拖慢測試。
    """

    def env(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("core.ffmpeg.resolve_encoder",
                                       return_value="libx264"))
        return stack


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


class PlanTest(_EnvMixin, unittest.TestCase):
    def test_counts_theme_and_estimate(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        result = export_ops.plan(paths)
        self.assertEqual(result["clips_total"], 4)
        self.assertEqual(result["fresh"], 0)
        self.assertEqual(result["stale"], 0)
        self.assertEqual(result["missing"], 4)
        self.assertEqual(result["to_render"], 4)
        self.assertAlmostEqual(result["estimated_seconds"], 11.0, places=3)
        self.assertAlmostEqual(result["duration_total"], 11.0, places=3)
        self.assertEqual(result["theme"], "LUMINOUS")
        # GPU 欄位已隨 render_gpu 一起移除，plan() 不該再留恆為 False 的佔位鍵
        self.assertNotIn("gpu_available", result)
        self.assertEqual(result["mode"], "bake")
        self.assertIsInstance(result["stage"], str)
        self.assertEqual([item["status"] for item in result["items"]],
                         ["missing"] * 4)

    def test_fresh_counts_with_shared_freshness_judgement(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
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
        self.env()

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
        self.env()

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
        self.env()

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
        self.env()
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
        self.env()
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
        self.env()
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_cpu_renderer(record=record)):
            export_ops.render_clips(paths, force=True)
        self.assertTrue(all(item["force"] for item in record if "force" in item))

    def test_limit_renders_only_first_pending_segments(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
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

    def test_limit_larger_than_pending_renders_everything(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        with mock.patch("core.render_cpu.render_all_video_clips", _fake_limit_renderer()):
            result = export_ops.render_clips(paths, limit=9)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["ok"], 4)

    def test_invalid_limit_is_core_error(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        with self.assertRaises(CoreError):
            export_ops.render_clips(paths, limit=0)
        with self.assertRaises(CoreError):
            export_ops.render_clips(paths, limit="x")

    def test_nothing_to_render_returns_empty_result(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        with mock.patch("core.render_cpu.clip_is_fresh", return_value=True):
            result = export_ops.render_clips(paths)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["backend"], "none")
        self.assertFalse(save_state.is_running(paths))


# ---------------------------------------------------------------------------
# combine
# ---------------------------------------------------------------------------


class CombineTest(_EnvMixin, unittest.TestCase):
    def test_output_duration_and_segments(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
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
        self.env()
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
        self.env()
        shutil.rmtree(paths["output_video_dir"])
        with self.assertRaises(NotReady):
            export_ops.combine(paths)

    def test_xfade_convention_is_reported_as_warning(self):
        """GPU／SafeRender 回退路徑渲的片段（不烘淡變）用 CPU concat 拼會沒有轉場，必須講出來。"""
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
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
        self.env()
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
        self.env()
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
        self.env()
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
# render_clips(keys=...)：只渲染選中片段
# ---------------------------------------------------------------------------


def _fake_keyed_renderer(record=None, fail_ids=()):
    """假的 render_all_video_clips：接受 only_names，只寫出被選中的段。

    與真渲染器的契約一致：`resources` 永遠是完整的，被過濾掉的只是「這次不寫檔」。
    """

    def fake(resources, final_clips_dir, trans_param, encoder_param, style_config,
             force_render=False, bake_fades=True, progress=None, only_names=None):
        pairs = _clip_pairs(resources)
        if record is not None:
            record.append({"only_names": None if only_names is None else set(only_names),
                           "force": force_render,
                           "clips": [name for name, _ in pairs]})
        wanted = None if only_names is None else {str(name) for name in only_names}
        failed = []
        for index, (name, config) in enumerate(pairs):
            if wanted is not None and name not in wanted:
                continue
            if progress is not None:
                progress(index, len(pairs), name)
            if config.get("id") in fail_ids:
                failed.append(name[:-4])
                continue
            _write_clip(final_clips_dir, name)
        return failed

    return fake


class RenderClipsKeysTest(_EnvMixin, unittest.TestCase):
    def test_keys_none_keeps_old_behaviour(self):
        paths, config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_keyed_renderer(record=record)):
            result = export_ops.render_clips(paths)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["ok"], 4)
        self.assertIsNone(record[0]["only_names"])   # 沒帶 keys 就不該帶這個參數
        self.assertEqual(result["requested"], 0)
        self.assertEqual(result["unmatched"], [])

    def test_keys_by_filename_renders_only_that_segment(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_keyed_renderer(record=record)):
            result = export_ops.render_clips(paths, keys=["1_101.mp4"])
        self.assertEqual(record[0]["only_names"], {"1_101.mp4"})
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(result["requested"], 1)
        self.assertEqual(result["unmatched"], [])
        clips_dir = paths["output_video_dir"]
        self.assertTrue(os.path.isfile(os.path.join(clips_dir, "1_101.mp4")))
        for other in ("0_intro_1.mp4", "2_102.mp4", "3_ending_1.mp4"):
            self.assertFalse(os.path.isfile(os.path.join(clips_dir, other)))

    def test_keys_accept_clip_id_stem_and_section_id(self):
        """UI 給 name、cli 可能給 clip_id／去附檔名的 name，三者都必須命中同一段。"""
        # _video_config 的 main 段：id=101→clip_id Best_0、id=102→clip_id Best_1
        for key, expected in (("Best_1", "2_102.mp4"),        # clip_id
                              ("2_102", "2_102.mp4"),         # 去附檔名
                              ("102", "2_102.mp4"),           # 段 id
                              ("intro_1", "0_intro_1.mp4"),   # 片頭 id
                              ("ending_1", "3_ending_1.mp4")):  # 片尾 id
            with self.subTest(key=key):
                paths, _config, root = _fake_save()
                self.addCleanup(shutil.rmtree, root, True)
                self.env()
                record = []
                with mock.patch("core.render_cpu.render_all_video_clips",
                                _fake_keyed_renderer(record=record)):
                    result = export_ops.render_clips(paths, keys=[key])
                self.assertEqual(record[0]["only_names"], {expected})
                self.assertEqual(result["total"], 1)

    def test_empty_keys_is_core_error(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        with self.assertRaises(CoreError) as ctx:
            export_ops.render_clips(paths, keys=[])
        self.assertEqual(ctx.exception.code, "export_keys_not_found")

    def test_unknown_keys_is_core_error_and_renders_nothing(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_keyed_renderer(record=record)):
            with self.assertRaises(CoreError) as ctx:
                export_ops.render_clips(paths, keys=["9_999.mp4", "Nope"])
        self.assertEqual(ctx.exception.code, "export_keys_not_found")
        self.assertIn("9_999.mp4", ctx.exception.message)
        self.assertEqual(record, [])

    def test_partially_unknown_keys_render_the_hits_and_report_rest(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_keyed_renderer()):
            result = export_ops.render_clips(paths, keys=["1_101.mp4", "Nope"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(result["unmatched"], ["Nope"])

    def test_keys_with_force_passes_force_through(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        record = []
        with mock.patch("core.render_cpu.render_all_video_clips",
                        _fake_keyed_renderer(record=record)):
            result = export_ops.render_clips(paths, keys=["1_101.mp4"], force=True)
        self.assertTrue(record[0]["force"])
        self.assertEqual(result["total"], 1)

    def test_keys_that_are_all_fresh_do_not_expand_to_full_render(self):
        paths, _config, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.env()
        record = []
        with mock.patch("core.render_cpu.clip_is_fresh", return_value=True), \
                mock.patch("core.render_cpu.render_all_video_clips",
                           _fake_keyed_renderer(record=record)):
            result = export_ops.render_clips(paths, keys=["1_101.mp4"])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["backend"], "none")
        self.assertEqual(result["skipped_fresh"], 1)
        self.assertEqual(record, [])      # 沒有偷偷退回全量渲染


# ---------------------------------------------------------------------------
# render_all_video_clips(only_names=...)：暗雷三的回歸測試（真的渲染器）
# ---------------------------------------------------------------------------

_AUDIO = ("audio.mp4", 0.0)


class _RecordingGenerator:
    """假的片段生成器：只記錄「這一段用什麼檔名、背景從第幾秒起播」，寫一個非零檔案。"""

    records: list = []
    last_error = ""

    def __init__(self, encoder_param, style_config, timestamp):
        self.last_error = ""

    def get_audio_source(self, config):
        return _AUDIO

    def generate(self, config, out_path, fade_duration, loudnorm_filter):
        _RecordingGenerator.records.append({
            "name": os.path.basename(out_path),
            "bg_offset": config.get("bg_offset"),
            "id": config.get("id"),
        })
        with open(out_path, "wb") as fh:
            fh.write(b"fake-clip")
        return True


class OnlyNamesRenderTest(unittest.TestCase):
    """字幕編號與背景起點都依賴完整 ordered 的累計位置：只渲子集時不許偏移。

    這裡刻意**不**替換 `render_all_video_clips`（那正是被測對象），只換掉真正會叫
    ffmpeg 的生成器與音訊測量，讓片段檔案由記錄型替身寫出。
    """

    def setUp(self):
        from core import render_cpu

        self.render_cpu = render_cpu
        self.root = _workspace_tmp("only_names_ut_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clips_dir = os.path.join(self.root, "videos")
        os.makedirs(self.clips_dir, exist_ok=True)
        self.black_bg = os.path.join(self.root, "black_bg.mp4")
        with open(self.black_bg, "wb") as fh:
            fh.write(b"bg")
        self.config = _video_config()      # intro 2s + main 3s + main 4s + ending 2s
        self.style = {"themes": "LUMINOUS", "darkness": 0.0,
                      "position": {"video": {"overlay": [0.5, 0.9], "height": 0.3}}}
        self.encoder = {"hwaccel": False, "brand": None, "bitrate": 5000,
                        "resolution": (1920, 1080)}
        self.trans = {"enabled": False, "duration": 0}
        _RecordingGenerator.records = []

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("core.ffmpeg.resolve_encoder",
                                       return_value="libx264"))
        stack.enter_context(mock.patch("core.render_cpu.resolve_app_path",
                                       side_effect=lambda path: self.black_bg))
        stack.enter_context(mock.patch("core.render_cpu.gen_black_video",
                                       side_effect=AssertionError("不該真的造底板")))
        stack.enter_context(mock.patch("core.render_cpu.measure_audio_loudnorm",
                                       return_value=None))
        stack.enter_context(mock.patch("core.render_cpu.VideoSegmentGenerator",
                                       _RecordingGenerator))
        stack.enter_context(mock.patch("core.render_cpu.InfoSegmentGenerator",
                                       _RecordingGenerator))

    def _render(self, only_names):
        return self.render_cpu.render_all_video_clips(
            self.config, self.clips_dir, self.trans, self.encoder, self.style,
            force_render=False, bake_fades=True, only_names=only_names)

    def test_full_render_numbering_and_bg_offsets(self):
        self.assertEqual(self._render(None), [])
        self.assertEqual(_RecordingGenerator.records, [
            {"name": "0_intro_1.mp4", "bg_offset": 0.0, "id": "intro_1"},
            {"name": "1_101.mp4", "bg_offset": 2.0, "id": 101},
            {"name": "2_102.mp4", "bg_offset": 5.0, "id": 102},
            {"name": "3_ending_1.mp4", "bg_offset": 9.0, "id": "ending_1"},
        ])

    def test_subset_keeps_numbering_and_bg_offset(self):
        """只渲中間那段：檔名仍是 2_102.mp4（不是 0_102.mp4），背景仍從第 5 秒起播。"""
        self.assertEqual(self._render({"2_102.mp4"}), [])
        self.assertEqual(_RecordingGenerator.records,
                         [{"name": "2_102.mp4", "bg_offset": 5.0, "id": 102}])
        for other in ("0_intro_1.mp4", "1_101.mp4", "3_ending_1.mp4"):
            self.assertFalse(os.path.isfile(os.path.join(self.clips_dir, other)))

    def test_subset_of_ending_keeps_accumulated_offset(self):
        self.assertEqual(self._render({"3_ending_1.mp4"}), [])
        self.assertEqual(_RecordingGenerator.records,
                         [{"name": "3_ending_1.mp4", "bg_offset": 9.0, "id": "ending_1"}])

    def test_subset_with_force_still_only_renders_selected(self):
        self.render_cpu.render_all_video_clips(
            self.config, self.clips_dir, self.trans, self.encoder, self.style,
            force_render=True, bake_fades=True, only_names={"1_101.mp4"})
        self.assertEqual(_RecordingGenerator.records,
                         [{"name": "1_101.mp4", "bg_offset": 2.0, "id": 101}])

    def test_unrendered_segments_keep_their_manifest_signatures(self):
        """未渲染段的既有指紋記錄不許被清掉或改記成別人的。"""
        for name in ("0_intro_1.mp4", "1_101.mp4", "3_ending_1.mp4"):
            _write_clip(self.clips_dir, name)
        global_sig = self.render_cpu.global_render_signature(
            self.encoder, self.style, self.trans, bake_fades=True)
        before = {"0_intro_1.mp4": "sig-intro", "1_101.mp4": "sig-101",
                  "3_ending_1.mp4": "sig-ending"}
        self.render_cpu.write_render_manifest(self.clips_dir, global_sig, dict(before))

        self.assertEqual(self._render({"2_102.mp4"}), [])

        manifest = self.render_cpu.read_render_manifest(self.clips_dir)
        self.assertIsNotNone(manifest)
        clips = manifest["clips"]
        for name, sig in before.items():
            self.assertEqual(clips.get(name), sig)
        # 真渲的那段記的是本次算出來的指紋，不是 legacy
        self.assertIn("2_102.mp4", clips)
        self.assertNotEqual(clips["2_102.mp4"], self.render_cpu.LEGACY_SIGNATURE)


# ---------------------------------------------------------------------------
# render_all_video_clips(loudnorm=...)：開關與目標值透傳（真的渲染器）
# ---------------------------------------------------------------------------


class _LoudnormRecordingGenerator:
    """記錄每段拿到的 loudnorm 濾鏡；寫一個非零檔案讓渲染流程當成成功。"""

    records: list = []

    def __init__(self, encoder_param, style_config, timestamp):
        self.last_error = ""

    def get_audio_source(self, config):
        return ("audio.mp4", 0.0)

    def generate(self, config, out_path, fade_duration, loudnorm_filter):
        _LoudnormRecordingGenerator.records.append(
            {"id": config.get("id"), "filter": loudnorm_filter})
        with open(out_path, "wb") as fh:
            fh.write(b"fake-clip")
        return True


class LoudnormRenderTest(unittest.TestCase):
    """`enabled=False` 不量測；自訂三值要原樣傳給 Pass 1 與 Pass 2。"""

    def setUp(self):
        from core import render_cpu

        self.render_cpu = render_cpu
        self.root = _workspace_tmp("loudnorm_render_ut_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clips_dir = os.path.join(self.root, "videos")
        os.makedirs(self.clips_dir, exist_ok=True)
        self.black_bg = os.path.join(self.root, "black_bg.mp4")
        with open(self.black_bg, "wb") as fh:
            fh.write(b"bg")
        self.resources = {"main": [{"id": 101, "song_name": "Song",
                                    "duration": 3, "start": 0, "end": 3}]}
        self.style = {"themes": "LUMINOUS", "darkness": 0.0,
                      "position": {"video": {"overlay": [0.5, 0.9], "height": 0.3}}}
        self.trans = {"enabled": False, "duration": 0}
        _LoudnormRecordingGenerator.records = []

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("core.ffmpeg.resolve_encoder",
                                       return_value="libx264"))
        stack.enter_context(mock.patch("core.render_cpu.resolve_app_path",
                                       side_effect=lambda path: self.black_bg))
        stack.enter_context(mock.patch("core.render_cpu.gen_black_video",
                                       side_effect=AssertionError("不該真的造底板")))
        stack.enter_context(mock.patch("core.render_cpu.VideoSegmentGenerator",
                                       _LoudnormRecordingGenerator))
        stack.enter_context(mock.patch("core.render_cpu.InfoSegmentGenerator",
                                       _LoudnormRecordingGenerator))
        self.measure = stack.enter_context(mock.patch(
            "core.render_cpu.measure_audio_loudnorm", return_value={"fake": 1.0}))
        self.build = stack.enter_context(mock.patch(
            "core.render_cpu.build_loudnorm_filter", return_value="LNF"))

    def _render(self, loudnorm: dict) -> list:
        encoder = {"hwaccel": False, "brand": None, "bitrate": 5000,
                   "resolution": (1920, 1080), "loudnorm": loudnorm}
        return self.render_cpu.render_all_video_clips(
            self.resources, self.clips_dir, self.trans, encoder, self.style,
            force_render=True, bake_fades=True)

    def test_disabled_skips_measure_and_passes_none(self):
        failed = self._render({"enabled": False, "target_i": -16.0,
                               "target_tp": -2.0, "target_lra": 9.0})
        self.assertEqual(failed, [])
        self.measure.assert_not_called()
        self.build.assert_not_called()
        self.assertEqual(_LoudnormRecordingGenerator.records,
                         [{"id": 101, "filter": None}])

    def test_custom_targets_are_passed_to_both_passes(self):
        failed = self._render({"enabled": True, "target_i": -16.0,
                               "target_tp": -2.0, "target_lra": 9.0})
        self.assertEqual(failed, [])
        self.assertEqual(self.measure.call_count, 1)
        kwargs = self.measure.call_args.kwargs
        self.assertEqual((kwargs["target_i"], kwargs["target_tp"], kwargs["target_lra"]),
                         (-16.0, -2.0, 9.0))
        build_kwargs = self.build.call_args.kwargs
        self.assertEqual((build_kwargs["target_i"], build_kwargs["target_tp"],
                          build_kwargs["target_lra"]), (-16.0, -2.0, 9.0))
        self.assertEqual(_LoudnormRecordingGenerator.records,
                         [{"id": 101, "filter": "LNF"}])


# ---------------------------------------------------------------------------
# _render_params：VIDEO_ENCODER 的「使用者指定」vs「自動」
# ---------------------------------------------------------------------------


class RenderParamsTest(unittest.TestCase):
    """`VIDEO_ENCODER` 是「使用者點名編碼器」的唯一入口（真的走 `_render_params` 分支）。

    判據在 `core.ffmpeg.resolve_encoder`：`if encoder_param.get('hwaccel') and
    encoder_param.get('codec')`——只給 codec 不給 hwaccel 不會生效，所以這裡斷言的是
    「兩個都給」，不是「有 codec 就好」。config 一律經 `core.paths.read_global_config`
    餵進去（真的 `global_config.yaml` 一個位元組都不碰）。
    """

    def _params(self, **config) -> dict:
        base = {"VIDEO_RES": (1920, 1080), "VIDEO_BITRATE": 5000,
                "VIDEO_TRANS_ENABLE": True, "VIDEO_TRANS_TIME": 1.0}
        base.update(config)
        with mock.patch("core.paths.read_global_config", return_value=base):
            encoder_param, trans_param = export_ops._render_params()
        return {"encoder": encoder_param, "trans": trans_param}

    def test_empty_encoder_means_auto(self):
        encoder = self._params(VIDEO_ENCODER="")["encoder"]
        self.assertFalse(encoder["hwaccel"])
        self.assertIsNone(encoder["brand"])
        self.assertNotIn("codec", encoder, "自動分支不准帶 codec，否則會蓋掉實探")
        self.assertEqual(encoder["bitrate"], 5000)
        self.assertEqual(encoder["resolution"], (1920, 1080))

    def test_whitespace_and_missing_key_mean_auto(self):
        self.assertNotIn("codec", self._params(VIDEO_ENCODER="   ")["encoder"])
        self.assertFalse(self._params(VIDEO_ENCODER="   ")["encoder"]["hwaccel"])
        missing = self._params()["encoder"]      # 完全沒有 VIDEO_ENCODER 這個鍵
        self.assertFalse(missing["hwaccel"])
        self.assertNotIn("codec", missing)

    def test_software_encoder_is_honoured(self):
        encoder = self._params(VIDEO_ENCODER="libx264")["encoder"]
        self.assertTrue(encoder["hwaccel"], "只給 codec 不算指定，hwaccel 必須一起給")
        self.assertEqual(encoder["codec"], "libx264")
        self.assertIsNone(encoder["brand"], "軟編沒有品牌")

    def test_software_encoder_is_stripped_and_x265_works(self):
        encoder = self._params(VIDEO_ENCODER="  libx265  ")["encoder"]
        self.assertTrue(encoder["hwaccel"])
        self.assertEqual(encoder["codec"], "libx265")
        self.assertIsNone(encoder["brand"])

    def test_hardware_encoder_carries_its_brand(self):
        encoder = self._params(VIDEO_ENCODER="h264_qsv")["encoder"]
        self.assertTrue(encoder["hwaccel"])
        self.assertEqual(encoder["codec"], "h264_qsv")
        self.assertEqual(encoder["brand"], "Intel")

    def test_unknown_encoder_falls_back_to_auto(self):
        encoder = self._params(VIDEO_ENCODER="不存在")["encoder"]
        self.assertFalse(encoder["hwaccel"])
        self.assertIsNone(encoder["brand"])
        self.assertNotIn("codec", encoder)

    def test_transition_and_resolution_are_untouched(self):
        params = self._params(VIDEO_TRANS_ENABLE=False, VIDEO_TRANS_TIME=2.5,
                              VIDEO_RES=(1280, 720), VIDEO_ENCODER="h264_nvenc")
        self.assertEqual(params["trans"], {"enabled": False, "duration": 2.5})
        self.assertEqual(params["encoder"]["resolution"], (1280, 720))
        self.assertEqual(params["encoder"]["brand"], "NVIDIA")

    def test_loudnorm_settings_are_injected_from_settings_ops(self):
        audio = {"enabled": False, "target_i": -16.0,
                 "target_tp": -2.0, "target_lra": 9.0}
        base = {"VIDEO_RES": (1920, 1080), "VIDEO_BITRATE": 5000}
        with mock.patch("core.paths.read_global_config", return_value=base), \
                mock.patch("core.settings_ops.read_audio_settings", return_value=audio):
            encoder, _trans = export_ops._render_params()
        self.assertEqual(encoder["loudnorm"], audio)

    def test_loudnorm_defaults_when_settings_ops_reads_defaults(self):
        base = {"VIDEO_RES": (1920, 1080), "VIDEO_BITRATE": 5000}
        with mock.patch("core.paths.read_global_config", return_value=base):
            encoder, _trans = export_ops._render_params()
        self.assertEqual(encoder["loudnorm"], {"enabled": True, "target_i": -14.0,
                                               "target_tp": -1.5, "target_lra": 11.0})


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
