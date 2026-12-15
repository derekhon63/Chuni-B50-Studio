"""破壞性操作（刪檔）的唯一 core 入口：刪存檔、重指卡片路徑、刪剪輯配置、清下載暫存、刪單一素材影片。

為什麼要獨立一層（UI_TODO T1/T6/T8/T9/T10）：
- 刪除是唯一會讓資料消失的操作，四個入口（存檔頁、剪輯頁危險區域、「⋯」選單）若各自在
  UI 拼 `os.remove`／`shutil.rmtree`，路徑白名單與「什麼絕對不能刪」的口徑一定會漂。
- UI 紅線：`ui_nicegui/` 不准直接 I/O；存在性、路徑解析、刪除、索引清理全部下沉到這裡。
- 契約固定：能丟的錯誤一律 `CoreError(code, 人話)`；T10 的單檔刪除依 UI_TODO 要求改成
  「回 `{"ok": False, "error": 人話}` 而不丟例外」，避免 UI 用 try/except 吃掉真正原因。

硬邊界（本檔所有函式都遵守）：
- 只刪「明確點名」的單檔／單一存檔目錄，不用 `shutil.rmtree` 清下載目錄；
- 絕不刪玩家基目錄（`b30_datas/<username>`），只刪 `<username>/<save_id>` 這一層；
- 絕不碰任何存檔的 `output_video_dir`／`images/`／`temp_generated` 與
  `video_configs.json`／`b30_config*.json`（T10 的路徑護欄）；
- 不 import 任何 UI 框架（core 分層紅線）。
"""
from __future__ import annotations

import fnmatch
import os
import shutil

from core import paths, save_index, save_state, timeline_ops, video_cache
from core.contracts import CoreError

# 刪檔失敗時的共同後綴：Windows 上最常見的原因是檔案仍被播放器／剪輯軟體／檔案總管占用，
# 這句要直接顯示給使用者，不能只丟 OSError 的英文訊息。
_WINDOWS_HINT = "若是 Windows，常見原因是檔案仍被播放器、剪輯軟體或檔案總管占用，關掉後再試。"


# ---------------------------------------------------------------- 小工具


def _resolve(path) -> str:
    """存檔形狀的路徑（`b30_datas\\...` 相對）→ 實際 I/O 用的路徑；絕對路徑原樣回。"""
    return paths.resolve_data_path(str(path or "").strip())


def _real(path) -> str:
    return os.path.realpath(os.path.abspath(str(path)))


def _is_within(target, root) -> bool:
    """target 是否在 root 之下（含 root 本身不算；Windows 大小寫不敏感）。"""
    target_norm = os.path.normcase(_real(target))
    root_norm = os.path.normcase(_real(root))
    try:
        return (os.path.commonpath([target_norm, root_norm]) == root_norm
                and target_norm != root_norm)
    except ValueError:  # Windows 不同磁碟
        return False


def _stored_path(absolute_path) -> str:
    """把絕對路徑換回存檔慣例（`DATA_ROOT` 相對；與 `save_ops._archive_path` 同一口徑）。

    存檔裡的 `main_image`／`video` 都是相對 `DATA_ROOT` 的形式，直接寫絕對路徑會讓存檔
    換台機器就壞。落在資料根外（使用者自己挑的檔）才留絕對路徑。
    """
    absolute = os.path.normpath(os.path.abspath(str(absolute_path)))
    root = os.path.normpath(os.path.abspath(paths.data_root()))
    try:
        if os.path.commonpath([os.path.normcase(absolute), os.path.normcase(root)]) == \
                os.path.normcase(root):
            return os.path.normpath(os.path.relpath(absolute, root))
    except ValueError:  # 不同磁碟
        pass
    return absolute


def _remove_error(label, path, exc) -> str:
    return f"刪不掉【{label}】（{path}）：{exc}。{_WINDOWS_HINT}"


def _refresh_manifest(save_paths) -> list[str]:
    """刪／改檔後同步 `save_manifest.json`；失敗只回警告，不把已完成的操作說成失敗。"""
    try:
        save_state.refresh_manifest(save_paths)
        return []
    except Exception as exc:  # noqa: BLE001 - manifest 是推導快取，壞了不該吃掉真正的刪除結果
        return [f"存檔狀態（save_manifest.json）更新失敗，下次開頁會自動重建：{exc}"]


