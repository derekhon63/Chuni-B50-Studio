"""存檔 JSON 的資料契約：唯一真源（TypedDict）。

規則（2026-12-09 定）：
1. core／cli／app_ui 的對外入口一律收／回這裡的型別，禁止散裝 dict 直接傳。
2. 讀檔後、寫檔前跑 `validate_*()`；結構錯就 `CoreError("..._invalid", 人話)`，不要讓錯誤
   漂到下游才炸（時間軸、渲染、UI 三層都會踩到同一份壞資料）。
3. **JSON 原檔格式不變**。這些型別只把既有格式寫死，不做遷移、不改鍵名。

欄位來源：`b30_datas/player/20261208_193404/`（2026-12-08 真實存檔）逐鍵核對；
`total=False` 的型別代表「欄位可缺，缺時由 core 給預設」，不是可亂塞。
"""
from __future__ import annotations

from typing import TypedDict

from core.contracts import CoreError

SECTIONS = ("intro", "main", "ending")
MANIFEST_SCHEMA = 1
SAVE_META_SCHEMA = 1


# --------------------------------------------------------------------- 成績記錄
class B30Record(TypedDict, total=False):
    """`b30_config.json`／`b30_raw.json` 的單筆成績（直接來自取數層）。"""

    clip_id: str
    id: int | str
    song_name: str
    artist: str
    score: int
    rating: float
    level_index: int
    full_combo: str | None
    full_chain: str | None
    play_count: int
    level_cn: float | None
    level_jp: float | None
    level_int: float | None
    level: float | None
    level_next: float | None


# --------------------------------------------------------------------- 時間軸
class TextSegment(TypedDict, total=False):
    """V2 評論軌的文字分段（秒為單位，整數）。"""

    start: int
    end: int
    text: str


class OverlayImage(TypedDict, total=False):
    """貼圖圖層；x/y 是 0–1 的比例座標，scale 相對畫布寬。"""

    id: str
    path: str
    x: float
    y: float
    scale: float
    opacity: float


class OpEdClip(TypedDict, total=False):
    """`video_configs.json` 的 intro／ending 段（片頭／片尾一頁）。"""

    id: str
    duration: int
    text: str
    bg_page: bool
    no_overlay: bool
    no_sound: bool
    full_image: str
    overlay_images: list[OverlayImage]
    text_segments: list[TextSegment]
    oped_template: dict | None


class MainClip(TypedDict, total=False):
    """`video_configs.json` 的 main 段（一首曲目／一段過渡）。"""

    id: int | str
    clip_id: str
    is_other_card: bool
    is_transition: bool
    song_name: str
    artist: str
    level_cn: float | None
    level_jp: float | None
    level_int: float | None
    level: float | None
    level_next: float | None
    level_index: int
    score: int
    rating: float
    full_combo: str | None
    full_chain: str | None
    play_count: int
    main_image: str
    full_image: str
    video: str
    duration: int
    start: float
    end: float
    text: str
    text_segments: list[TextSegment]
    overlay_images: list[OverlayImage]


class VideoConfig(TypedDict, total=True):
    """`video_configs.json` 根節點；三個鍵必須存在（缺的由 ensure_oped_sections 補）。"""

    intro: list[OpEdClip]
    main: list[MainClip]
    ending: list[OpEdClip]


# --------------------------------------------------------------------- 存檔事實
class SaveMeta(TypedDict, total=False):
    """`save_meta.json`（sidecar：來源／區域）。"""

    schema: int
    server: str
    region: str
    region_source: str
    created: str


class ManifestCards(TypedDict, total=False):
    count: int
    stale: int
    total: int


class ManifestVideos(TypedDict, total=False):
    count: int
    total: int


class ManifestArtifacts(TypedDict, total=False):
    cards: ManifestCards
    videos: ManifestVideos
    edit: str
    export: str
    versions: list[str]
    theme: str


class SongStatus(TypedDict, total=False):
    """`save_manifest.json` 的 `songs[clip_id]` 逐首狀態。"""

    card: str
    video: str
    video_label: str
    card_at: str
    video_at: str
    card_reason: str
    reason: str


