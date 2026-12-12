"""FFmpeg 工具層：core 內唯一的 ffmpeg 定位、編碼器探測與子進程入口。

來源與沿革
----------
`get_ffmpeg_binary` 最早由 `utils/Quadrants/RenderIO.py` 抽出（2026-12-08，波 1）。當時
RenderIO 改成「重新導出 core.ffmpeg 的同名函數」，所以兩邊本來就只有一份實作，這次合併
沒有第二份要消滅——比對過兩個版本的實作主體（cwd → 應用根 → PATH，三檔都不中就丟
FileNotFoundError）逐字相同，差別只在「應用根怎麼來」：舊版靠 `__file__` 往上三層推，
這裡用 `core.paths.APP_ROOT`，不把目錄層數寫死在程式裡。

2026-12-09 刪掉 `core/render_gpu/` 之後，CPU 渲染路（`core/render_cpu.py`）真正用到的
其餘六個符號也搬進來，這裡成為 ffmpeg 相關的唯一入口：

* `resolve_encoder`＋`encoder_tuning`：本批實際要用的編碼器（判據只此一份）。
* `run_owned_complete`：把 Popen 登記給當前渲染任務，取消能真的終止 ffmpeg。
* `render_checkpoint`：寫幀熱路徑上的取消檢查點。
* `measure_audio_loudnorm`／`build_loudnorm_filter`：2-pass EBU R128 的量測與
  第二遍線性校正濾鏡（量測結果帶進程內快取）。
* `get_ffprobe_binary`：ffprobe 定位（優先 ffmpeg 同目錄，其次 PATH），量時長用。

另外把原本住在 `SafeRender` 的取消協議（`RenderJob`／`RenderCancelled`）一起搬了過來：
`export_ops` 的 `--limit` 試渲靠它「渲到第 N 段就停」，而 `RenderJob` 登記的正是這裡的
子進程——協議和登記簿分居兩處只會再一次互相 import。

**沒有**搬過來的（連同舊包一起刪，避免留下零調用死代碼）：`probe_software_encoders`、
`check_ffmpeg_version`、`retry_on_lock`、`get_ffmpeg_encoder_args`、FFmpegWriter／各種
Reader 類，以及 SafeRender 的 loudnorm 與 IslandConcat 的 xfade；這些在 core 內沒有調用方。

不 import streamlit / nicegui / utils（tests/test_no_ui_imports.py 會擋）。
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Optional, Set, Tuple

from core.paths import APP_ROOT
# 編碼器唯一的一張表在 core.variables（HW_ENCODERS）：這裡只按它實探、按它取調參。
# 放 variables 而不是放本模塊，是因為 variables 只 import os——反過來會讓常量模塊
# 拖上 numpy／PIL 這些重依賴。encoder_tuning 也從那裡轉手，render_cpu 沿用同一個導入口。
from core.variables import (ENCODER_BY_CODEC, SOFTWARE_ENCODER,
                            encoder_probe_order, encoder_tuning)


def get_ffmpeg_binary(tool_name: str = 'ffmpeg') -> str:
    """解析 FFmpeg 工具路徑：運行目錄 → 應用根目錄 → PATH。

    只信 os.getcwd() 不夠：隨包的 ffmpeg.exe 放在應用根，而 cwd 取決於用戶怎麼啟動
    （快捷方式"起始於"填錯、從別的目錄啟動都不一樣）。PATH 上沒有 ffmpeg 的機器
    於是會在這一步默默拿不到工具。以前 B 站下載合併還會把 cwd 切到 videos/downloads
    （現已取消，見 video_crawler.bilibili_download），那時連頁面其它環節的解析都不一致。
    """
    executable = f"{tool_name}.exe" if os.name == 'nt' else tool_name
    for candidate in (os.path.join(os.getcwd(), executable), os.path.join(APP_ROOT, executable)):
        if os.path.exists(candidate):
            return candidate

    resolved = shutil.which(tool_name)
    if resolved:
        return resolved

    raise FileNotFoundError(f"未找到 {executable}")


def get_ffprobe_binary() -> str:
    """解析 ffprobe：優先找 ffmpeg 同目錄的兄弟檔，其次沿用 get_ffmpeg_binary 的 PATH 查找。

    兩支工具是同一個包發的：ffmpeg 能從 scoop／應用根找到，ffprobe 通常就在隔壁，
    但某些機器只把 ffmpeg 放進 PATH。全都找不到時回字面量 `ffprobe`，讓子進程自己
    報「找不到」，而不是在 Python 這層丟 FileNotFoundError（呼叫方多半只想要一個
    「量不到時長」的軟失敗）。
    """
    executable = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    try:
        ffmpeg = get_ffmpeg_binary("ffmpeg")
    except FileNotFoundError:
        ffmpeg = ""
    if ffmpeg:
        sibling = os.path.join(os.path.dirname(ffmpeg), executable)
        if os.path.exists(sibling):
            return sibling

    try:
        return get_ffmpeg_binary("ffprobe")
    except FileNotFoundError:
        return "ffprobe"


# ============================================================================
# 硬件編碼器探測
# ============================================================================

_hw_encoder_cache = None
_hw_probe_cache = None

# 實探的優先序與顯示名不寫第二份：Variables.HW_ENCODERS 的列表順序就是 detect_hw_encoder
# 的挑選序（第一個"列裡有且實探通過"的算最優），取用走 encoder_probe_order()。


def _encode_probe_ok(codec: str) -> bool:
    """真編一幀 nullsrc 看驅動買不買賬：`-encoders` 裡列出來不等於能編（驅動版本不滿足
    時報錯的是編碼那一步），所以判據必須是實際跑一次。失敗原因只打最後一行 stderr。"""
    probe = subprocess.run(
        [get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'error',
         '-f', 'lavfi', '-i', 'nullsrc=s=256x256:d=0.04:r=25',
         '-c:v', codec, '-f', 'null', '-'],
        capture_output=True, text=True, timeout=10
    )
    if probe.returncode != 0:
        reason = probe.stderr.strip().split('\n')[-1] if probe.stderr.strip() else '未知原因'
        print(f"[ffmpeg] {codec} 不可用: {reason}")
    return probe.returncode == 0


def probe_hw_encoders() -> list:
    """本機**實際可用**的硬件編碼器，按 Variables.HW_ENCODERS 的優先序返回
    [(codec, 顯示名), ...]。

    為什麼單獨要有這一個：頁面下拉框要列出"能選的牌子"，而 detect_hw_encoder 只回第一名。
    兩邊必須共用同一份探測結果——否則下拉框按 `-encoders` 的列表說 AMD 可選，渲染時實探
    又說 AMD 不可用，用戶點下去就是一場失敗。結果進程級緩存（每個候選實探一次，幾毫秒）。
    """
    global _hw_probe_cache
    if _hw_probe_cache is not None:
        return _hw_probe_cache
    available = []
    try:
        result = subprocess.run(
            [get_ffmpeg_binary('ffmpeg'), '-hide_banner', '-encoders'],
            capture_output=True, text=True, timeout=10
        )
        output = result.stdout + result.stderr
        for codec, name in encoder_probe_order():
            if codec in output and _encode_probe_ok(codec):
                available.append((codec, name))
    except Exception as e:
        print(f"[ffmpeg] Warning: 檢測硬件編碼器失敗: {e}")
    _hw_probe_cache = available
    return available


def detect_hw_encoder() -> Tuple[str, str]:
    """檢測可用的 FFmpeg 硬件編碼器（取優先序里第一個可用的）。

    Returns:
        (codec_name, display_name)，如 ('h264_nvenc', 'NVIDIA NVENC')；
        無可用硬件編碼器時回退軟編（表裡 SOFTWARE_ENCODER 那一行）。
    """
    global _hw_encoder_cache
    if _hw_encoder_cache is not None:
        return _hw_encoder_cache

    available = probe_hw_encoders()
    if available:
        _hw_encoder_cache = available[0]
        print(f"[ffmpeg] 檢測到硬件編碼器: {_hw_encoder_cache[1]} ({_hw_encoder_cache[0]})")
        return _hw_encoder_cache

    _hw_encoder_cache = (SOFTWARE_ENCODER, ENCODER_BY_CODEC[SOFTWARE_ENCODER]['name'])
    print("[ffmpeg] 未檢測到硬件編碼器，使用 CPU 軟件編碼")
    return _hw_encoder_cache


def resolve_encoder(encoder_param: dict) -> str:
    """本批**實際要用**的編碼器，並把結論寫回 encoder_param['codec']。

    判據只此一份：用戶點名了（hwaccel 且給了 codec；軟件檔也走這一支）就用他點的，
    否則實探、實探不通才 libx264。以前這條判據長在 SegmentUtils._build_encoding_args
    裡，而指紋、GPU 路、拼接各自去讀 encoder_param['codec'] —— 那個值是頁面寫的，
    頁面寫的時候不知道渲染器會不會改用它，於是"記的"和"用的"可以不是同一個（點名
    Intel 時 GPU 路照樣自己探測，指紋裡卻記 qsv）。寫回之後，下游讀到的都是真正跑過
    ffmpeg 的那一個。
    """
    codec = None
    if encoder_param.get('hwaccel') and encoder_param.get('codec'):
        codec = encoder_param['codec']
    if not codec:
        codec, _ = detect_hw_encoder()
    encoder_param['codec'] = codec
    return codec


# ============================================================================
# 音頻響度測量：2-pass EBU R128 loudnorm
# ============================================================================
# 舊做法是 volumedetect 的 mean_volume（RMS 平均值）→ 一個 volume 增益。平均值沒有
# 峰值／動態資訊，安靜段被整體推高、大動態曲目容易削波或聽起來被抽吸。這裡改成
# 業界標準的 2-pass loudnorm：Pass 1 只量（I/TP/LRA/thresh/offset），Pass 2 用
# linear=true 做**靜態**線性增益（不啟動動態壓縮），輸出響度對齊 -14 LUFS。
# Pass 1 任何失敗（缺檔／靜音 -inf／非有限值／逾時／ffmpeg 失敗）一律回 None，
# 呼叫方據此「不套濾鏡」，絕不拿殘缺的 measured_* 去跑第二遍。

DEFAULT_LOUDNORM_I = -14.0
DEFAULT_LOUDNORM_TP = -1.5
DEFAULT_LOUDNORM_LRA = 11.0

# Pass 2 loudnorm 需要的 measured_* 欄位（名稱沿用 ffmpeg 的 JSON 輸出）。
_LOUDNORM_JSON_FIELDS = ('input_i', 'input_tp', 'input_lra',
                         'input_thresh', 'target_offset')

# (abspath, mtime_ns, size, start, duration, (target_i, target_tp, target_lra))
# -> measured dict。只緩存成功值：失敗（尤其逾時）若也記住，換了檔案也救不回來。
_audio_loudnorm_cache = {}


def _finite_float(value) -> Optional[float]:
    """把 ffmpeg 輸出的字串轉成有限浮點；-inf／nan／非數字一律回 None。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_loudnorm_json(stderr: str) -> Optional[dict]:
    """取 stderr 裡**最後一個**含 loudnorm 欄位的 JSON 物件。

    ffmpeg 會把 JSON 印在一般日誌之間，且同一段可能出現多個 `{...}`（濾鏡設定、
    進度資訊）。從尾端往前找第一個欄位齊全且能 json.loads 的物件，才不會抓到殘缺塊。
    """
    if not stderr:
        return None
    for match in reversed(list(re.finditer(r'\{[^{}]*\}', stderr, re.S))):
        try:
            data = json.loads(match.group(0))
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and all(k in data for k in _LOUDNORM_JSON_FIELDS):
            return data
    return None