def _downloads_dir() -> str:
    """下載暫存目錄：真源是 `core.paths.DOWNLOADS_DIR`（settings_ops 只是 re-export）。

    延遲 import settings_ops：該模組會把下載器依賴（bilibili_api／httpx）一起拉進來，
    單純要清暫存的 CLI 不該為此付出匯入成本。
    """
    from core import settings_ops

    return paths.resolve_data_path(settings_ops.DOWNLOADS_DIR)


def _cache_index_file() -> str:
    """下載快取索引檔的絕對路徑（與 `settings_ops._video_cache_index_file` 同一個位置）。

    `core.video_cache.VIDEO_CACHE_INDEX_FILE` 是舊版的相對路徑，錨在應用根（舊版執行時
    cwd 就是應用根）；這裡獨立成函式，測試才能把它指到暫存目錄、不碰真實索引。
    """
    return paths.resolve_app_path(video_cache.VIDEO_CACHE_INDEX_FILE)


def _clear_video_cache_index() -> bool:
    """清空下載快取索引（內容格式仍是 `{clip_name: {...}}`，用既有的讀寫函式，不另造格式）。"""
    index_file = _cache_index_file()
    try:
        # 先用既有讀取函式吃掉壞檔／缺檔（語義與 video_cache 其他入口一致）：讀不到就當空索引
        video_cache.load_video_cache_index(index_file)
        os.makedirs(os.path.dirname(index_file) or ".", exist_ok=True)
        # 寫法沿用 video_cache.mark_video_cached 用的 core.paths.save_config（原子替換）
        paths.save_config(index_file, {})
        return True
    except Exception:  # noqa: BLE001 - 索引只是快取標記，清不掉不該中斷「檔案已刪」
        return False


def _save_dir_of(save_paths) -> str:
    meta = str((save_paths or {}).get("meta_file") or "").strip()
    return os.path.dirname(_resolve(meta)) if meta else ""


def _save_root_of(save_paths) -> str:
    """由 `save_paths` 反推存檔根（`<root>/<username>/<save_id>` 的上兩層）。"""
    save_dir = _save_dir_of(save_paths)
    if not save_dir:
        return ""
    return os.path.dirname(os.path.dirname(save_dir))


def _forbidden_dirs(save_paths) -> list[tuple[str, str]]:
    """T10 護欄：這些目錄底下的檔案一律不准用「刪除本地影片」刪掉。"""
    collected: list[tuple[str, str]] = []

    def add(path, label: str) -> None:
        text = str(path or "").strip()
        if text:
            collected.append((_real(_resolve(text)), label))

    save_paths = save_paths or {}
    add(save_paths.get("output_video_dir"), "存檔成品影片目錄")
    add(save_paths.get("image_dir"), "卡片圖目錄")
    collected.append((_real(paths.TEMP_GENERATED_DIR), "渲染暫存目錄"))

    save_dir = _save_dir_of(save_paths)
    if save_dir:
        # 舊流程有把 `videos/`／`images/`／`temp_generated/` 放在存檔目錄下的寫法，一併擋
        collected.append((_real(os.path.join(save_dir, "videos")), "存檔成品影片目錄"))
        collected.append((_real(os.path.join(save_dir, "images")), "卡片圖目錄"))
        collected.append((_real(os.path.join(save_dir, "temp_generated")), "渲染暫存目錄"))

    # 「任何一份存檔」的成品目錄：從同一批存檔根列出所有存檔（不看 cwd，root 由 save_paths 反推）
    root = _save_root_of(save_paths)
    if root and os.path.isdir(root):
        try:
            for entry in save_index.list_saves(root):
                add((entry.get("paths") or {}).get("output_video_dir"), "存檔成品影片目錄")
                add((entry.get("paths") or {}).get("image_dir"), "卡片圖目錄")
        except Exception:  # noqa: BLE001 - 列存檔失敗不該讓刪除護欄整個失效（本檔自己的目錄已涵蓋）
            pass

    seen = set()
    unique: list[tuple[str, str]] = []
    for target, label in collected:
        key = os.path.normcase(target)
        if key not in seen:
            seen.add(key)
            unique.append((target, label))
    return unique