class RunInfo(TypedDict, total=False):
    """`save_manifest.json` 的 `run` 欄位：長任務進度（UI 只讀檔案）。"""

    kind: str
    total: int
    done: int
    started: str
    updated: str
    message: str
    summary: dict


class SaveManifest(TypedDict, total=False):
    """`save_manifest.json` 根節點（schema=1）。"""

    schema: int
    stage: str
    updated: str
    sources: dict[str, float | str]
    artifacts: ManifestArtifacts
    songs: dict[str, SongStatus]
    run: RunInfo
    details: list[str]


# --------------------------------------------------------------------- 樣式
class StyleEntry(TypedDict, total=False):
    font: str
    size: int
    color: list[int]
    stroke: dict


class LayoutEntry(TypedDict, total=False):
    width: int
    height: int
    padding: list[int]
    lineSpacing: int
    AlignConfig: dict
    autoHeight: bool


class Customization(TypedDict, total=False):
    """`customization.json`：主題、底圖亮度、圖層座標、字體／版面。

    只列 ③ 剪輯與 ② 準備會讀的鍵；樣式編輯器（P5）會寫更多鍵，那些鍵不在此型別約束內
    （total=False），但 `validate_customization` 會擋「根節點不是物件」與已知鍵型別錯。
    """

    themes: str
    darkness: float
    position: dict
    styleConfig: dict[str, StyleEntry]
    layoutConfig: dict[str, LayoutEntry]
    size: list[int]
    color: list[int]
    maxWidth: int
    align: str
    capabilities: dict


# --------------------------------------------------------------------- 版本選擇
class VersionState(TypedDict, total=False):
    """版本選擇器的顯式狀態（舊版存在 session_state，現在由呼叫端傳）。"""

    version_ref: str
    version_cmp1: str
    version_cmp2: str
    _version_ref_sync_token: str


class SavePaths(TypedDict, total=True):
    """`core.paths.get_data_paths()` 的回傳（鍵名沿用舊版）。"""

    raw_file: str
    data_file: str
    meta_file: str
    config_yt: str
    config_bi: str
    custom_style: str
    video_config: str
    old_video_config: str
    exported_b30_search_config: str
    image_dir: str
    output_video_dir: str


# --------------------------------------------------------------------- 驗證
def _as_list_errors(section: str, items, errors: list[str]) -> None:
    if not isinstance(items, list):
        errors.append(f"{section} 應該是陣列（讀到 {type(items).__name__}）")


def validate_b30_records(records) -> list[str]:
    errors: list[str] = []
    if not isinstance(records, list):
        return [f"成績應該是陣列（讀到 {type(records).__name__}）"]
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append(f"第 {i} 筆成績不是物件")
            continue
        if not str(rec.get("song_name") or "").strip():
            errors.append(f"第 {i} 筆成績缺 song_name")
        if not isinstance(rec.get("level_index", 0), int):
            errors.append(f"第 {i} 筆成績 level_index 不是整數")
    return errors


def validate_video_config(config) -> list[str]:
    errors: list[str] = []
    if not isinstance(config, dict):
        return [f"video_configs 根節點不是物件（讀到 {type(config).__name__}）"]
    for section in SECTIONS:
        items = config.get(section)
        if items is None:
            errors.append(f"缺 {section} 段")
            continue
        if not isinstance(items, list):
            errors.append(f"{section} 應該是陣列（讀到 {type(items).__name__}）")
            continue
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"{section}[{i}] 不是物件")
                continue
            if section == "main":
                for key in ("duration",):
                    if not isinstance(item.get(key, 0), (int, float)):
                        errors.append(f"main[{i}].{key} 不是數字")
                if "start" in item and not isinstance(item["start"], (int, float)):
                    errors.append(f"main[{i}].start 不是數字")
                if "end" in item and not isinstance(item["end"], (int, float)):
                    errors.append(f"main[{i}].end 不是數字")
            else:
                if not isinstance(item.get("duration", 0), (int, float)):
                    errors.append(f"{section}[{i}].duration 不是數字")
                if not isinstance(item.get("id", ""), str):
                    errors.append(f"{section}[{i}].id 不是字串")
            segs = item.get("text_segments")
            if segs is not None and not isinstance(segs, list):
                errors.append(f"{section}[{i}].text_segments 不是陣列")
            overlays = item.get("overlay_images")
            if overlays is not None and not isinstance(overlays, list):
                errors.append(f"{section}[{i}].overlay_images 不是陣列")
    return errors


