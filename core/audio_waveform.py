"""A1 音訊軌波形：FFmpeg 抽低頻單聲道 PCM → dB 峰值 → 落盤快取。

前端只畫圖，不碰解碼：整片交給瀏覽器 Web Audio 解，等於把每支影片在 UI 執行緒再解一次，
時間軸首屏就沒了。這裡用 FFmpeg 把片段降採到 8 kHz 單聲道 s16le，只取每桶最大絕對值，
資料量與影片長度無關（固定 `bins` 個 0~1 浮點數）。

三層分工：
* `pcm_s16le_to_db_peaks`：純函式，PCM bytes → 正規化峰值；可單獨測。
* `extract_clip_waveform`：單段影音檔 → 波形；帶 `CREATE_NO_WINDOW`／15 秒 timeout。
* `extract_timeline_waveforms`：按時間軸 payload 的同一套規則解析 intro/main/ending，
  以 `<save_dir>/.cache/waveforms_v1.json` 原子快取（鍵含相對路徑、mtime_ns、size、
  start、duration、bins），未命中的段用 4 條執行緒並發抽取。

硬規則：不 import streamlit / nicegui / utils，也不 import 任何 UI 或前端物件
（`tests/test_no_ui_imports.py` 會擋）。
"""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from core.ffmpeg import get_ffmpeg_binary
from core.paths import DATA_ROOT, resolve_app_path, resolve_data_path
from core.variables import audios_path

# 這些數字是前後端共用的契約：前端 A1 canvas 的高度與顏色由 CSS／JS 決定，這裡只管資料形狀。
SAMPLE_RATE = 8000
DEFAULT_BINS = 80
FLOOR_DB = -60.0
FFMPEG_TIMEOUT = 15
MAX_WORKERS = 4
CACHE_VERSION = 1
CACHE_DIRNAME = ".cache"
CACHE_FILENAME = "waveforms_v1.json"

_STATUSES = ("ok", "missing", "no_audio", "error")
# 只快取「客觀且穩定」的結果：error（timeout／暫時性失敗）不快取，下輪重試。
_CACHEABLE = ("ok", "no_audio")

# 同一份存檔的 cache 檔只允許單一寫者，避免兩次請求各自 read-modify-write 互相覆蓋。
_CACHE_LOCK = threading.Lock()

# FFmpeg 對「檔案沒有音軌」的幾種說法（不同版本措辭略有差異）。
_NO_AUDIO_HINTS = (
    "does not contain any stream",
    "matches no streams",
    "no audio stream",
)


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _amp_to_db(amp: float) -> float:
    """16-bit 振幅 → dBFS（滿幅 32768 當 0 dB）。"""
    return 20.0 * math.log10(amp / 32768.0)


def _amp_to_norm(amp: int, floor_db: float) -> float:
    """振幅 → 正規化峰值 [0,1]：`floor_db` 映射 0、0 dB 映射 1，保留 3 位小數。"""
    if amp <= 0:
        return 0.0
    if floor_db >= 0:
        return 1.0
    db = _amp_to_db(amp)
    norm = (db - floor_db) / (0.0 - floor_db)
    return round(max(0.0, min(1.0, norm)), 3)


def pcm_s16le_to_db_peaks(
    pcm_bytes: bytes, bins: int, floor_db: float = FLOOR_DB
) -> tuple[list[float], float | None]:
    """16-bit LE 單聲道 PCM 切 `bins` 桶，每桶取最大絕對值轉 dB。

    Returns:
        (peaks, max_db)：`peaks` 長度恆為 `bins`（樣本不足的桶補 0）；
        `max_db` 是整段最大振幅的 dBFS，全靜音（或空資料）時 None。
    """
    bins = max(1, int(bins))
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    count = usable // 2
    if count <= 0:
        return [0.0] * bins, None

    samples = struct.unpack(f"<{count}h", pcm_bytes[:usable])
    # 逐樣本分桶（樣本 i 落 i*bins//count），保證 count>=bins 時每桶都有樣本；
    # 樣本少於桶數時尾端空桶補 0（正常影片 8 kHz 之下不會發生）。
    bucket_max = [0] * bins
    for index, sample in enumerate(samples):
        bin_index = index * bins // count
        value = -sample if sample < 0 else sample
        if value > bucket_max[bin_index]:
            bucket_max[bin_index] = value

    max_abs = max(bucket_max)
    peaks = [_amp_to_norm(value, floor_db) for value in bucket_max]
    max_db = None if max_abs == 0 else round(_amp_to_db(max_abs), 2)
    return peaks, max_db


def _empty_result(status: str) -> dict:
    return {"status": status, "peaks": [], "max_db": None}


