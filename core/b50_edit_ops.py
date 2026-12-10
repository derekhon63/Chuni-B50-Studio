"""B50 成績編輯與 B50 版本切換的 core 層（③ 剪輯頁／存檔編輯的業務入口）。

為什麼要有這一層：UI 只准呼叫 core，不准自己 `open()`／`os.replace()` 寫存檔
（`tests/test_no_ui_imports.py` 與各頁的架構守門都在盯這件事）。B50 成績的「改一筆 →
重算 Rating → 校驗 → 原子寫回」與「換 B50 版本 → 重建主軌 → 搬編輯內容」兩條流程，
每一步都要跟既有存檔格式、既有口徑完全一致，散在 UI 或 CLI 各自拼一份的話，只要有一處
漏了校驗（例如重複 clip_id）就會把壞資料寫進 `b30_config.json`，而且事後沒有舊檔可退。

本模組的四個入口（UI 之後只認這四支）：

- `load_b50_records(save_paths)`：讀 `b30_config.json`（原樣回，不改寫）。
- `update_b50_record(save_paths, index, patch)`：改一筆並原子寫回。
- `list_versions_with_active(save_paths)`：可用 B50 版本 + 目前生效的是哪一版。
- `switch_b50_version(save_paths, target_version)`：把主軌換成目標版本快照重建的內容，
  保留使用者既有的編輯欄位／片頭片尾／自訂片段，並記下 `b50_version`。

口徑說明（都照現有程式，不另立一套）：

- 等級：`core.page_utils.lookup_song_fields`（國服按 id、日服／國際服按曲名）＋
  `apply_record_levels` 寫回 `level_cn`／`level_jp`／`level_int`。曲庫缺檔或查不到這首歌時
  退回存檔既有值，**不把非空值洗成 None**（與 `core.data_utils` 的存檔回填同一條規則）。
- Rating：`calculate_rating(score, 定數)`；定數按存檔區服取優先序（國服 CN→JP→INT、
  日服 JP→INT→CN、國際服 INT→JP→CN），與建檔時派生 `level` 的口徑一致。
- 版本切換搬移的欄位：`core.card_library._EDIT_FIELDS`（那支自己的註解說「成績本身與底圖
  路徑由新版本重建」，但欄位清單含 `main_image`／`video` —— 本模組照清單逐字搬，因為
  對位鍵 `(id, level_index)` 已保證是同一首歌、同一難度，影片檔名與卡片檔名都不變）。

寫入一律走 `core.paths.save_config`（臨時檔 + `os.replace`）：校驗不過就一個位元組都不寫，
寫到一半失敗也保住舊檔。
"""
from __future__ import annotations

import copy
import os
import shutil
import tempfile
from datetime import datetime

from core import card_library, paths, save_state, timeline_ops, version_picker
from core.contracts import CoreError, NotReady
from core.page_utils import (
    LEVEL_FIELDS,
    apply_record_levels,
    calculate_rating,
    lookup_song_fields,
    read_save_meta,
    record_levels,
)
from core.schema import SECTIONS, validate_b30_records

# `update_b50_record` 認得的欄位。舊版資料編輯器能改的欄位就是這幾個；不在表上一律擋，
# 免得 UI 打錯鍵名（例如 `fullchain`）時「看起來存了、其實沒改」。
_PATCH_FIELDS = (
    "score", "level_index", "level", "level_next", "clip_id",
    "full_combo", "full_chain", "play_count", "song_name",
)

# CHUNITHM 分數上限 1,010,000（理論值）；下限 0。
_SCORE_MIN, _SCORE_MAX = 0, 1_010_000
# B50 只收 EXPERT(2)／MASTER(3)／ULTIMA(4)，BASIC/ADVANCED 不進 B50。
_LEVEL_INDEXES = (2, 3, 4)