def measure_audio_loudnorm(audio_path: str, start: float = 0,
                           duration: Optional[float] = None, *,
                           target_i: float = DEFAULT_LOUDNORM_I,
                           target_tp: float = DEFAULT_LOUDNORM_TP,
                           target_lra: float = DEFAULT_LOUDNORM_LRA
                           ) -> Optional[dict]:
    """Pass 1：只解音訊跑 loudnorm，回傳可用於第二遍的 measured 參數。

    回傳 dict 含 ``input_i``／``input_tp``／``input_lra``／``input_thresh``／
    ``target_offset``（float）與目標值；回 None 表示不該套響度濾鏡（缺檔、靜音
    的 ``input_i == "-inf"``、非有限浮點、超過 30 秒、ffmpeg 非零返回碼、找不到
    JSON）。快取鍵包含絕對路徑、mtime_ns、size、量測區間與目標參數：同一條 BGM
    被多個片段共用只 spawn 一次子進程，檔案被替換時自動失效。
    """
    if not audio_path:
        return None
    try:
        stat = os.stat(audio_path)
    except OSError:
        return None
    try:
        start_f = float(start or 0)
        duration_f = None if duration is None else float(duration)
        targets = (float(target_i), float(target_tp), float(target_lra))
    except (TypeError, ValueError):
        return None
    if duration_f is not None and duration_f <= 0:
        duration_f = None

    key = (os.path.abspath(audio_path), stat.st_mtime_ns, stat.st_size,
           round(start_f, 3),
           None if duration_f is None else round(duration_f, 3), targets)
    cached = _audio_loudnorm_cache.get(key)
    if cached is not None:
        return dict(cached)

    loudnorm = (f'loudnorm=I={targets[0]}:TP={targets[1]}:LRA={targets[2]}'
                f':print_format=json')
    cmd = [get_ffmpeg_binary('ffmpeg'), '-hide_banner', '-nostats', '-loglevel', 'info']
    if start_f > 0:
        cmd += ['-ss', f'{start_f:.3f}']
    cmd += ['-i', audio_path]
    if duration_f is not None:
        cmd += ['-t', f'{duration_f:.3f}']
    # 只解音訊（-vn）：量響度不需要解畫面，長片段或高解析源才不會把時間花在解碼視頻。
    cmd += ['-vn', '-af', loudnorm, '-f', 'null', '-']

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        print(f"[ffmpeg] Warning: loudnorm 量測逾時（>30s），本段不套響度濾鏡: {audio_path}")
        return None
    except Exception as e:  # noqa: BLE001 - 量測失敗不該讓整段渲染停擺
        print(f"[ffmpeg] Warning: loudnorm 量測失敗: {e}")
        return None

    stderr = result.stderr or ''
    if result.returncode != 0:
        tail = (stderr.strip().splitlines() or [''])[-1][-200:]
        print(f"[ffmpeg] Warning: loudnorm 量測返回碼 {result.returncode}，"
              f"本段不套響度濾鏡: {tail}")
        return None
    data = _parse_loudnorm_json(stderr)
    if data is None:
        print("[ffmpeg] Warning: loudnorm 量測輸出找不到 JSON，本段不套響度濾鏡")
        return None

    measured = {}
    for field_name in _LOUDNORM_JSON_FIELDS:
        value = _finite_float(data.get(field_name))
        if value is None:
            # 整段靜音時 input_i 是 -inf；nan/inf 進了 linear 濾鏡會產出 NaN 樣本
            return None
        measured[field_name] = value
    measured.update({'target_i': targets[0], 'target_tp': targets[1],
                     'target_lra': targets[2]})
    _audio_loudnorm_cache[key] = dict(measured)
    return measured