def _config_name_forbidden(target: str) -> bool:
    """T10 護欄：設定檔／成績檔不是影片，不准用「刪除本地影片」刪。"""
    name = os.path.basename(target).lower()
    return name == "video_configs.json" or fnmatch.fnmatch(name, "b30_config*.json")


def _fail(path, error: str) -> dict:
    """T10 的固定失敗形狀（UI_TODO 要求不丟例外給 UI 吃）。"""
    return {"ok": False, "path": str(path or ""), "error": str(error or "")}


# ---------------------------------------------------------------- T1 刪除存檔


def delete_save(username, save_id, *, root=None) -> dict:
    """刪掉單一存檔目錄（`<root>/<username>/<save_id>`），回傳刪除結果。

    流程與 UI_TODO T1 對齊：`is_save_id` 驗形 → `save_index.entry_for` 驗存在 →
    `save_state.is_running` 擋生成中 → `shutil.rmtree` 刪單一存檔目錄 → 若
    `.last_save.json` 錨點指向它則清錨點。**不刪玩家基目錄**。

    錯誤碼：`invalid_save_id`／`save_not_found`／`save_running`／`delete_failed`。
    """
    root = root or paths.DEFAULT_SAVE_ROOT
    username = str(username or "").strip()
    save_id = str(save_id or "").strip()

    if not paths.is_save_id(save_id):
        raise CoreError(
            "invalid_save_id",
            f"存檔識別碼格式不對（收到 {save_id!r}）；正確格式是 YYYYmmdd_HHMMSS，"
            "例如 20261211_120000。",
        )
    # username 只能是單一目錄名：避免 `..`／路徑分隔字元把 rmtree 帶到存檔根之外
    if (not username or username in (".", "..") or os.path.basename(username) != username
            or os.sep in username or (os.altsep and os.altsep in username)):
        raise CoreError("save_not_found", f"找不到存檔（使用者名稱不合法）：{username!r}")

    entry = save_index.entry_for(username, save_id, root=root)
    if not entry:
        raise CoreError("save_not_found",
                        f"找不到存檔【{username} - {save_id}】（存檔根：{root}）。"
                        "可能已被刪除或從未建立。")

    save_paths = entry["paths"]
    if save_state.is_running(save_paths):
        raise CoreError("save_running",
                        f"存檔【{username} - {save_id}】正在生成中（卡片或影片產出尚未結束），"
                        "此時刪除會留下半套資料。請等生成結束（或先停止生成）后再刪除。")

    version_dir = paths.get_user_version_dir(username, save_id, root)
    base_dir = paths.get_user_base_dir(username, root)
    version_abs = os.path.abspath(version_dir)
    base_abs = os.path.abspath(base_dir)
    # 再確認一次「要刪的正是 <root>/<username>/<save_id>，不是上一層或下一層」
    if (os.path.dirname(version_abs) != base_abs
            or os.path.basename(version_abs) != save_id
            or os.path.dirname(base_abs) != os.path.abspath(root)):
        raise CoreError("delete_failed",
                        f"存檔目錄解析結果不在預期的存檔根底下，已中止刪除（避免誤刪）：{version_abs}")

    removed = False
    try:
        if os.path.isdir(version_abs):
            shutil.rmtree(version_abs)
            removed = True
    except OSError as exc:
        raise CoreError("delete_failed",
                        _remove_error("存檔目錄", version_abs, exc)) from exc

    last_save_cleared = False
    if removed:
        try:
            anchor = save_index.load_last_save(root)
        except Exception:  # noqa: BLE001 - 錨點壞掉不該讓已完成的刪除回滾
            anchor = {}
        if (str(anchor.get("username") or "") == username
                and str(anchor.get("save_id") or "") == save_id):
            last_save_cleared = bool(save_index.clear_last_save(root))

    result_paths = dict(save_paths)
    result_paths["save_dir"] = version_abs
    return {"username": username, "save_id": save_id, "removed": removed,
            "paths": result_paths, "last_save_cleared": last_save_cleared}


