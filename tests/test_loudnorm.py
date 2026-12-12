"""2-pass EBU R128 loudnorm 的契約測試。

釘住四件事：
1. Pass 1 只解音訊、帶 `-ss`/`-t`/`-vn`、30 秒逾時與 Windows 不彈窗旗標，且從 stderr
   取**最後一個**完整 JSON。
2. 靜音（`input_i == "-inf"`）／非有限值／缺檔／逾時／非零返回碼／找不到 JSON 一律回
   None——呼叫方據此不套濾鏡，而不是拿殘缺 measured_* 硬跑第二遍。
3. 快取鍵含 abspath/mtime_ns/size/區間/目標值：同檔重複量只 spawn 一次，mtime 一變就失效。
4. Pass 2 字串必含 `linear=true`，且 `render_cpu` 的濾鏡鏈把它排在 `afade` **之前**，
   舊的 `volume=...dB` 不得回來；指紋鍵已升版，舊 RMS 片段會被判過期。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import ffmpeg as ff  # noqa: E402
from core import render_cpu, settings_ops  # noqa: E402
from core.contracts import CoreError  # noqa: E402

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _workspace_tmp(prefix: str) -> str:
    """在 workspace 的 `_tmp/` 下開唯一目錄。

    沙箱下 `tempfile.mkdtemp()` 以 0o700 建目錄，產生的 DACL 會讓後續寫入（含
    ffmpeg 子進程）被拒；`_tmp/` 已在 .gitignore，改用預設 mode 建立即可繼承
    沙箱的寫入 ACE。
    """
    base = os.path.join(APP_ROOT, "_tmp")
    os.makedirs(base, exist_ok=True)
    for _ in range(100):
        path = os.path.join(base, f"{prefix}{os.urandom(4).hex()}")
        try:
            os.makedirs(path)          # 不傳 mode：預設權限才會繼承寫入 ACE
            return path
        except FileExistsError:
            continue
    raise RuntimeError("無法建立測試暫存目錄")


def _payload(**overrides) -> dict:
    data = {
        "input_i": "-23.40",
        "input_tp": "-4.10",
        "input_lra": "7.20",
        "input_thresh": "-33.90",
        "target_offset": "0.12",
    }
    data.update(overrides)
    return data


def _completed(stderr: str, returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["ffmpeg"], returncode=returncode,
                                       stdout="", stderr=stderr)


class _TempAudioMixin:
    def setUp(self):
        ff._audio_loudnorm_cache.clear()
        self.addCleanup(ff._audio_loudnorm_cache.clear)
        self.root = _workspace_tmp("loudnorm_ut_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.audio = os.path.join(self.root, "bgm.m4a")
        with open(self.audio, "wb") as fh:
            fh.write(b"fake-audio-for-stat")


class LoudnormPass1Test(_TempAudioMixin, unittest.TestCase):
    def test_parses_last_json_and_builds_command(self):
        first = json.dumps(_payload(input_i="-30.00"))
        last = json.dumps(_payload(input_i="-18.00"))
        stderr = f"[loudnorm] other logs\n{first}\nmid {last}\n[out] done"
        with mock.patch("core.ffmpeg.subprocess.run",
                        return_value=_completed(stderr)) as run:
            measured = ff.measure_audio_loudnorm(self.audio, start=5, duration=10)

        self.assertIsNotNone(measured)
        self.assertAlmostEqual(measured["input_i"], -18.00)   # 最後一個 JSON 才算數
        self.assertAlmostEqual(measured["input_tp"], -4.10)
        self.assertAlmostEqual(measured["input_lra"], 7.20)
        self.assertAlmostEqual(measured["input_thresh"], -33.90)
        self.assertAlmostEqual(measured["target_offset"], 0.12)

        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["timeout"], 30)
        self.assertEqual(kwargs["creationflags"], _CREATE_NO_WINDOW)

        cmd = list(run.call_args.args[0])
        self.assertIn("-vn", cmd, "Pass 1 不准解畫面")
        self.assertLess(cmd.index("-ss"), cmd.index("-i"), "-ss 應放在輸入之前")
        self.assertEqual(cmd[cmd.index("-ss") + 1], "5.000")
        self.assertEqual(cmd[cmd.index("-t") + 1], "10.000")
        null_at = cmd.index("-f")
        self.assertEqual(cmd[null_at + 1], "null")
        self.assertEqual(cmd[-1], "-")
        af = cmd[cmd.index("-af") + 1]
        self.assertIn("loudnorm=I=-14.0:TP=-1.5:LRA=11.0", af)
        self.assertIn("print_format=json", af)
        self.assertNotIn("linear=true", af, "Pass 1 只量測，不該帶 linear")

    def test_silence_inf_returns_none(self):
        with mock.patch("core.ffmpeg.subprocess.run",
                        return_value=_completed(json.dumps(_payload(input_i="-inf")))):
            self.assertIsNone(ff.measure_audio_loudnorm(self.audio))
        self.assertEqual(ff._audio_loudnorm_cache, {}, "失敗不得進快取")

    def test_non_finite_values_return_none(self):
        for bad in ("nan", "inf", "-inf", "not-a-number"):
            with self.subTest(value=bad):
                ff._audio_loudnorm_cache.clear()
                with mock.patch(
                        "core.ffmpeg.subprocess.run",
                        return_value=_completed(json.dumps(_payload(input_tp=bad)))):
                    self.assertIsNone(ff.measure_audio_loudnorm(self.audio))

    def test_missing_file_returns_none_without_spawning(self):
        missing = os.path.join(self.root, "no_such.m4a")
        with mock.patch("core.ffmpeg.subprocess.run",
                        side_effect=AssertionError("缺檔不該 spawn ffmpeg")):
            self.assertIsNone(ff.measure_audio_loudnorm(missing))

    def test_timeout_returns_none(self):
        with mock.patch("core.ffmpeg.subprocess.run",
                        side_effect=subprocess.TimeoutExpired("ffmpeg", 30)):
            self.assertIsNone(ff.measure_audio_loudnorm(self.audio))

    def test_nonzero_exit_and_missing_json_return_none(self):
        with mock.patch("core.ffmpeg.subprocess.run",
                        return_value=_completed("boom", returncode=1)):
            self.assertIsNone(ff.measure_audio_loudnorm(self.audio))
        ff._audio_loudnorm_cache.clear()
        with mock.patch("core.ffmpeg.subprocess.run",
                        return_value=_completed("no json here", returncode=0)):
            self.assertIsNone(ff.measure_audio_loudnorm(self.audio))

    def test_cache_hit_and_targets_are_part_of_key(self):
        fake = _completed(json.dumps(_payload()))
        with mock.patch("core.ffmpeg.subprocess.run", return_value=fake) as run:
            first = ff.measure_audio_loudnorm(self.audio)
            second = ff.measure_audio_loudnorm(self.audio)
            other_target = ff.measure_audio_loudnorm(self.audio, target_i=-16.0)
        self.assertEqual(run.call_count, 2, "同檔同參數只量一次；換目標值必須重量")
        self.assertEqual(first, second)
        self.assertAlmostEqual(other_target["target_i"], -16.0)
        # 回傳的是副本：呼叫方改動不污染快取
        first["input_i"] = 999.0
        self.assertNotEqual(ff.measure_audio_loudnorm(self.audio)["input_i"], 999.0)
        self.assertEqual(run.call_count, 2)

    def test_mtime_invalidates_cache(self):
        fake = _completed(json.dumps(_payload()))
        with mock.patch("core.ffmpeg.subprocess.run", return_value=fake) as run:
            self.assertIsNotNone(ff.measure_audio_loudnorm(self.audio))
            stat = os.stat(self.audio)
            os.utime(self.audio, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
            self.assertIsNotNone(ff.measure_audio_loudnorm(self.audio))
        self.assertEqual(run.call_count, 2, "mtime/size 變了就不能沿用舊量測")


class LoudnormFilterTest(unittest.TestCase):
    def test_linear_filter_contains_measured_values(self):
        measured = {k: float(v) for k, v in _payload().items()}
        filt = ff.build_loudnorm_filter(measured)
        self.assertIsNotNone(filt)
        self.assertIn("loudnorm=I=-14.0:TP=-1.5:LRA=11.0", filt)
        self.assertIn("measured_I=-23.40", filt)
        self.assertIn("measured_TP=-4.10", filt)
        self.assertIn("measured_LRA=7.20", filt)
        self.assertIn("measured_thresh=-33.90", filt)
        self.assertIn("offset=0.12", filt)
        self.assertIn("linear=true", filt)
        self.assertNotIn("afade", filt)

    def test_none_incomplete_or_non_finite_returns_none(self):
        self.assertIsNone(ff.build_loudnorm_filter(None))
        self.assertIsNone(ff.build_loudnorm_filter({}))
        broken = {k: float(v) for k, v in _payload().items()}
        del broken["input_thresh"]
        self.assertIsNone(ff.build_loudnorm_filter(broken))
        self.assertIsNone(ff.build_loudnorm_filter({**_payload_as_floats(),
                                                    "input_i": float("nan")}))

    def test_target_override(self):
        filt = ff.build_loudnorm_filter(_payload_as_floats(), target_i=-16.0,
                                        target_tp=-2.0, target_lra=7.0)
        self.assertIn("loudnorm=I=-16.0:TP=-2.0:LRA=7.0", filt)


def _payload_as_floats() -> dict:
    return {k: float(v) for k, v in _payload().items()}


class RenderCpuFilterChainTest(unittest.TestCase):
    def setUp(self):
        self.generator = object.__new__(render_cpu.VideoGenerator)

    def test_loudnorm_is_before_afade_and_old_volume_gain_is_gone(self):
        filt = ff.build_loudnorm_filter(_payload_as_floats())
        _v_fx, a_fx = render_cpu.VideoGenerator._build_effects(
            self.generator, 10.0, 1.0, filt)

        self.assertIn("linear=true", a_fx)
        self.assertLess(a_fx.index("linear=true"), a_fx.index("afade=t=in"),
                        "loudnorm 必須排在 afade 之前")
        self.assertIn(f"aresample={render_cpu.DEFAULT_AUDIO_SAMPLE_RATE}", a_fx)
        self.assertNotIn("volume=", a_fx, "舊 RMS→volume 增益不得回來")
        # 收尾的 apad/atrim/asetpts 还在（AAC 帧不对齐的历史修复）
        self.assertIn("apad,atrim=0:10.000", a_fx)
        self.assertIn("asetpts=N/SR/TB", a_fx)

    def test_without_filter_chain_stays_unchanged(self):
        _v_fx, a_fx = render_cpu.VideoGenerator._build_effects(
            self.generator, 10.0, 0.0, None)
        self.assertNotIn("loudnorm", a_fx)
        self.assertNotIn("afade", a_fx)
        self.assertNotIn("volume=", a_fx)


class FingerprintTest(unittest.TestCase):
    def _loudness_key(self, loudnorm) -> str:
        encoder = {"resolution": (1920, 1080), "bitrate": 5000, "codec": "libx264",
                   "loudnorm": loudnorm}
        style = {"darkness": 0.0,
                 "position": {"video": {"overlay": [0.5, 0.9], "height": 0.3}}}
        captured = {}

        def fake_digest(payload):
            captured.update(payload)
            return "sig"

        with mock.patch.object(render_cpu, "_digest", side_effect=fake_digest):
            render_cpu.global_render_signature(encoder, style, {"enabled": False}, True)
        return captured["loudness"]

    def test_loudness_key_is_upgraded_so_old_rms_clips_go_stale(self):
        encoder = {"resolution": (1920, 1080), "bitrate": 5000, "codec": "libx264"}
        style = {"darkness": 0.0,
                 "position": {"video": {"overlay": [0.5, 0.9], "height": 0.3}}}
        captured = {}

        def fake_digest(payload):
            captured.update(payload)
            return "sig"

        with mock.patch.object(render_cpu, "_digest", side_effect=fake_digest):
            render_cpu.global_render_signature(encoder, style, {"enabled": False}, True)

        self.assertEqual(captured["loudness"],
                         "loudnorm_ebu_r128_i-14_tp-1.5_linear")
        self.assertNotEqual(captured["loudness"], "per-clip-v2")

    def test_default_enabled_keeps_legacy_key(self):
        """預設值不能讓已渲好的片段無謂失效：鍵必須與升級前逐字相同。"""
        self.assertEqual(
            self._loudness_key({"enabled": True, "target_i": -14.0,
                                "target_tp": -1.5, "target_lra": 11.0}),
            "loudnorm_ebu_r128_i-14_tp-1.5_linear")

    def test_custom_targets_change_key(self):
        self.assertEqual(
            self._loudness_key({"enabled": True, "target_i": -16.0,
                                "target_tp": -2.0, "target_lra": 9.0}),
            "loudnorm_ebu_r128_i-16_tp-2_lra9_linear")

    def test_disabled_key(self):
        self.assertEqual(self._loudness_key({"enabled": False}),
                         "loudnorm_off")


class AudioSettingsTest(unittest.TestCase):
    """`settings_ops` 的音訊設定讀寫契約（暫存檔放 `_tmp`，避開 tempfile 的 ACL）。"""

    def setUp(self):
        self.root = _workspace_tmp("audio_settings_ut_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.config_path = os.path.join(self.root, "global_config.yaml")
        patcher = mock.patch("core.paths.GLOBAL_CONFIG_PATH", self.config_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write(self, data: dict) -> None:
        import yaml

        with open(self.config_path, "w", encoding="utf-8") as handle:
            yaml.safe_dump(data, handle)

    def _read_file(self) -> dict:
        import yaml

        with open(self.config_path, "r", encoding="utf-8") as handle:
            return yaml.safe_load(handle) or {}

    def test_defaults_when_keys_missing_or_invalid(self):
        self._write({"DATA_ROOT": "datas",
                     "AUDIO_LOUDNORM_I": -99,
                     "AUDIO_LOUDNORM_TP": "loud",
                     "AUDIO_LOUDNORM_LRA": True})
        settings = settings_ops.read_audio_settings()
        self.assertEqual(settings, {"enabled": True, "target_i": -14.0,
                                    "target_tp": -1.5, "target_lra": 11.0})

    def test_apply_writes_and_reads_back_preserving_other_keys(self):
        self._write({"DATA_ROOT": "datas", "VIDEO_BITRATE": 5000,
                     "KEEP_ME": {"nested": [1, 2]}})
        updated = settings_ops.apply_audio_settings(
            enabled=False, target_i=-16.0, target_tp=-2.0, target_lra=9.0)
        self.assertEqual(updated, {"enabled": False, "target_i": -16.0,
                                   "target_tp": -2.0, "target_lra": 9.0})
        self.assertEqual(settings_ops.read_audio_settings(), updated)
        on_disk = self._read_file()
        self.assertEqual(on_disk["DATA_ROOT"], "datas")
        self.assertEqual(on_disk["VIDEO_BITRATE"], 5000)
        self.assertEqual(on_disk["KEEP_ME"], {"nested": [1, 2]})
        self.assertEqual(on_disk["AUDIO_LOUDNORM_ENABLE"], False)
        self.assertAlmostEqual(on_disk["AUDIO_LOUDNORM_I"], -16.0)
        self.assertAlmostEqual(on_disk["AUDIO_LOUDNORM_TP"], -2.0)
        self.assertAlmostEqual(on_disk["AUDIO_LOUDNORM_LRA"], 9.0)

    def test_partial_update_keeps_other_values(self):
        self._write({"DATA_ROOT": "datas"})
        settings_ops.apply_audio_settings(target_i=-12.0)
        settings_ops.apply_audio_settings(target_tp=-3.0)
        settings = settings_ops.read_audio_settings()
        self.assertEqual(settings["target_i"], -12.0)
        self.assertEqual(settings["target_tp"], -3.0)
        self.assertEqual(settings["target_lra"], 11.0)
        self.assertTrue(settings["enabled"])

    def test_out_of_range_and_non_numeric_raise_without_writing(self):
        self._write({"DATA_ROOT": "datas"})
        cases = (
            {"target_i": -25.0}, {"target_i": -4.0},
            {"target_tp": -10.0}, {"target_tp": 0.5},
            {"target_lra": 0.5}, {"target_lra": 21.0},
            {"target_i": "loud"}, {"enabled": "yes"},
        )
        for kwargs in cases:
            with self.subTest(**kwargs):
                with self.assertRaises(CoreError) as ctx:
                    settings_ops.apply_audio_settings(**kwargs)
                self.assertEqual(ctx.exception.code, "audio_settings_invalid")
        on_disk = self._read_file()
        self.assertEqual(on_disk, {"DATA_ROOT": "datas"},
                         "校驗失敗時一個鍵都不能寫進檔案")


class RealFfmpegLoudnormTest(unittest.TestCase):
    """真跑一次 ffmpeg：證明 Pass 1 命令可執行、Pass 2 字串能被 ffmpeg 接受。"""

    def test_measure_then_apply_linear_filter(self):
        try:
            ffmpeg = ff.get_ffmpeg_binary("ffmpeg")
        except FileNotFoundError:
            self.skipTest("本機找不到 ffmpeg，跳過 loudnorm 整合測試")

        root = _workspace_tmp("loudnorm_real_")
        self.addCleanup(shutil.rmtree, root, True)
        tone = os.path.join(root, "tone.m4a")

        def _run(cmd):
            return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=30,
                                  creationflags=_CREATE_NO_WINDOW)

        made = _run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
                     "-c:a", "aac", "-b:a", "128k", tone])
        self.assertEqual(made.returncode, 0, f"造測試音檔失敗：{made.stderr[-500:]}")
        self.assertTrue(os.path.isfile(tone))

        ff._audio_loudnorm_cache.clear()
        measured = ff.measure_audio_loudnorm(tone)
        self.assertIsNotNone(measured, "真實 ffmpeg 量不到 1 秒正弦波的響度")
        self.assertLess(measured["input_i"], 0.0)

        filt = ff.build_loudnorm_filter(measured)
        self.assertIn("linear=true", filt)
        applied = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", tone,
                        "-vn", "-af", filt, "-f", "null", "-"])
        self.assertEqual(applied.returncode, 0,
                         f"Pass 2 濾鏡字串被 ffmpeg 拒絕：{applied.stderr[-800:]}")


if __name__ == "__main__":
    unittest.main()