def build_loudnorm_filter(measured: Optional[dict], *,
                          target_i: float = DEFAULT_LOUDNORM_I,
                          target_tp: float = DEFAULT_LOUDNORM_TP,
                          target_lra: float = DEFAULT_LOUDNORM_LRA
                          ) -> Optional[str]:
    """Pass 2：把 Pass 1 的 measured 參數組成 linear=true 的 loudnorm 濾鏡字串。

    回 None = 不套濾鏡（量測失敗或參數殘缺）。``linear=true`` 是硬性要求：它讓
    ffmpeg 只做靜態線性增益，不會像 1-pass 的動態模式那樣逐幀壓縮把人聲／鼓點壓出
    抽吸感。濾鏡本身會把內部工作採樣率升到 192kHz，呼叫方需在鏈尾用 ``-ar`` 或
    ``aresample`` 拉回原本的輸出採樣率。
    """
    if not isinstance(measured, dict):
        return None
    try:
        input_i = float(measured['input_i'])
        input_tp = float(measured['input_tp'])
        input_lra = float(measured['input_lra'])
        input_thresh = float(measured['input_thresh'])
        target_offset = float(measured['target_offset'])
        out_i = float(target_i)
        out_tp = float(target_tp)
        out_lra = float(target_lra)
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in
               (input_i, input_tp, input_lra, input_thresh, target_offset,
                out_i, out_tp, out_lra)):
        return None

    return (
        f'loudnorm=I={out_i}:TP={out_tp}:LRA={out_lra}'
        f':measured_I={input_i:.2f}'
        f':measured_TP={input_tp:.2f}'
        f':measured_LRA={input_lra:.2f}'
        f':measured_thresh={input_thresh:.2f}'
        f':offset={target_offset:.2f}'
        f':linear=true:print_format=summary'
    )