def validate_save_meta(meta) -> list[str]:
    if not isinstance(meta, dict):
        return [f"save_meta 根節點不是物件（讀到 {type(meta).__name__}）"]
    errors: list[str] = []
    if "schema" in meta and meta["schema"] != SAVE_META_SCHEMA:
        errors.append(f"save_meta.schema 應為 {SAVE_META_SCHEMA}（讀到 {meta['schema']!r}）")
    for key in ("server", "region", "region_source", "created"):
        if key in meta and not isinstance(meta[key], str):
            errors.append(f"save_meta.{key} 不是字串")
    return errors


def validate_manifest(manifest) -> list[str]:
    if not isinstance(manifest, dict):
        return [f"manifest 根節點不是物件（讀到 {type(manifest).__name__}）"]
    errors: list[str] = []
    if "schema" in manifest and manifest["schema"] != MANIFEST_SCHEMA:
        errors.append(f"manifest.schema 應為 {MANIFEST_SCHEMA}（讀到 {manifest['schema']!r}）")
    for key in ("sources", "songs", "artifacts"):
        if key in manifest and not isinstance(manifest[key], dict):
            errors.append(f"manifest.{key} 不是物件")
    run = manifest.get("run")
    if run is not None and not isinstance(run, dict):
        errors.append("manifest.run 不是物件")
    return errors


def validate_customization(cfg) -> list[str]:
    if not isinstance(cfg, dict):
        return [f"customization 根節點不是物件（讀到 {type(cfg).__name__}）"]
    errors: list[str] = []
    if "themes" in cfg and not isinstance(cfg["themes"], str):
        errors.append("themes 不是字串")
    if "darkness" in cfg and not isinstance(cfg["darkness"], (int, float)):
        errors.append("darkness 不是數字")
    for key in ("position", "styleConfig", "layoutConfig", "capabilities"):
        if key in cfg and not isinstance(cfg[key], dict):
            errors.append(f"{key} 不是物件")
    return errors


# --------------------------------------------------------------------- 入口
def parse_video_config(config) -> VideoConfig:
    """時間軸資料入口：結構錯就拋 CoreError，不讓壞資料往下游漂。"""
    errors = validate_video_config(config)
    if errors:
        detail = "；".join(errors[:6]) + ("…" if len(errors) > 6 else "")
        raise CoreError("video_config_invalid", f"時間軸資料格式不對：{detail}")
    return config  # type: ignore[return-value]


def parse_manifest(manifest) -> SaveManifest:
    errors = validate_manifest(manifest)
    if errors:
        raise CoreError("manifest_invalid", "存檔狀態檔格式不對：" + "；".join(errors[:6]))
    return manifest  # type: ignore[return-value]


__all__ = [
    "SECTIONS",
    "MANIFEST_SCHEMA",
    "SAVE_META_SCHEMA",
    "B30Record",
    "TextSegment",
    "OverlayImage",
    "OpEdClip",
    "MainClip",
    "VideoConfig",
    "SaveMeta",
    "ManifestCards",
    "ManifestVideos",
    "ManifestArtifacts",
    "SongStatus",
    "RunInfo",
    "SaveManifest",
    "StyleEntry",
    "LayoutEntry",
    "Customization",
    "VersionState",
    "SavePaths",
    "validate_b30_records",
    "validate_video_config",
    "validate_save_meta",
    "validate_manifest",
    "validate_customization",
    "parse_video_config",
    "parse_manifest",
]