# 區服 → 定數優先序。與 `core.data_utils` 建檔時 `_level_order` 的口徑一致：
# 日服優先 JP、國際服優先 INT、國服優先 CN。
_REGION_LEVEL_ORDER = {
    "CN": ("CN", "JP", "INT"),
    "JP": ("JP", "INT", "CN"),
    "INT": ("INT", "JP", "CN"),
}

# 版本切換前的備份檔名（同目錄），格式照舊頁「時間戳備份」的習慣。
_BACKUP_PREFIX = "video_configs_backup_"


# --------------------------------------------------------------------- 共用


def _path_of(save_paths, key: str) -> str:
    return str((save_paths or {}).get(key) or "").strip()


def _require_paths(save_paths, *keys: str) -> None:
    if not isinstance(save_paths, dict):
        raise CoreError("save_paths_invalid",
                        "save_paths 應該是 get_data_paths 形狀的 dict。")
    for key in keys:
        if not _path_of(save_paths, key):
            raise CoreError("save_paths_invalid", f"存檔路徑不完整（缺 {key}）。")


def _absolute(path: str) -> str:
    """回傳絕對路徑（畫面顯示與檔案 I/O 共用）。

    存檔裡的 `b30_datas\\...`／`videos\\downloads\\...` 都是相對路徑，一律按存檔格式
    錨在 `paths.resolve_data_path` 解析出的資料根下，**不看 cwd**。
    """
    if not path:
        return ""
    return os.path.abspath(paths.resolve_data_path(path))


def _resolved_save_paths(save_paths) -> dict:
    """整份存檔路徑都錨到資料根的副本（給 manifest 這類衍生檔用，不會寫到 cwd）。"""
    if not isinstance(save_paths, dict):
        return save_paths
    resolved = {}
    for key, value in save_paths.items():
        resolved[key] = _absolute(value) if isinstance(value, str) else value
    return resolved