# ============================================================================
# 當前渲染任務的取消協議
# ============================================================================
# 以前這個鉤子住在 RenderIO，因為它是 ffmpeg 子進程的登記處，而主循環在別的模塊裡：
# 寫幀熱路徑要能「問一句有沒有被取消」，又不想為了這句話反向 import 渲染器。刪掉
# render_gpu 之後這段協議跟著 ffmpeg 入口走，注入方（哪個渲染器建的 job）可以是任何人。

_ACTIVE_RENDER_JOB = None


class RenderCancelled(RuntimeError):
    """當前 job 被取消。"""


@dataclass
class RenderJob:
    """一次渲染任務的取消令牌 + 子進程登記簿。

    只終止**自己登記過的** Popen，不按進程名搜索／查殺：同一台機器上還可能有別的
    ffmpeg 在跑（預覽、別的存檔），按名字殺會連坐。寫幀熱路徑問 `check_cancelled()`，
    編碼前把 Popen 交給 `register_child()`，取消就能立刻終止那一條命令。
    """

    job_id: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    children: Set[object] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def register_child(self, process):
        with self.lock:
            self.children.add(process)
        if self.cancel_event.is_set():
            _terminate_owned_process(process)

    def unregister_child(self, process):
        with self.lock:
            self.children.discard(process)

    def cancel(self):
        self.cancel_event.set()
        with self.lock:
            children = list(self.children)
        for process in children:
            _terminate_owned_process(process)

    def check_cancelled(self):
        if self.cancel_event.is_set():
            raise RenderCancelled(f"渲染任务 {self.job_id} 已取消")


