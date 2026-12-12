"""路徑與配置讀寫：core 唯一的檔案系統入口。

由舊 `utils/PathUtils.py` 搬入（2026-12-08），與舊版的差別只有三點：

1. 不再 import streamlit。舊版 `load_config(use_cache=True)` 靠 `st.cache_data(ttl=60)`，
   這裡換成 `functools.lru_cache`，鍵仍是「路徑 + 檔案版本（mtime, size）」，
   語義不變：寫完再讀一定拿到新內容，不會因為一次保存清掉整批快取。
2. 新增 `DATA_ROOT`：`b30_datas/`、`videos/`、`music_datasets/`、`assets/BgClips/`
   所在的資料根。解析順序＝環境變數 `CHUGEN_DATA_ROOT` → `global_config.yaml` 的
   `DATA_ROOT` → 專案根。v2 過渡期指向凍結的舊倉庫（只讀取用）。
3. `get_video_duration` 改用 `ffprobe` 量時長（2026-12-09 起不再依賴 moviepy）：
   `core.ffmpeg.get_ffprobe_binary()` 定位工具，讀 `format=duration`；探測失敗照舊回 None。

保留舊語義的部分（刻意不改）：`b30_datas/...`、`videos/downloads/...` 這些**相對路徑**
照舊。既有存檔的 `video_configs.json` 裡存的就是相對路徑，改成絕對路徑會連帶改壞存檔格式。
所以 cli 進場時要 `enter_data_root()`（chdir 到 DATA_ROOT），P2/P5 再把「隱式 cwd」
換成顯式 resolver。
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from functools import lru_cache

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GLOBAL_CONFIG_PATH = os.path.join(APP_ROOT, "global_config.yaml")
DATA_ROOT_ENV = "CHUGEN_DATA_ROOT"

# 渲染暫存：刻意留在專案根（v2 自己的可寫區），不要寫進凍結舊倉庫。
TEMP_GENERATED_DIR = os.path.join(APP_ROOT, "videos", "temp_generated")

# 舊註解照留：.mp4 命名約定是 `{song_id}-{難度}.mp4`，video_configs.json 存的是
# `videos\\downloads\\...` 這種相對路徑；收成常數只為消滅「四處各寫一遍」。
DOWNLOADS_DIR = os.path.join("videos", "downloads")
# 過渡影片落盤位置（舊版 `videos/transitions`）；與 DOWNLOADS_DIR 同一套相對語義，
# 呼叫端做檔案 I/O 前要經 `resolve_data_path` 錨到 DATA_ROOT。
TRANSITIONS_DIR = os.path.join("videos", "transitions")
ERROR_LOG_DIR = os.path.join("videos", "error_logs")

DEFAULT_SAVE_ROOT = "b30_datas"

SAVE_ID_PATTERN = re.compile(r"^\d{8}_\d{6}$")


def _resolve_data_root() -> str:
    """資料根解析：環境變數 → global_config.yaml → 專案根。"""
    env_value = (os.environ.get(DATA_ROOT_ENV) or "").strip()
    if env_value:
        return os.path.abspath(env_value)
    value = ""
    if os.path.exists(GLOBAL_CONFIG_PATH):
        try:
            with open(GLOBAL_CONFIG_PATH, "r", encoding="utf-8") as f:
                import yaml

                config = yaml.load(f, Loader=yaml.FullLoader)
            if isinstance(config, dict):
                value = str(config.get("DATA_ROOT") or "").strip()
        except (OSError, ValueError):
            value = ""
    if not value:
        return APP_ROOT
    return os.path.normpath(value if os.path.isabs(value) else os.path.join(APP_ROOT, value))


DATA_ROOT = _resolve_data_root()


def data_root() -> str:
    """目前的資料根（匯入時解析一次；改了設定要重啟，跟 core 其他設定一致）。"""
    return DATA_ROOT


def resolve_data_path(path) -> str:
    """資料路徑解析：絕對路徑原樣回；相對路徑一律錨在 DATA_ROOT 下。

    存檔裡存的 `b30_datas\\...`、`videos\\downloads\\...` 都是相對路徑，舊版靠「啟動時
    chdir 到資料根」成立。這裡改成顯式解析，呼叫端不必先 chdir。
    """
    if not path:
        return ""
    return path if os.path.isabs(path) else os.path.normpath(os.path.join(DATA_ROOT, path))


def resolve_app_path(path) -> str:
    """隨程式分發的資產路徑（assets/ 底下的字體、底圖、BgClips）：錨在 APP_ROOT 下。"""
    if not path:
        return ""
    return path if os.path.isabs(path) else os.path.normpath(os.path.join(APP_ROOT, path))


def enter_data_root():
    """chdir 到資料根，回傳舊的 cwd（給 cli 進場／離開用）。

    過渡期存檔內的相對路徑靠這一步成立；P2 起改成顯式路徑解析後可以拿掉。
    """
    previous = os.getcwd()
    os.chdir(DATA_ROOT)
    return previous


def get_user_base_dir(username, root=DEFAULT_SAVE_ROOT):
    """某使用者的存檔根目錄。root 顯式傳入（相對路徑語義同舊版）。"""
    return os.path.join(root, username)


def get_user_version_dir(username, timestamp=None, root=DEFAULT_SAVE_ROOT):
    if timestamp is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return os.path.join(get_user_base_dir(username, root), timestamp)


def get_data_paths(username, timestamp=None, root=DEFAULT_SAVE_ROOT):
    """某份存檔的全部資料檔路徑（鍵名沿用舊版，UI／cli 都按這個查）。"""
    version_dir = get_user_version_dir(username, timestamp, root)
    return {
        "raw_file": os.path.join(version_dir, "b30_raw.json"),
        "data_file": os.path.join(version_dir, "b30_config.json"),
        "meta_file": os.path.join(version_dir, "save_meta.json"),
        "config_yt": os.path.join(version_dir, "b30_config_youtube.json"),
        "config_bi": os.path.join(version_dir, "b30_config_bilibili.json"),
        "custom_style": os.path.join(version_dir, "customization.json"),
        "video_config": os.path.join(version_dir, "video_configs.json"),
        "old_video_config": os.path.join(version_dir, "old_video_configs.json"),
        "exported_b30_search_config": os.path.join(version_dir, "exported_b30_search_config.json"),
        "image_dir": os.path.join(version_dir, "images"),
        "output_video_dir": os.path.join(version_dir, "videos"),
    }


def is_save_id(name):
    """存檔目錄名的形狀（YYYYmmdd_HHMMSS）；雜項目錄不算存檔。"""
    return bool(SAVE_ID_PATTERN.match(name))


def is_artifact_valid(path):
    """產物是否真的可用：檔案存在且非零位元組（0 位元組殼子不算）。"""
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def get_user_versions(username, root=DEFAULT_SAVE_ROOT):
    """列出某使用者的全部存檔版本（新到舊），名字不合形狀的一律略過。"""
    base_dir = get_user_base_dir(username, root)
    if not os.path.exists(base_dir):
        return []
    versions = [d for d in os.listdir(base_dir)
                if is_save_id(d) and os.path.isdir(os.path.join(base_dir, d))]
    return sorted(versions, reverse=True)


def _read_config(file_path):
    def read():
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)

    try:
        return read()
    except PermissionError:
        # Windows 上 os.replace 的目標有一個極短的「刪除待定」窗口，新開讀句柄會被
        # 拒絕（WinError 13），檔案本身完好。退讓重試，別讀成「檔案缺失」。
        for _ in range(20):
            time.sleep(0.03)
            try:
                return read()
            except PermissionError:
                continue
        raise


@lru_cache(maxsize=64)
def _cached_read_config(file_path, file_version):
    return _read_config(file_path)


def load_config(file_path, use_cache=False):
    """讀 JSON 配置。use_cache=True 時，同一檔案版本（mtime+size）才重用解析結果。"""
    if use_cache:
        try:
            file_version = (os.path.getmtime(file_path), os.path.getsize(file_path))
        except OSError:
            return _read_config(file_path)
        return _cached_read_config(file_path, file_version)
    return _read_config(file_path)


def save_config(config_file, config_data):
    """原子替換寫入；被占用時退讓重試，失敗就把異常拋出去（不原地寫壞）。"""
    tmp_file = f"{config_file}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(config_data, f, ensure_ascii=False, indent=4)
        for _ in range(20):
            try:
                os.replace(tmp_file, config_file)
                return
            except PermissionError:
                time.sleep(0.03)
        raise PermissionError(f"{config_file} 一直被占用，本次未更新（舊副本保持完整）")
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)


def read_global_config() -> dict:
    """讀 global_config.yaml；內容不是映射時直接報錯，不靜默兜成空 dict。"""
    if not os.path.exists(GLOBAL_CONFIG_PATH):
        raise FileNotFoundError(
            f"未找到 global_config.yaml（查找位置：{GLOBAL_CONFIG_PATH}）。"
            "請確認應用是否完整解壓，且該文件位於應用根目錄")
    with open(GLOBAL_CONFIG_PATH, "r", encoding="utf-8") as f:
        import yaml

        data = yaml.load(f, Loader=yaml.FullLoader)
    if not isinstance(data, dict):
        raise ValueError(
            f"global_config.yaml 的內容不是一個映射（讀到 {type(data).__name__}）："
            f"{GLOBAL_CONFIG_PATH}")
    return data


def write_global_config(config) -> None:
    """寫回 global_config.yaml；失敗讓呼叫方知道（不假裝成功）。"""
    tmp_file = f"{GLOBAL_CONFIG_PATH}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            import yaml

            yaml.dump(config, f)
        for _ in range(20):
            try:
                os.replace(tmp_file, GLOBAL_CONFIG_PATH)
                return
            except PermissionError:
                time.sleep(0.03)
        raise PermissionError(f"{GLOBAL_CONFIG_PATH} 一直被占用，本次未更新（舊副本保持完整）")
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)


def get_video_duration(video_path):
    """回傳時長（秒）；探測失敗回 None。呼叫方必須判 None，不能當 0 用。

    走 `ffprobe -show_entries format=duration`：以前用 moviepy 的 `VideoFileClip`，
    為了量一支影片要背整條解碼器鏈。ffprobe 是 ffmpeg 的兄弟檔，輸出一行浮點秒數；
    容器沒有 duration（某些串流／損毀檔）時回 "N/A"，這裡一併當探測失敗。
    """
    try:
        from core.ffmpeg import get_ffprobe_binary

        cmd = [
            get_ffprobe_binary(), "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "").strip() or
                               f"ffprobe 退出碼 {proc.returncode}")
        text = (proc.stdout or "").strip()
        duration = float(text) if text and text.upper() != "N/A" else None
        return duration
    except Exception as exc:  # noqa: BLE001 - 探測失敗本來就不該中斷流程
        print(f"Error getting video duration: {exc}")
        return None


def open_file_explorer(path):
    """用系統檔案總管打開路徑（脫離 UI 框架的 OS 動作）。

    傳入檔案路徑時在 Windows 用 ``explorer /select,<path>`` 直接高亮該檔；
    傳入目錄或尚不存在的路徑時打開所在目錄。Windows 的 explorer.exe 成功時
    常回傳 exit code 1，故改用非阻塞 Popen 避免誤判失敗或卡住事件迴圈。
    """
    if not path:
        return False
    norm = os.path.normpath(os.path.abspath(str(path)))
    is_file = os.path.isfile(norm)
    target_dir = os.path.dirname(norm) if is_file else (
        norm if os.path.isdir(norm) else os.path.dirname(norm)
    )
    if not is_file and not os.path.isdir(target_dir):
        return False
    try:
        if platform.system() == "Windows":
            if is_file:
                subprocess.Popen(["explorer", f"/select,{norm}"])
            else:
                subprocess.Popen(["explorer", target_dir])
        elif platform.system() == "Darwin":
            if is_file:
                subprocess.Popen(["open", "-R", norm])
            else:
                subprocess.Popen(["open", target_dir])
        elif platform.system() == "Linux":
            subprocess.Popen(["xdg-open", target_dir])
        return True
    except Exception:  # noqa: BLE001
        return False