# ---------------------------------------------------------------- T6 重指成績圖路徑


def relink_main_image_paths(save_paths) -> dict:
    """把 `video_configs.json` 的 `main[].main_image` 按 v2 檔名規則重算並寫回。

    v2 卡片位置是 `<save>/images/background/<clip_id>.png`（真源 `card_jobs.card_image_path`），
    不是舊版的 `{id}_{order}.png`；這裡一律用 `card_jobs.card_image_path` 重算，缺圖用
    `paths.is_artifact_valid` 判並列進 `missing_files`（卡片還沒生成時路徑先指對，之後生成
    就能直接命中）。寫回走 `timeline_ops.save_video_config`（原子替換），最後
    `save_state.refresh_manifest` 同步存檔狀態。

    回傳 `{"updated": int, "skipped": int, "missing_files": list[str], "warnings": list[str]}`。
    """
    if not isinstance(save_paths, dict):
        raise CoreError("save_paths_invalid", "save_paths 應該是 get_data_paths 形狀的 dict。")
    config_path = str(save_paths.get("video_config") or "").strip()
    if not config_path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 video_configs.json）。")
    if not str(save_paths.get("image_dir") or "").strip():
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 image_dir）。")

    # card_jobs 會把繪圖依賴（Pillow 等）一起拉進來；延遲 import 讓單存檔的刪除路徑不必背它
    from core import card_jobs

    config_path = _resolve(config_path)
    config = dict(timeline_ops.load_video_config(config_path))

    updated = 0
    skipped = 0
    missing_files: list[str] = []
    warnings: list[str] = []

    for index, item in enumerate(config.get("main") or []):
        if not isinstance(item, dict):
            skipped += 1
            warnings.append(f"main 第 {index + 1} 段不是物件，略過不重指")
            continue
        clip_id = str(item.get("clip_id") or "").strip()
        if not clip_id:
            skipped += 1
            warnings.append(f"main 第 {index + 1} 段缺 clip_id，無法決定卡片檔名，略過")
            continue
        # 唯一真源：卡片檔名規則變了只要改 card_jobs，這裡不自己拼 `{id}_{order}.png`
        target = os.path.normpath(_resolve(card_jobs.card_image_path(save_paths, clip_id)))
        item["main_image"] = _stored_path(target)
        updated += 1
        if not paths.is_artifact_valid(target):
            missing_files.append(target)

    timeline_ops.save_video_config(config_path, config)
    warnings.extend(_refresh_manifest(save_paths))
    return {"updated": updated, "skipped": skipped,
            "missing_files": missing_files, "warnings": warnings}


# ---------------------------------------------------------------- 卡片後回填 main_image


def backfill_main_image_paths(save_paths) -> dict:
    """卡片生成後回填 `video_configs.json` 的 `main[].main_image`（不破壞既有有效路徑）。

    只處理「`main_image` 為空或指向不存在檔案，且對應卡片 PNG 已存在且非空」的項目；
    已有有效自訂圖片（含存檔內或資料根外的絕對路徑）一律保留。`video_configs.json`
    尚未建立時直接回空結果，**不會**建立新檔；沒有任何項目需要更新時也不寫檔。
    其他欄位（`full_image`／影片／文案／入出點等）原樣保留，寫回走
    `timeline_ops.save_video_config`（原子替換）。

    回傳 `{"updated": int, "skipped": int, "warnings": list[str]}`。
    """
    if not isinstance(save_paths, dict):
        raise CoreError("save_paths_invalid", "save_paths 應該是 get_data_paths 形狀的 dict。")
    config_path = str(save_paths.get("video_config") or "").strip()
    if not config_path or not str(save_paths.get("image_dir") or "").strip():
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 video_configs.json 或 image_dir）。")

    config_path = _resolve(config_path)
    if not os.path.isfile(config_path):
        return {"updated": 0, "skipped": 0, "warnings": []}

    from core import card_jobs

    config = dict(timeline_ops.load_video_config(config_path))
    updated = 0
    skipped = 0
    warnings: list[str] = []

    for index, item in enumerate(config.get("main") or []):
        if not isinstance(item, dict):
            skipped += 1
            continue
        clip_id = str(item.get("clip_id") or "").strip()
        if not clip_id:
            skipped += 1
            continue

        current_raw = str(item.get("main_image") or "").strip()
        if current_raw:
            current_abs = _resolve(current_raw)
            if paths.is_artifact_valid(current_abs):
                continue

        # 唯一真源：卡片檔名規則沿用 card_jobs.card_image_path，不自拼檔名
        target = os.path.normpath(_resolve(card_jobs.card_image_path(save_paths, clip_id)))
        if not paths.is_artifact_valid(target):
            continue
        stored = _stored_path(target)
        if stored != current_raw:
            item["main_image"] = stored
            updated += 1

    if updated:
        timeline_ops.save_video_config(config_path, config)
        warnings.extend(_refresh_manifest(save_paths))
    return {"updated": updated, "skipped": skipped, "warnings": warnings}