def _terminate_owned_process(process):
    """只終止當前 RenderJob 登記的 Popen 對象，不按進程名搜索／查殺。"""
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=2)
    except Exception:
        try:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
        except Exception:
            pass


def set_active_render_job(job):
    global _ACTIVE_RENDER_JOB
    _ACTIVE_RENDER_JOB = job


def clear_active_render_job(job=None):
    global _ACTIVE_RENDER_JOB
    if job is None or _ACTIVE_RENDER_JOB is job:
        _ACTIVE_RENDER_JOB = None


def get_active_render_job():
    return _ACTIVE_RENDER_JOB


def render_checkpoint():
    """在寫幀等熱路徑檢查任務取消；不按進程名操作任何外部進程。"""
    job = _ACTIVE_RENDER_JOB
    if job is not None:
        job.check_cancelled()


# ============================================================================
# 子進程啟動（登記給當前任務，取消可精準終止）
# ============================================================================

def run_owned_command(cmd: list, **kwargs):
    """運行當前任務的外部命令；Popen 登記到當前 job，取消可精準終止。"""
    job = _ACTIVE_RENDER_JOB
    process = subprocess.Popen(cmd, **kwargs)
    if job is not None:
        job.register_child(process)
    try:
        return process.communicate()
    finally:
        if job is not None:
            job.unregister_child(process)


def run_owned_complete(cmd: list, encoding: Optional[str] = 'utf-8'):
    """run_owned_command 的"要返回碼 + 兩條流"版本，供 render_cpu 編碼用。

    encoding 必須允許 None：以前 IslandConcat 三處調用**刻意**傳 None 走本機 locale，
    否則 Windows 那條"另一個程序正在使用此文件"的中文提示會變亂碼而漏掉
    `_is_lockish_text`（標註成 str 時 Pylance 直接報"None 不可分配給 str"）。那條路已
    隨 render_gpu 刪除，參數保留是為了不改變調用方的簽名假設。

    那邊原來寫的是 `subprocess.run(check=True, capture_output=True)`：Popen 是 run() 內部
    私有的，`cancel_render` 手裡沒有進程對象，只能等這條 ffmpeg 自己編完——**取消點了沒
    反應**就是這麼來的。登記給當前 job 之後，取消會真的終止這次編碼。
    """
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding=encoding, errors='replace')
    job = _ACTIVE_RENDER_JOB
    if job is not None:
        job.register_child(process)
    try:
        out, err = process.communicate()
        return process.returncode, out, err
    finally:
        if job is not None:
            job.unregister_child(process)
