"""模板專屬背景（底圖）。

「底圖」與通用的 assets/BgClips/bg.mp4 在出片時是同一層：都是鋪在成績板下方的背景。
差別只在優先序——模板有自己的背景就用它，沒有才退回 bg.mp4。

模板背景可以兩種形态，檔案都放在 Base/intro/<模板>/ 底下：
  - Background.png  靜態圖（例如 mmj 的舞台圖），出片時快取成一支可 loop 的背景影片
  - Background.mp4  直接給影片，不必轉檔，且可以動

這裡是唯一入口：CPU（SegmentUtils）、GPU（QuadRenderer）、頁面預覽都經過它。

依賴 `core.render_gpu`（QuadRenderer 的 RenderIO）：`get_ffmpeg_binary` 在函式內延遲
import，套件尚未落地或 import 失敗時回退到 PATH 上的 ffmpeg/ffprobe，不影響本模組 import。
"""

import os
import shutil
import subprocess

from core.paths import is_artifact_valid
from core.variables import image_root_path, bgclips_path

_DEFAULT_DURATION = 60.0
_FPS = 30


def theme_name(theme: str) -> str:
    t = str(theme or "default")
    return t[7:] if t.startswith("custom_") else t


def intro_bg_still(theme: str) -> str:
    """主題的背景靜態圖；不存在就回空字串（呼叫端退回 bg.mp4）。"""
    p = os.path.join(image_root_path, "Base", "intro", theme_name(theme), "Background.png")
    return p if is_artifact_valid(p) else ""


def intro_bg_video(theme: str) -> str:
    """主題專屬的背景影片（使用者上傳）；沒有就回空字串。

    有了它就不必再從圖片轉檔，出片直接拿這支影片當背景（可 loop）。
    """
    p = os.path.join(image_root_path, "Base", "intro", theme_name(theme), "Background.mp4")
    return p if is_artifact_valid(p) else ""


def theme_bg_kind(theme: str) -> str:
    """這個模板目前用自己的背景是哪一種：'video' / 'image' / ''（等於用共用 bg.mp4）。"""
    if intro_bg_video(theme):
        return "video"
    if intro_bg_still(theme):
        return "image"
    return ""