def _looks_like_no_audio(stderr_text: str) -> bool:
    lowered = stderr_text.lower()
    return any(hint in lowered for hint in _NO_AUDIO_HINTS)


def extract_clip_waveform(
    media_path: str,
    start: float,
    duration: float,
    *,
    bins: int = DEFAULT_BINS,
    ffmpeg_bin: str | None = None,
) -> dict:
    """抽單段影音檔的 dB 峰值。

    FFmpeg 一律 `-vn -ac 1 -ar 8000 -f s16le -`：只留音訊、降到 8 kHz、單聲道，資料直接
    走 stdout，不落暫存檔。子進程必帶 `CREATE_NO_WINDOW`（Windows 上不彈黑窗）與
    15 秒 timeout（壞檔／網路磁碟不會把執行緒掛死）。

    Returns:
        {"status": "ok"|"missing"|"no_audio"|"error", "peaks": [...], "max_db": float|None}
    """
    if not media_path or not os.path.isfile(media_path):
        return _empty_result("missing")

    start = max(0.0, _as_float(start, 0.0))
    duration = _as_float(duration, 0.0)
    if duration <= 0:
        return _empty_result("no_audio")

    try:
        binary = ffmpeg_bin or get_ffmpeg_binary("ffmpeg")
    except FileNotFoundError as exc:
        print(f"[audio_waveform] 找不到 ffmpeg：{exc}")
        return _empty_result("error")

    cmd = [
        binary, "-v", "error",
        "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
        "-i", media_path,
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-f", "s16le", "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=FFMPEG_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        print(f"[audio_waveform] 抽波形逾時（{FFMPEG_TIMEOUT}s）：{media_path}")
        return _empty_result("error")
    except OSError as exc:
        print(f"[audio_waveform] 抽波形失敗：{media_path}（{exc}）")
        return _empty_result("error")

    if proc.returncode != 0:
        stderr_text = (proc.stderr or b"").decode("utf-8", "replace").strip()
        status = "no_audio" if _looks_like_no_audio(stderr_text) else "error"
        tail = stderr_text.splitlines()[-1] if stderr_text else f"退出碼 {proc.returncode}"
        print(f"[audio_waveform] {status}：{media_path}（{tail}）")
        return _empty_result(status)

    pcm = proc.stdout or b""
    if not pcm:
        # 有音軌但整個時間窗沒有樣本（例如 -ss 落在片尾之外）。
        return _empty_result("no_audio")

    peaks, max_db = pcm_s16le_to_db_peaks(pcm, bins)
    return {"status": "ok", "peaks": peaks, "max_db": max_db}


def _cache_relpath(path: str) -> str:
    """快取鍵裡的「相對路徑」：錨在資料根，存檔搬家或換磁碟機時鍵仍穩定。"""
    try:
        return os.path.relpath(path, DATA_ROOT)
    except ValueError:
        return path


def _signature(rel_path: str, stat_result: os.stat_result, start: float,
               duration: float, bins: int) -> str:
    """同一個檔案＋同一段時間＋同樣桶數才共用快取；mtime／size 任一變就自然失效。"""
    return "|".join((
        rel_path.replace("\\", "/"),
        str(stat_result.st_mtime_ns),
        str(stat_result.st_size),
        f"{start:.3f}",
        f"{duration:.3f}",
        str(bins),
    ))


def _load_cache(cache_path: str) -> dict:
    if not cache_path or not os.path.isfile(cache_path):
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
        return {}
    entries = data.get("entries")
    return entries if isinstance(entries, dict) else {}


def _save_cache(cache_path: str, entries: dict) -> None:
    """原子寫入：同目錄 tmp → os.replace；被占用就重試，失敗留舊檔（不原地寫壞）。"""
    directory = os.path.dirname(cache_path)
    os.makedirs(directory, exist_ok=True)
    tmp_path = f"{cache_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"version": CACHE_VERSION, "entries": entries},
                      f, ensure_ascii=False)
        for _ in range(20):
            try:
                os.replace(tmp_path, cache_path)
                return
            except PermissionError:
                time.sleep(0.03)
        raise PermissionError(f"{cache_path} 一直被占用，本次未更新")
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _coerce_cached(raw) -> dict | None:
    """讀回的舊快取可能是手改／舊版格式：形狀不對就當未命中，不要讓壞資料畫出假波形。"""
    if not isinstance(raw, dict) or raw.get("status") not in _STATUSES:
        return None
    peaks = raw.get("peaks")
    if not isinstance(peaks, list):
        return None
    cleaned = []
    for value in peaks:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        cleaned.append(round(max(0.0, min(1.0, float(value))), 3))
    max_db = raw.get("max_db")
    if max_db is not None:
        if isinstance(max_db, bool) or not isinstance(max_db, (int, float)):
            return None
        max_db = round(float(max_db), 2)
    return {"status": raw["status"], "peaks": cleaned, "max_db": max_db}


