"""片頭／片尾的專屬背景。

一般曲目片段的背景是通用的 assets/BgClips/bg.mp4；片頭／片尾則用主題目錄下的
Background.png（例如 Base/intro/mmj/Background.png）當固定畫面，再疊文字底板與文字。
這裡負責：
  - 找到該主題的靜態背景圖
  - 需要影片輸入時（出片端 ffmpeg / GPU 解碼），把靜態圖快取成一支可 loop 的背景影片
"""

import os
import subprocess

from utils.PathUtils import is_artifact_valid
from utils.Variables import image_root_path, bgclips_path

_DEFAULT_DURATION = 60.0
_FPS = 30


def theme_name(theme: str) -> str:
    t = str(theme or "default")
    return t[7:] if t.startswith("custom_") else t


def intro_bg_still(theme: str) -> str:
    """主題的片頭靜態背景圖；不存在就回空字串（呼叫端退回 bg.mp4）。"""
    p = os.path.join(image_root_path, "Base", "intro", theme_name(theme), "Background.png")
    return p if is_artifact_valid(p) else ""


def _ffmpeg_binary() -> str:
    try:
        from utils.Quadrants.RenderIO import get_ffmpeg_binary
        return get_ffmpeg_binary("ffmpeg")
    except Exception:
        return "ffmpeg"


def ensure_intro_bg_video(theme: str, duration: float = _DEFAULT_DURATION) -> str:
    """把片頭靜態背景轉成一支背景影片（快取在 BgClips/）；失敗回空字串。"""
    still = intro_bg_still(theme)
    if not still:
        return ""
    out = os.path.join(bgclips_path, f"bg_intro_{theme_name(theme)}.mp4")
    if is_artifact_valid(out):
        # 背景圖換過就要重生成，否則會一直吃舊快取影片
        try:
            if os.path.getmtime(still) <= os.path.getmtime(out):
                return out
        except OSError:
            return out

    staged = out + ".part.mp4"
    try:
        cmd = [
            _ffmpeg_binary(), "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-framerate", str(_FPS), "-t", f"{duration:.1f}",
            "-i", still,
            "-vf", "scale=1920:1080,setsar=1",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-r", str(_FPS), "-an", staged,
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=300)
        if proc.returncode != 0 or not os.path.exists(staged) or os.path.getsize(staged) == 0:
            try:
                os.remove(staged)
            except OSError:
                pass
            print(f"[IntroBackground] 背景影片生成失敗: {proc.stderr[-300:] if proc.stderr else ''}")
            return ""
        os.replace(staged, out)
        return out if is_artifact_valid(out) else ""
    except Exception as exc:
        try:
            if os.path.exists(staged):
                os.remove(staged)
        except OSError:
            pass
        print(f"[IntroBackground] 背景影片生成例外: {exc}")
        return ""