def is_video_usable(path: str) -> bool:
    """用 ffprobe 確認檔案裡真的有一條影片流。

    上傳端先擋壞檔：背景影片壞掉時，出片是每個片段各爆一次，錯誤訊息只會出現在
    ffmpeg 的 stderr 尾巴，很難聯想到是「幾天前上傳的那支背景」。
    """
    if not is_artifact_valid(path):
        return False
    try:
        from core.render_gpu.RenderIO import get_ffmpeg_binary
        probe = get_ffmpeg_binary("ffprobe")
    except Exception:
        probe = "ffprobe"
    try:
        proc = subprocess.run(
            [probe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
            capture_output=True, timeout=30,
        )
        return proc.returncode == 0 and b"video" in (proc.stdout or b"")
    except Exception as exc:
        print(f"[IntroBackground] ffprobe 檢查失敗: {exc}")
        return False


def _ffmpeg_binary() -> str:
    try:
        from core.render_gpu.RenderIO import get_ffmpeg_binary
        return get_ffmpeg_binary("ffmpeg")
    except Exception:
        return "ffmpeg"


def ensure_intro_bg_video(theme: str, duration: float = _DEFAULT_DURATION) -> str:
    """回傳可當背景影片用的檔案路徑；這個模板沒有專屬素材就回空字串。"""
    own_video = intro_bg_video(theme)
    if own_video:
        return own_video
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


def _bg_paths(theme: str):
    """該模板的背景檔案路徑組；模板名為空時回空 dict（呼叫端據此拒收）。"""
    key = str(theme or "").strip()
    if key.startswith("custom_"):
        key = key[7:]
    if not key:
        return {}
    base = os.path.join(image_root_path, "Base", "intro", key)
    return {
        "dir": base,
        "img": os.path.join(base, "Background.png"),
        "img_bak": os.path.join(base, "Background_bak.png"),
        "vid": os.path.join(base, "Background.mp4"),
        "vid_bak": os.path.join(base, "Background_bak.mp4"),
        "cache": os.path.join(bgclips_path, f"bg_intro_{key}.mp4"),
    }


def _clear_bg_cache(paths: dict) -> None:
    """素材換了就把從圖片轉出來的背景影片清掉，讓出片時依新素材重生。"""
    cache = paths.get("cache") or ""
    try:
        if cache and is_artifact_valid(cache):
            os.remove(cache)
    except OSError:
        pass


def apply_theme_background(theme: str, filename: str, data: bytes) -> dict:
    """把上傳的背景素材寫進該模板目錄。

    圖片 → Background.png（出片時轉成背景影片）；影片 → Background.mp4（直接用）。
    同一個模板只保留一種：換素材時舊的先備份成 *_bak，另一種則被移開，
    免得兩個檔案並存時分不清哪個生效。

    回 {"ok": bool, "kind": "image"|"video"|"", "message": str}。
    """
    paths = _bg_paths(theme)
    if not paths.get("dir"):
        return {"ok": False, "kind": "", "message": "未识别当前模板"}
    img, img_bak = paths["img"], paths["img_bak"]
    vid, vid_bak = paths["vid"], paths["vid_bak"]
    is_video = str(filename or "").lower().endswith(".mp4")
    try:
        os.makedirs(paths["dir"], exist_ok=True)
        if is_video:
            _bak_created = not is_artifact_valid(vid_bak)
            if is_artifact_valid(vid) and _bak_created:
                shutil.copy2(vid, vid_bak)
            with open(vid, "wb") as f:
                f.write(data)
            if not is_video_usable(vid):
                # 壞檔在這裡擋下來，不要等出片時每個片段各爆一次；
                # 並把原本那支影片放回去（連這次才建出來的備份也收掉），狀態回到上傳前
                try:
                    os.remove(vid)
                    if is_artifact_valid(vid_bak):
                        shutil.copy2(vid_bak, vid)
                        if _bak_created:
                            os.remove(vid_bak)
                except OSError:
                    pass
                return {"ok": False, "kind": "", "message": "这个视频读不出来（没有可解的影片流），已丢弃，请换一个文件"}
            # 圖片讓位給影片
            if is_artifact_valid(img):
                if is_artifact_valid(img_bak):
                    os.remove(img)
                else:
                    shutil.move(img, img_bak)
            kind, msg = "video", "已更新模板背景视频；出片直接用它当背景"
        else:
            if is_artifact_valid(img) and not is_artifact_valid(img_bak):
                shutil.copy2(img, img_bak)
            with open(img, "wb") as f:
                f.write(data)
            if not is_artifact_valid(img):
                return {"ok": False, "kind": "", "message": "图片保存失败（文件为空）"}
            # 影片讓位給圖片
            if is_artifact_valid(vid):
                if is_artifact_valid(vid_bak):
                    os.remove(vid)
                else:
                    shutil.move(vid, vid_bak)
            kind, msg = "image", "已更新模板背景图；出片时会依新图重生背景影片"
        _clear_bg_cache(paths)
        return {"ok": True, "kind": kind, "message": msg}
    except Exception as exc:
        return {"ok": False, "kind": "", "message": f"替换失败：{exc}"}


def restore_theme_background(theme: str) -> dict:
    """用備份還原模板背景：優先還原圖片（模板原圖），否則還原影片。"""
    paths = _bg_paths(theme)
    if not paths.get("dir"):
        return {"ok": False, "message": "未识别当前模板"}
    img, img_bak = paths["img"], paths["img_bak"]
    vid, vid_bak = paths["vid"], paths["vid_bak"]
    try:
        if is_artifact_valid(img_bak):
            shutil.copy2(img_bak, img)
            if is_artifact_valid(vid):
                os.remove(vid)
            # 過期的影片備份留著只會讓下一次還原回到莫名其妙的地方
            if is_artifact_valid(vid_bak):
                os.remove(vid_bak)
        elif is_artifact_valid(vid_bak):
            shutil.copy2(vid_bak, vid)
            if is_artifact_valid(img):
                os.remove(img)
        else:
            return {"ok": False, "message": "没有找到原始备份文件"}
        _clear_bg_cache(paths)
        return {"ok": True, "message": "背景已还原为原始素材"}
    except Exception as exc:
        return {"ok": False, "message": f"还原失败：{exc}"}