def _segment_specs(video_config: dict) -> list[tuple]:
    """按 `timeline_payload` 的同一套規則列出每段的 (key, 檔案, start, duration, no_sound)。

    * main：`video` 是相對資料根的路徑，`start` 是來源入點、`duration` 是播放長度。
    * intro／ending：渲染時吃的是 `assets/Audios/bgm.mp3`（`render_cpu` 的 BGM 規則），
      每頁都從 0 起算；`no_sound` 的頁不抽。
    """
    bgm_path = resolve_app_path(os.path.join(audios_path, "bgm.mp3"))
    specs = []
    for section in ("intro", "main", "ending"):
        clips = video_config.get(section) or []
        if not isinstance(clips, list):
            continue
        for idx, clip in enumerate(clips):
            if not isinstance(clip, dict):
                continue
            duration = max(1.0, _as_float(clip.get("duration"), 10.0))
            no_sound = bool(clip.get("no_sound"))
            if section == "main":
                media_path = resolve_data_path(str(clip.get("video") or ""))
                start = max(0.0, _as_float(clip.get("start"), 0.0))
            else:
                media_path = bgm_path
                start = 0.0
            specs.append((f"{section}:{idx}", media_path, start, duration, no_sound))
    return specs


def extract_timeline_waveforms(
    paths: dict, video_config: dict, *, bins: int = DEFAULT_BINS
) -> dict:
    """時間軸全部片段的波形：`{"section:idx": {status, peaks, max_db}}`。

    快取位置固定 `<save_dir>/.cache/waveforms_v1.json`；命中直接回、未命中才 spawn
    FFmpeg（4 條執行緒）。缺檔／靜音段不進快取（檔案補上後下一次就會重抽），
    抽取錯誤也不進快取（下一輪重試）。
    """
    if not isinstance(video_config, dict):
        return {}

    specs = _segment_specs(video_config)
    if not specs:
        return {}

    save_dir = ""
    if isinstance(paths, dict) and paths.get("video_config"):
        save_dir = os.path.dirname(resolve_data_path(str(paths["video_config"])))
    cache_path = os.path.join(save_dir, CACHE_DIRNAME, CACHE_FILENAME) if save_dir else ""

    cached = _load_cache(cache_path)
    results: dict[str, dict] = {}
    fresh: dict[str, dict] = {}
    # 同一個檔案＋同一段時間只抽一次（例如各 intro 頁共用同一段 BGM）。
    pending: dict[str, list[str]] = {}
    pending_spec: dict[str, tuple] = {}

    for key, media_path, start, duration, no_sound in specs:
        if no_sound:
            results[key] = _empty_result("no_audio")
            continue
        if not media_path:
            results[key] = _empty_result("missing")
            continue
        try:
            stat_result = os.stat(media_path)
        except OSError:
            results[key] = _empty_result("missing")
            continue
        if not os.path.isfile(media_path):
            results[key] = _empty_result("missing")
            continue

        signature = _signature(
            _cache_relpath(media_path), stat_result, start, duration, bins)
        hit = _coerce_cached(cached.get(signature))
        if hit is not None:
            results[key] = hit
            if hit["status"] in _CACHEABLE:
                fresh[signature] = hit
            continue
        pending.setdefault(signature, []).append(key)
        pending_spec.setdefault(signature, (media_path, start, duration))

    dirty = False
    if pending:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {
                pool.submit(
                    extract_clip_waveform, media_path, start, duration, bins=bins
                ): signature
                for signature, (media_path, start, duration) in pending_spec.items()
            }
            for future in as_completed(futures):
                signature = futures[future]
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001 - 單段失敗不該拖垮整條時間軸
                    print(f"[audio_waveform] 並發抽取失敗：{exc}")
                    result = _empty_result("error")
                if not isinstance(result, dict) or result.get("status") not in _STATUSES:
                    result = _empty_result("error")
                for key in pending[signature]:
                    results[key] = result
                if result["status"] in _CACHEABLE:
                    fresh[signature] = result
                    dirty = True

    if cache_path and fresh and dirty:
        with _CACHE_LOCK:
            try:
                _save_cache(cache_path, fresh)
            except Exception as exc:  # noqa: BLE001 - 快取寫不進去只影響下次速度
                print(f"[audio_waveform] 寫波形快取失敗：{exc}")

    # 依 payload 順序輸出，前端／測試比對時穩定。
    return {spec[0]: results[spec[0]] for spec in specs if spec[0] in results}