# ---------------------------------------------------------------- T8 刪除剪輯配置


def delete_video_config(save_paths) -> dict:
    """只刪 `video_configs.json` 單檔，不動 `b30_config*.json`／`images/`／`videos/`。

    選了「缺檔丟 CoreError」這一支（與 `timeline_ops.load_video_config` 同一個錯誤碼
    `video_config_missing`），UI 先以存在性禁用按鈕；真的按下時檔案已消失也能拿到同一句話。
    成功後 `refresh_manifest`；manifest 更新失敗只回 warning，不推翻「已刪除」事實。

    回傳 `{"deleted": bool, "path": str, "warnings": list[str]}`；失敗丟
    `save_paths_invalid`／`video_config_missing`／`delete_failed`。
    """
    if not isinstance(save_paths, dict):
        raise CoreError("save_paths_invalid", "save_paths 應該是 get_data_paths 形狀的 dict。")
    raw_path = str(save_paths.get("video_config") or "").strip()
    if not raw_path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 video_configs.json）。")

    target = _resolve(raw_path)
    if not os.path.isfile(target):
        raise CoreError("video_config_missing",
                        f"這份存檔沒有剪輯配置檔：{target}（可能已被刪除或從未生成）。")

    try:
        os.remove(target)
    except OSError as exc:
        raise CoreError("delete_failed",
                        _remove_error("剪輯配置", target, exc)) from exc

    warnings = _refresh_manifest(save_paths)
    return {"deleted": True, "path": target, "warnings": warnings}


# ---------------------------------------------------------------- T9 下載暫存


def inspect_downloads() -> dict:
    """掃描下載暫存目錄（唯讀，不刪任何東西）。

    只統計 `is_file()`，子目錄只計入 `skipped`（舊版對 subdir 直接 `os.remove` 會拋錯，
    v2 不重複那個缺陷）。回傳 `{"files": int, "bytes": int, "skipped": int, "path": str}`。
    """
    folder = _downloads_dir()
    files = 0
    total_bytes = 0
    skipped = 0
    if os.path.isdir(folder):
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    is_file = entry.is_file()
                except OSError:
                    is_file = False
                if not is_file:
                    skipped += 1
                    continue
                files += 1
                try:
                    total_bytes += int(entry.stat().st_size)
                except OSError:
                    continue
    return {"files": files, "bytes": total_bytes, "skipped": skipped, "path": folder}


