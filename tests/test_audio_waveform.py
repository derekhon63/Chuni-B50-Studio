"""`core.audio_waveform` 的單元測試（不 spawn 真的 FFmpeg，必要時 mock）。

覆蓋面：
1. dB 映射：靜音 / 0 dB / -30 dB / 低於 floor。
2. PCM 分桶：每桶取最大絕對值、樣本不足補 0、桶數夾邊界。
3. 落盤快取：命中只抽一次、mtime 變更後失效、原子寫入不留 tmp。
4. 缺檔／靜音段不 spawn FFmpeg。
5. mock FFmpeg：命令列契約（`-vn -ac 1 -ar 8000 -f s16le -`、timeout、CREATE_NO_WINDOW）、
   no_audio 與 error 的判定。

測試暫存目錄放在工作區 `_tmp/`（DSH 沙箱下系統 tempfile 可能被拒），不碰真實存檔。
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import audio_waveform  # noqa: E402

TMP_ROOT = os.path.join(ROOT, "_tmp")
_TMP_SEQ = 0


def _mkdtemp(prefix: str = "audio_waveform_") -> str:
    """工作區 `_tmp/` 下開獨立目錄（不用 tempfile：沙箱下 mkdtemp 目錄會被 ACL 拒絕寫入）。"""
    global _TMP_SEQ
    _TMP_SEQ += 1
    path = os.path.join(TMP_ROOT, f"{prefix}{os.getpid()}_{_TMP_SEQ}")
    os.makedirs(path, exist_ok=True)
    return path


def _silent_pcm(samples: int) -> bytes:
    return struct.pack(f"<{samples}h", *([0] * samples))


def _amp_for_db(db: float) -> int:
    """產生最接近指定 dBFS 的 16-bit 振幅（32768 當 0 dB 基準）。"""
    return max(0, min(32767, round(32768.0 * (10.0 ** (db / 20.0)))))


class DbMappingTest(unittest.TestCase):
    def test_silence_maps_to_zero(self):
        peaks, max_db = audio_waveform.pcm_s16le_to_db_peaks(_silent_pcm(8), 4)
        self.assertEqual(peaks, [0.0, 0.0, 0.0, 0.0])
        self.assertIsNone(max_db)

    def test_full_scale_maps_to_one(self):
        pcm = struct.pack("<1h", 32767)
        peaks, max_db = audio_waveform.pcm_s16le_to_db_peaks(pcm, 1)
        self.assertEqual(peaks, [1.0])
        self.assertAlmostEqual(max_db, 0.0, places=2)

    def test_minus_30_db_maps_to_midpoint(self):
        pcm = struct.pack("<1h", _amp_for_db(-30.0))
        peaks, max_db = audio_waveform.pcm_s16le_to_db_peaks(pcm, 1)
        self.assertEqual(peaks, [0.5])
        self.assertAlmostEqual(max_db, -30.0, places=1)

    def test_below_floor_clamps_to_zero(self):
        pcm = struct.pack("<1h", _amp_for_db(-70.0))
        peaks, _ = audio_waveform.pcm_s16le_to_db_peaks(pcm, 1)
        self.assertEqual(peaks, [0.0])

    def test_floor_argument_is_respected(self):
        pcm = struct.pack("<1h", _amp_for_db(-20.0))
        peaks, _ = audio_waveform.pcm_s16le_to_db_peaks(pcm, 1, floor_db=-40.0)
        self.assertEqual(peaks, [0.5])

    def test_empty_pcm_returns_zero_peaks(self):
        peaks, max_db = audio_waveform.pcm_s16le_to_db_peaks(b"", 3)
        self.assertEqual(peaks, [0.0, 0.0, 0.0])
        self.assertIsNone(max_db)


class PcmBinningTest(unittest.TestCase):
    def test_each_bin_uses_its_own_max_abs(self):
        # 4 個桶、8 個樣本：每桶兩個樣本，負值取絕對值。
        samples = [16384, 0, 0, 0, 32767, 0, 8192, -4096]
        pcm = struct.pack(f"<{len(samples)}h", *samples)
        peaks, max_db = audio_waveform.pcm_s16le_to_db_peaks(pcm, 4)
        self.assertEqual(peaks, [0.9, 0.0, 1.0, 0.799])
        self.assertAlmostEqual(max_db, 0.0, places=2)

    def test_more_bins_than_samples_keeps_zero_tail(self):
        pcm = struct.pack("<2h", 32767, 0)
        peaks, _ = audio_waveform.pcm_s16le_to_db_peaks(pcm, 4)
        self.assertEqual(len(peaks), 4)
        self.assertEqual(peaks[0], 1.0)
        self.assertEqual(sum(peaks[1:]), 0.0)

    def test_bins_clamped_to_at_least_one(self):
        pcm = struct.pack("<2h", 100, 200)
        peaks, _ = audio_waveform.pcm_s16le_to_db_peaks(pcm, 0)
        self.assertEqual(len(peaks), 1)
        self.assertGreater(peaks[0], 0.0)


class ExtractClipTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.video = os.path.join(self.tmp, "clip.mp4")
        with open(self.video, "wb") as f:
            f.write(b"fake-video")

    def _proc(self, returncode=0, stdout=b"", stderr=b""):
        return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)

    def test_missing_file_does_not_spawn_ffmpeg(self):
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary") as binary, \
                mock.patch.object(audio_waveform.subprocess, "run") as run:
            result = audio_waveform.extract_clip_waveform(
                os.path.join(self.tmp, "nope.mp4"), 0, 5)
        self.assertEqual(result, {"status": "missing", "peaks": [], "max_db": None})
        binary.assert_not_called()
        run.assert_not_called()

    def test_command_contract_and_ok_result(self):
        samples = [1000, 2000, 3000, 4000]
        pcm = struct.pack(f"<{len(samples)}h", *samples)
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary",
                               return_value="ffmpeg") as binary, \
                mock.patch.object(audio_waveform.subprocess, "run",
                                  return_value=self._proc(stdout=pcm)) as run:
            result = audio_waveform.extract_clip_waveform(
                self.video, 1.5, 2.0, bins=2)

        binary.assert_called_once_with("ffmpeg")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-v", cmd)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertLess(cmd.index("-t"), cmd.index("-i"))
        for token in ("-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"):
            self.assertIn(token, cmd)
        self.assertEqual(run.call_args.kwargs.get("timeout"), audio_waveform.FFMPEG_TIMEOUT)
        self.assertIn("creationflags", run.call_args.kwargs)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["peaks"]), 2)
        self.assertGreater(result["peaks"][1], result["peaks"][0])
        self.assertGreater(result["peaks"][1], 0.0)
        self.assertIsNotNone(result["max_db"])

    def test_no_audio_stream_reports_no_audio(self):
        proc = self._proc(
            returncode=1, stderr=b"Output file #0 does not contain any stream")
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary", return_value="ffmpeg"), \
                mock.patch.object(audio_waveform.subprocess, "run", return_value=proc):
            result = audio_waveform.extract_clip_waveform(self.video, 0, 5)
        self.assertEqual(result["status"], "no_audio")

    def test_other_ffmpeg_failure_reports_error(self):
        proc = self._proc(returncode=1, stderr=b"Invalid data found when processing input")
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary", return_value="ffmpeg"), \
                mock.patch.object(audio_waveform.subprocess, "run", return_value=proc):
            result = audio_waveform.extract_clip_waveform(self.video, 0, 5)
        self.assertEqual(result["status"], "error")

    def test_empty_stdout_reports_no_audio(self):
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary", return_value="ffmpeg"), \
                mock.patch.object(audio_waveform.subprocess, "run",
                                  return_value=self._proc(returncode=0, stdout=b"")):
            result = audio_waveform.extract_clip_waveform(self.video, 0, 5)
        self.assertEqual(result["status"], "no_audio")

    def test_timeout_reports_error(self):
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary", return_value="ffmpeg"), \
                mock.patch.object(audio_waveform.subprocess, "run",
                                  side_effect=audio_waveform.subprocess.TimeoutExpired("ffmpeg", 15)):
            result = audio_waveform.extract_clip_waveform(self.video, 0, 5)
        self.assertEqual(result["status"], "error")

    def test_missing_ffmpeg_binary_reports_error(self):
        with mock.patch.object(audio_waveform, "get_ffmpeg_binary",
                               side_effect=FileNotFoundError("ffmpeg")):
            result = audio_waveform.extract_clip_waveform(self.video, 0, 5)
        self.assertEqual(result["status"], "error")


class TimelineCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.video = os.path.join(self.tmp, "clip.mp4")
        with open(self.video, "wb") as f:
            f.write(b"fake-video")
        self.paths = {"video_config": os.path.join(self.tmp, "video_configs.json")}
        self.config = {
            "intro": [],
            "ending": [],
            "main": [{"video": self.video, "start": 3, "duration": 10}],
        }
        self.cache_path = os.path.join(
            self.tmp, audio_waveform.CACHE_DIRNAME, audio_waveform.CACHE_FILENAME)
        self.ok = {"status": "ok", "peaks": [0.1, 0.2], "max_db": -12.0}

    def test_cache_hit_avoids_second_extraction(self):
        fake = mock.Mock(return_value=dict(self.ok))
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            first = audio_waveform.extract_timeline_waveforms(self.paths, self.config)
            second = audio_waveform.extract_timeline_waveforms(self.paths, self.config)
        self.assertEqual(fake.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(first["main:0"], self.ok)
        self.assertTrue(os.path.isfile(self.cache_path))
        with open(self.cache_path, "r", encoding="utf-8") as f:
            stored = json.load(f)
        self.assertEqual(stored["version"], audio_waveform.CACHE_VERSION)
        self.assertEqual(len(stored["entries"]), 1)

    def test_mtime_change_invalidates_cache(self):
        fake = mock.Mock(return_value=dict(self.ok))
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            audio_waveform.extract_timeline_waveforms(self.paths, self.config)
            audio_waveform.extract_timeline_waveforms(self.paths, self.config)
            self.assertEqual(fake.call_count, 1)
            stat_result = os.stat(self.video)
            os.utime(self.video, ns=(stat_result.st_atime_ns,
                                     stat_result.st_mtime_ns + 1_000_000_000))
            audio_waveform.extract_timeline_waveforms(self.paths, self.config)
        self.assertEqual(fake.call_count, 2)

    def test_errors_are_not_cached(self):
        fake = mock.Mock(return_value={"status": "error", "peaks": [], "max_db": None})
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            audio_waveform.extract_timeline_waveforms(self.paths, self.config)
            audio_waveform.extract_timeline_waveforms(self.paths, self.config)
        self.assertEqual(fake.call_count, 2)
        self.assertFalse(os.path.exists(self.cache_path))

    def test_no_sound_segment_skips_ffmpeg(self):
        config = {"intro": [{"duration": 5, "no_sound": True}], "main": [], "ending": []}
        fake = mock.Mock()
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            result = audio_waveform.extract_timeline_waveforms(self.paths, config)
        fake.assert_not_called()
        self.assertEqual(result["intro:0"], {"status": "no_audio", "peaks": [], "max_db": None})

    def test_missing_media_skips_ffmpeg(self):
        config = {
            "intro": [], "ending": [],
            "main": [{"video": os.path.join(self.tmp, "gone.mp4"), "start": 0, "duration": 10}],
        }
        fake = mock.Mock()
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            result = audio_waveform.extract_timeline_waveforms(self.paths, config)
        fake.assert_not_called()
        self.assertEqual(result["main:0"], {"status": "missing", "peaks": [], "max_db": None})

    def test_intro_and_ending_use_bgm_from_zero(self):
        config = {
            "intro": [{"duration": 7}],
            "main": [],
            "ending": [{"duration": 4}],
        }
        fake = mock.Mock(return_value=dict(self.ok))
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            result = audio_waveform.extract_timeline_waveforms(self.paths, config)
        self.assertEqual(set(result), {"intro:0", "ending:0"})
        calls = fake.call_args_list
        self.assertEqual(len(calls), 2)
        for call, duration in zip(calls, (7.0, 4.0)):
            path, start = call.args[0], call.args[1]
            self.assertTrue(path.replace("\\", "/").endswith("assets/Audios/bgm.mp3"))
            self.assertEqual(start, 0.0)
            self.assertEqual(call.kwargs.get("bins"), audio_waveform.DEFAULT_BINS)
            self.assertEqual(call.args[2], duration)

    def test_cache_file_is_atomic_and_readable(self):
        fake = mock.Mock(return_value=dict(self.ok))
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            audio_waveform.extract_timeline_waveforms(self.paths, self.config)
        leftovers = [name for name in os.listdir(os.path.dirname(self.cache_path))
                     if name.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        with open(self.cache_path, "r", encoding="utf-8") as f:
            json.load(f)  # 壞檔會在這裡炸

    def test_corrupt_cache_falls_back_to_extraction(self):
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        with open(self.cache_path, "w", encoding="utf-8") as f:
            f.write("{not json")
        fake = mock.Mock(return_value=dict(self.ok))
        with mock.patch.object(audio_waveform, "extract_clip_waveform", fake):
            result = audio_waveform.extract_timeline_waveforms(self.paths, self.config)
        self.assertEqual(fake.call_count, 1)
        self.assertEqual(result["main:0"], self.ok)


if __name__ == "__main__":
    unittest.main()