def _refresh_manifest(save_paths) -> None:
    """把改動反映到 `save_manifest.json`。

    資料已成功落盤，狀態檔失敗只留下告警（印 stdout 給 CLI 日誌看），不把一次成功的
    編輯回報成失敗；否則使用者會重做一次，反而多寫一次檔。
    """
    try:
        save_state.refresh_manifest(_resolved_save_paths(save_paths))
    except Exception as exc:  # noqa: BLE001 - 狀態檔是衍生資料，不該蓋掉已完成的寫入
        print(f"[B50EditOps] 存檔狀態刷新失敗（成績/剪輯配置已寫回）：{exc}")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _positive_float(value):
    """取正數定數；空值、字串、0／負數一律回 None（定數 0 代表沒有資料）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _region_of(save_paths) -> str:
    """存檔區服；讀不到 meta 時按建檔預設當國服（`create_save` 的 region 預設就是 CN）。"""
    meta = read_save_meta((save_paths or {}).get("meta_file")) or {}
    region = str(meta.get("region") or "").upper()
    return region if region in _REGION_LEVEL_ORDER else "CN"


# --------------------------------------------------------------------- 1. 讀成績


def load_b50_records(save_paths) -> list[dict]:
    """讀 `b30_config.json`（成績配置）原樣回傳。

    缺檔／壞檔／最外層不是陣列都是真錯誤（`CoreError`），因為後面每一支入口都建立在
    「這份存檔的成績清單可用」之上。這裡不做正規化：舊存檔的 `levels` 欄位、
    `None` 值等原樣留著，要改哪一筆由 `update_b50_record` 負責轉成新格式。
    """
    _require_paths(save_paths, "data_file")
    data_file = _absolute(str(save_paths["data_file"]))
    if not os.path.isfile(data_file):
        raise CoreError(
            "b50_missing",
            f"找不到成績配置檔：{data_file}。請先完成 ① 存檔（生成成績配置）。",
        )
    try:
        records = paths.load_config(data_file, use_cache=False)
    except (OSError, ValueError) as exc:
        raise CoreError(
            "b50_unreadable", f"成績配置檔讀不出來（{data_file}）：{exc}"
        ) from exc
    if not isinstance(records, list):
        raise CoreError(
            "b50_invalid",
            f"成績配置檔格式不對（{data_file}）：最外層應該是陣列，"
            f"讀到 {type(records).__name__}。",
        )
    return records


# --------------------------------------------------------------------- 2. 改一筆


def _record_index(records: list, index) -> int:
    """index 必須是整數且在範圍內；bool 不算整數（`True` 會被誤認成第 1 筆）。"""
    if isinstance(index, bool) or not isinstance(index, int):
        raise CoreError("index_out_of_range",
                        f"index 必須是整數（收到 {index!r}）。")
    if not (0 <= index < len(records)):
        if not records:
            raise CoreError("index_out_of_range", "這份存檔沒有成績記錄，沒有第 0 筆可改。")
        raise CoreError(
            "index_out_of_range",
            f"成績只有 {len(records)} 筆，index {index} 超界（可用範圍 0–{len(records) - 1}）。",
        )
    return index


def _validate_field(key: str, value):
    """單一欄位的型別／範圍校驗；回傳要寫進存檔的值。"""
    if key == "score":
        if isinstance(value, bool) or not isinstance(value, int):
            raise CoreError("score_invalid", f"分數必須是整數（收到 {value!r}）。")
        if not (_SCORE_MIN <= value <= _SCORE_MAX):
            raise CoreError(
                "score_out_of_range",
                f"分數必須介於 {_SCORE_MIN}–{_SCORE_MAX}（收到 {value}）。",
            )
        return value
    if key == "level_index":
        if isinstance(value, bool) or not isinstance(value, int) or value not in _LEVEL_INDEXES:
            allowed = "／".join(str(item) for item in _LEVEL_INDEXES)
            raise CoreError("level_index_invalid",
                            f"難度只接受 {allowed}（EXPERT／MASTER／ULTIMA），收到 {value!r}。")
        return value
    if key in ("level", "level_next"):
        if not _is_number(value):
            raise CoreError(f"{key}_invalid", f"{key} 必須是數字（收到 {value!r}）。")
        return value
    if key == "clip_id":
        if not isinstance(value, str) or not value.strip():
            raise CoreError("clip_id_invalid", f"clip_id 必須是非空字串（收到 {value!r}）。")
        return value.strip()
    if key in ("full_combo", "full_chain"):
        if value is not None and not isinstance(value, str):
            raise CoreError(f"{key}_invalid",
                            f"{key} 必須是字串或 null（收到 {value!r}）。")
        return value
    if key == "play_count":
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise CoreError("play_count_invalid",
                            f"play_count 必須是非負整數（收到 {value!r}）。")
        return value
    if key == "song_name":
        if not isinstance(value, str) or not value.strip():
            raise CoreError("song_name_invalid", f"song_name 必須是非空字串（收到 {value!r}）。")
        return value.strip()
    # 不該走到這裡：_clean_patch 已先擋掉未知鍵
    raise CoreError("patch_key_invalid", f"不認識的欄位：{key}")


def _clean_patch(patch) -> dict:
    if not isinstance(patch, dict):
        raise CoreError("patch_invalid",
                        f"patch 必須是 dict（收到 {type(patch).__name__}）。")
    unknown = [key for key in patch if key not in _PATCH_FIELDS]
    if unknown:
        raise CoreError(
            "patch_key_invalid",
            f"不認識的欄位：{'、'.join(sorted(unknown))}；可改欄位："
            f"{'、'.join(_PATCH_FIELDS)}。",
        )
    if not patch:
        raise CoreError("no_change", "patch 沒有給任何要改的欄位，這次不會有任何改變。")
    return {key: _validate_field(key, value) for key, value in patch.items()}


def _ensure_unique_clip_id(records: list, index: int) -> None:
    """同一份成績清單裡 clip_id 不許重複（它是卡片檔名與 manifest 的鍵）。"""
    record = records[index]
    clip_id = str((record or {}).get("clip_id") or "").strip()
    if not clip_id:
        return
    for other_index, other in enumerate(records):
        if other_index == index or not isinstance(other, dict):
            continue
        if str(other.get("clip_id") or "").strip() != clip_id:
            continue
        name = str(other.get("song_name") or "未命名").strip() or "未命名"
        raise CoreError(
            "duplicate_clip_id",
            f"clip_id【{clip_id}】已被第 {other_index + 1} 筆（{name}）使用，"
            "同一份成績裡的 clip_id 不能重複（卡片檔名與狀態鍵都靠它）。",
        )


def _levels_for(record: dict) -> dict:
    """依 `(id, level_index)` 由三服曲庫取定數；取不到就沿用存檔既有值。

    回傳 `{"CN": .., "JP": .., "INT": ..}`，直接可餵 `apply_record_levels`。
    曲庫索引取不到（還沒下載／壞檔）時 `load_song_indexes` 回 None，這裡就整組退回存檔值，
    讓「改個分數」不必先有曲庫也能用。
    """
    live: dict = {}
    indexes = version_picker.load_song_indexes()
    if isinstance(indexes, dict):
        _, live = lookup_song_fields(
            record.get("id"),
            str(record.get("song_name") or ""),
            record.get("level_index"),
            indexes,
        )
    stored = record_levels(record)
    merged = {}
    for server in LEVEL_FIELDS:
        value = live.get(server)
        merged[server] = value if value is not None else stored.get(server)
    return merged


def _recompute_levels_and_rating(record: dict, region: str, patch: dict,
                                 level_index_changed: bool) -> float:
    """把定數與 Rating 依目前難度重算，回傳新的 Rating（float）。

    - 三服定數寫回 `level_cn`／`level_jp`／`level_int`（`apply_record_levels`）。
    - Rating 的定數按存檔區服優先序取第一個正數；patch 明確給了 `level` 就用它
      （使用者手改定數＝宣告這首歌的實際定數）。
    - `level`／`level_next` 是模板顯示欄位：只有「這次換了難度」或「原本是空的」才跟著更新，
      避免改個 clip_id 就把使用者手動填的定數洗掉。
    """
    levels = _levels_for(record)
    apply_record_levels(record, levels)

    constant = None
    for server in _REGION_LEVEL_ORDER.get(region, _REGION_LEVEL_ORDER["CN"]):
        constant = _positive_float(levels.get(server))
        if constant is not None:
            break
    if "level" in patch:
        patched = _positive_float(patch.get("level"))
        if patched is not None:
            constant = patched

    score = _as_int(record.get("score")) or 0
    if score > 0 and constant is not None:
        rating = float(calculate_rating(score, constant))
    else:
        rating = 0.0
    record["rating"] = rating

    if constant is not None:
        if "level" not in patch and (level_index_changed or record.get("level") in (None, "")):
            record["level"] = constant
        if ("level_next" not in patch
                and (level_index_changed or record.get("level_next") in (None, ""))):
            record["level_next"] = constant
    return rating


def update_b50_record(save_paths, index: int, patch: dict) -> dict:
    """改 `b30_config.json` 裡的一筆成績並原子寫回。

    流程固定：讀檔 → 校驗 patch → 在記憶體改 → 重算定數／Rating → 檢查 clip_id 不重複 →
    跑 `validate_b30_records` → 全部過關才寫檔。任何一步失敗都不會寫出一個位元組
    （`paths.save_config` 是臨時檔 + `os.replace`，舊檔保持完整）。

    回傳：`{"ok": True, "record": <寫回後那一筆>, "affected_clip_ids": [...], "rating": float}`
    `affected_clip_ids` 是「這次受影響的 clip_id」：改了 clip_id 時是 `[舊, 新]`，
    沒改時只有一項（改後的值）。
    """
    records = load_b50_records(save_paths)
    index = _record_index(records, index)
    record = records[index]
    if not isinstance(record, dict):
        raise CoreError("b50_invalid", f"第 {index + 1} 筆成績不是物件，無法編輯。")

    cleaned = _clean_patch(patch)
    old_clip_id = str(record.get("clip_id") or "")
    level_index_changed = (
        "level_index" in cleaned and cleaned["level_index"] != record.get("level_index")
    )

    # 以下都只動記憶體；寫檔前任何例外都等於「沒發生過」
    record.update(cleaned)
    _ensure_unique_clip_id(records, index)
    rating = _recompute_levels_and_rating(
        record, _region_of(save_paths), cleaned, level_index_changed)

    errors = validate_b30_records(records)
    if errors:
        detail = "；".join(errors[:6]) + ("…" if len(errors) > 6 else "")
        raise CoreError("b30_invalid", f"改完之後成績資料不合法，已取消寫入：{detail}")

    data_file = _absolute(str(save_paths["data_file"]))
    try:
        paths.save_config(data_file, records)
    except OSError as exc:
        raise CoreError(
            "b50_write_failed",
            f"成績配置寫回失敗（{data_file}）：{exc}。舊檔保持完整。",
        ) from exc
    _refresh_manifest(save_paths)

    new_clip_id = str(record.get("clip_id") or "")
    affected = ([old_clip_id, new_clip_id] if new_clip_id != old_clip_id
                else [new_clip_id])
    return {"ok": True, "record": record, "affected_clip_ids": affected,
            "rating": float(rating)}


# --------------------------------------------------------------------- 3. 版本清單


def list_versions_with_active(save_paths) -> dict:
    """可切換的 B50 版本清單 + 目前生效的版本。

    版本清單完全由 `core.card_library.list_b50_versions` 決定（`current` 與 `v1`，
    檔案在不在是唯一判據），不在這裡另立規則。`active_version` 讀
    `video_configs.json` 的根鍵 `b50_version`；檔案不存在、壞掉或沒這個鍵都回空字串
    （「還沒切換過」是正常狀態，不該讓版本卡整張炸掉）。
    """
    _require_paths(save_paths, "video_config")
    config_path = _absolute(str(save_paths["video_config"]))
    save_dir = os.path.dirname(config_path)
    versions = card_library.list_b50_versions(save_dir) if save_dir else []

    active = ""
    if os.path.isfile(config_path):
        try:
            data = paths.load_config(config_path, use_cache=False)
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            active = str(data.get("b50_version") or "")
    return {"versions": versions, "active_version": active}


# --------------------------------------------------------------------- 4. 切換版本


def _backup_video_config(config_path: str) -> str:
    """把目前的 `video_configs.json` 複製成同目錄的時間戳備份，回備份路徑（沒有檔回空字串）。

    `shutil.copy2` 保留 mtime；同一秒連切兩次時加序號，**不覆蓋**既有備份（備份的第一原則
    是「不要把上一份備份弄掉」）。
    """
    config_path = _absolute(config_path)
    if not config_path or not os.path.isfile(config_path):
        return ""
    save_dir = os.path.dirname(config_path) or "."
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = os.path.join(save_dir, f"{_BACKUP_PREFIX}{stamp}.json")
    serial = 1
    while os.path.exists(backup):
        backup = os.path.join(save_dir, f"{_BACKUP_PREFIX}{stamp}_{serial}.json")
        serial += 1
    try:
        shutil.copy2(config_path, backup)
    except OSError as exc:
        raise CoreError("backup_failed",
                        f"備份目前剪輯配置失敗（{config_path}）：{exc}。"
                        "為避免覆蓋舊配置，本次切換已中止。") from exc
    return backup


def _load_existing_config(config_path: str) -> dict:
    """讀目前的剪輯配置；沒有檔回空 dict，壞檔照 `CoreError` 往上丟（不靜默丟掉片頭片尾）。"""
    config_path = _absolute(config_path)
    if not config_path or not os.path.isfile(config_path):
        return {}
    return dict(timeline_ops.load_video_config(config_path))


def _rebuild_main(save_paths, snapshot_path: str, version: str) -> dict:
    """用版本快照重建主軌，**只寫到臨時目錄**，正式 `video_configs.json` 不經過這裡。

    `build_video_config` 會自己寫一次輸出檔，所以必須把 `video_config` 指到臨時檔；
    指到正式檔就等於「還沒校驗就把使用者配置覆蓋掉」。
    """
    # 延遲 import：build 那條鏈會拉進 data_utils（pandas）與整條出圖依賴，
    # 本模組的讀寫入口不需要為它付 import 成本。
    from core.save_ops import build_video_config

    temp_dir = tempfile.mkdtemp(prefix="chugen_b50_")
    try:
        temp_paths = dict(save_paths)
        temp_paths["data_file"] = snapshot_path
        temp_paths["video_config"] = os.path.join(temp_dir, "video_configs.json")
        build_video_config(temp_paths)
        return dict(timeline_ops.load_video_config(temp_paths["video_config"]))
    except NotReady as exc:
        raise CoreError(
            "version_empty",
            f"版本【{version}】沒有可用的曲目資料：{exc}。正式剪輯配置未改動。",
        ) from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _clip_key(clip: dict) -> tuple:
    """對位鍵：`(id, level_index)`；型別不同（"1" vs 1）也視為同一首。"""
    song_id = clip.get("id")
    return ("" if song_id is None else str(song_id),
            _as_int(clip.get("level_index")))


def _is_standard_clip(clip: dict) -> bool:
    """標準 B50 片段（`Best_*`／`New_*`）才算「同一首歌的舊片段」；其餘走 extras。"""
    clip_id = str(clip.get("clip_id") or "")
    return clip_id.startswith("Best_") or clip_id.startswith("New_")


def _carry_edits(old_main: list, new_main: list) -> int:
    """把舊主軌的編輯欄位搬到新主軌（按 `(id, level_index)` 一對一對位），回搬了幾段。

    只從標準片段搬：`Other_*` 這類自訂片段本身會被當成 extras 接在後面，若又拿它當來源，
    同一份內容就會同時出現在新片段與 extras 兩處。
    """
    pool: dict = {}
    for clip in old_main:
        if _is_standard_clip(clip):
            pool.setdefault(_clip_key(clip), []).append(clip)

    carried = 0
    for clip in new_main:
        candidates = pool.get(_clip_key(clip))
        if not candidates:
            continue
        source = candidates.pop(0)
        for field in card_library._EDIT_FIELDS:
            if field in source:
                clip[field] = copy.deepcopy(source[field])
        carried += 1
    return carried


def _extras_of(old_main: list) -> list:
    """舊主軌裡的自訂／過渡片段（clip_id 不是 `Best_*`／`New_*`），原樣保留。"""
    extras = []
    for clip in old_main:
        if not isinstance(clip, dict) or _is_standard_clip(clip):
            continue
        extras.append(copy.deepcopy(clip))
    return extras


def _assemble_config(new_cfg: dict, old_cfg: dict, new_main: list,
                     extras: list, version: str) -> dict:
    """組出要寫回的整份配置：主軌重建、片頭片尾沿用舊配置、根鍵 `b50_version` 記版本。

    片頭／片尾**一律沿用舊配置**（那是使用者自己寫的內容，換 B50 版本不該清空）；舊存檔
    根本沒有剪輯配置時才用新重建的預設片頭片尾。
    """
    result: dict = {}
    # 根層若有自訂鍵（現有格式只有 intro/main/ending，但存檔是使用者的），先保留舊值
    for key, value in old_cfg.items():
        if key in SECTIONS or key == "b50_version":
            continue
        result[key] = copy.deepcopy(value)
    for key, value in new_cfg.items():
        if key in SECTIONS or key == "b50_version":
            continue
        result.setdefault(key, copy.deepcopy(value))

    if old_cfg:
        result["intro"] = copy.deepcopy(old_cfg.get("intro") or [])
        result["ending"] = copy.deepcopy(old_cfg.get("ending") or [])
    else:
        result["intro"] = copy.deepcopy(new_cfg.get("intro") or [])
        result["ending"] = copy.deepcopy(new_cfg.get("ending") or [])

    result["main"] = list(new_main) + list(extras)
    result["b50_version"] = version
    return result


def switch_b50_version(save_paths, target_version: str) -> dict:
    """把主軌切換成 `target_version` 快照重建的內容，並搬移既有編輯。

    固定步驟（任何一步失敗都在正式檔寫入之前中止，`video_configs.json` 保持原樣）：

    a. 先備份目前的 `video_configs.json` 成 `video_configs_backup_<時間戳>.json`；
    b. 以快照為 `data_file`、臨時檔為 `video_config` 呼叫 `build_video_config` 重建主軌
       （**不會**覆寫正式檔），再用 `load_video_config` 讀回；
    c. 新主軌是空的 → `CoreError`，正式檔不動；
    d. 舊配置與新主軌按 `(id, level_index)` 對位，把 `card_library._EDIT_FIELDS` 搬過去；
    e. 舊配置裡非 `Best_*`／`New_*` 的片段（自訂／過渡）接在主軌後面；
    f. 根鍵寫入 `b50_version = target_version`；
    g. `timeline_ops.save_video_config` 原子落盤（全部算完才寫一次）＋ 刷新 manifest。

    回傳：`{"ok", "main_count", "carried", "extras", "backup", "b50_version"}`
    `main_count` 是**重建出來的主軌段數**（不含 extras）；寫回後的 main 段總長度是
    `main_count + extras`。
    """
    _require_paths(save_paths, "video_config", "data_file", "image_dir")
    config_path = _absolute(str(save_paths["video_config"]))
    save_dir = os.path.dirname(config_path)
    version = str(target_version or "").strip()
    if not version:
        raise CoreError("version_not_found",
                        "沒有指定要切換到哪個 B50 版本（版本代號是空的）。")

    # a. 先備份（就算是後面才發現版本不存在，備份本身無害，且保證不會弄丟舊配置）
    backup = _backup_video_config(config_path)

    # b. 找快照並在臨時目錄重建
    versions = card_library.list_b50_versions(save_dir) if save_dir else []
    picked = next(
        (item for item in versions if str(item.get("version")) == version), None)
    snapshot_path = _absolute(str((picked or {}).get("path") or ""))
    if not picked or not snapshot_path or not os.path.isfile(snapshot_path):
        available = "／".join(str(item.get("version")) for item in versions) or "（沒有可切換的版本）"
        raise CoreError(
            "version_not_found",
            f"存檔裡沒有 B50 版本【{version}】（可用：{available}）。",
        )
    old_cfg = _load_existing_config(config_path)
    new_cfg = _rebuild_main(save_paths, snapshot_path, version)

    # c. 新主軌為空 → 不寫正式檔
    new_main = [clip for clip in (new_cfg.get("main") or []) if isinstance(clip, dict)]
    if not new_main:
        raise CoreError(
            "version_empty",
            f"版本【{version}】重建後主軌是空的（快照裡沒有可用曲目）。"
            "正式剪輯配置未改動。",
        )

    # d. 搬編輯欄位 / e. 收自訂片段
    old_main = [clip for clip in (old_cfg.get("main") or []) if isinstance(clip, dict)]
    carried = _carry_edits(old_main, new_main)
    extras = _extras_of(old_main)

    # f. 組整份配置並寫入
    result = _assemble_config(new_cfg, old_cfg, new_main, extras, version)
    timeline_ops.save_video_config(config_path, result)

    # g. 狀態檔收尾
    _refresh_manifest(save_paths)

    return {
        "ok": True,
        "main_count": len(new_main),
        "carried": carried,
        "extras": len(extras),
        "backup": _absolute(backup),
        "b50_version": version,
    }


__all__ = [
    "load_b50_records",
    "update_b50_record",
    "list_versions_with_active",
    "switch_b50_version",
]