def clear_downloads() -> dict:
    """清空下載暫存目錄裡的**檔案**（逐檔 `os.remove`，保留子目錄），並清空快取索引。

    刻意禁止 `shutil.rmtree`：那會連目錄結構一起刪；也絕不碰任何存檔的
    `output_video_dir`／`temp_generated`（只掃 `videos/downloads` 這一層）。
    單檔失敗不中斷，收進 `failed`（含檔名與人話原因）；成功刪除才累計 `bytes_freed`。
    最後用 `core.video_cache` 的既有讀取函式＋`core.paths.save_config` 把索引重寫成空物件
    （格式不變、不另造寫法）。

    回傳 `{"deleted": int, "failed": list[dict], "bytes_freed": int, "skipped": int,
    "skipped_names": list[str], "path": str, "index_cleared": bool}`。
    """
    folder = _downloads_dir()
    deleted = 0
    bytes_freed = 0
    failed: list[dict] = []
    skipped_names: list[str] = []

    candidates: list[tuple[str, str]] = []
    if os.path.isdir(folder):
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    is_file = entry.is_file()
                except OSError:
                    is_file = False
                if not is_file:
                    skipped_names.append(entry.name)
                else:
                    candidates.append((entry.path, entry.name))

    for file_path, name in candidates:
        try:
            size = os.path.getsize(file_path)
        except OSError:
            size = 0
        try:
            os.remove(file_path)
        except OSError as exc:
            failed.append({"name": name, "path": file_path,
                           "reason": _remove_error(name, file_path, exc)})
            continue
        deleted += 1
        bytes_freed += int(size)

    index_cleared = _clear_video_cache_index()
    if not index_cleared:
        failed.append({"name": os.path.basename(_cache_index_file()) or "video_cache_index.json",
                       "path": _cache_index_file(),
                       "reason": "下載快取索引（video_cache_index.json）清空失敗；"
                                 "檔案本身已刪除，但索引裡的舊 cache 標記可能還在。"})

    return {"deleted": deleted, "failed": failed, "bytes_freed": bytes_freed,
            "skipped": len(skipped_names), "skipped_names": skipped_names,
            "path": folder, "index_cleared": index_cleared}


# ---------------------------------------------------------------- T10 刪除單一素材影片


def delete_clip_video(save_paths, section, clip_id) -> dict:
    """刪掉某一段引用的本地影片檔（只刪這一個檔，**不清空** config 的 `video` 欄位）。

    刻意保留 `video` 欄位（與舊版一致）：重跑／重新配源時仍看得出「原本指到哪裡」，
    UI 改以 `list_clips` 的 `video_exists` 顯示「這段沒有指定影片來源」。

    護欄（依序）：
    1. 路徑解析後必須在 `DATA_ROOT` 內；
    2. 不得位於任何存檔的 `output_video_dir`／`images/`／`temp_generated`（存檔產物）；
    3. 不得是 `video_configs.json`／`b30_config*.json`；
    4. 必須是已存在的檔案（目錄不算）。
    只有全部通過才 `os.remove`。

    回傳 `{"ok": bool, "path": str, "error": str}`；失敗不丟例外（UI_TODO T10 的硬需求）。
    """
    config_path = str((save_paths or {}).get("video_config") or "").strip() if isinstance(save_paths, dict) else ""
    if not config_path:
        return _fail("", "存檔路徑不完整（缺 video_configs.json），無法定位要刪的影片。")

    try:
        config = timeline_ops.load_video_config(_resolve(config_path))
        index = timeline_ops.find_clip_index(config, section, clip_id)
        item = config[section][index]
    except CoreError as exc:
        return _fail("", str(exc))

    raw_video = str((item or {}).get("video") or "").strip()
    if not raw_video:
        return _fail("", "這一段沒有指定本地影片（video 欄位是空的），沒有東西可刪。")

    target = _real(_resolve(raw_video))
    data_root = _real(paths.data_root())
    if not _is_within(target, data_root):
        return _fail(target,
                     f"只允許刪除資料根（DATA_ROOT）內的影片檔：{target}。"
                     "這段指向資料根外的檔案，可能由使用者自行管理，請手動處理。")
    if _config_name_forbidden(target):
        return _fail(target, f"這不是影片檔（{os.path.basename(target)}），已拒絕刪除。")
    for forbidden_dir, label in _forbidden_dirs(save_paths):
        if _is_within(target, forbidden_dir):
            return _fail(target,
                         f"不允許刪除存檔產物（{label}）：{target}。"
                         "成品影片／卡片圖／渲染暫存由存檔管理，不能當素材刪掉。")
    if not os.path.isfile(target):
        return _fail(target, f"找不到影片檔（可能已被刪除，或指向的是一個目錄）：{target}")

    try:
        os.remove(target)
    except OSError as exc:
        return _fail(target, _remove_error("本地影片", target, exc))
    return {"ok": True, "path": target, "error": ""}


__all__ = [
    "delete_save",
    "relink_main_image_paths",
    "backfill_main_image_paths",
    "delete_video_config",
    "inspect_downloads",
    "clear_downloads",
    "delete_clip_video",
]
