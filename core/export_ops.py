"""④ 匯出：烘焙底圖 → 逐段渲染 → 拼接成片的編排層（cli 與 UI 共用；不碰 UI、不寫 session）。

由舊 `st_pages/6_Compostie_Videos.py` 的業務部分搬入，頁面只留控件與提示：

1. 烘焙：`core.image_utils.render_all_images`（按內容指紋跳過沒變的圖，並把 `full_image`
   路徑寫回 `video_configs.json`）。
2. 逐段渲染：`core.render_cpu.render_all_video_clips`（淡變烘在片段內，`mode="bake"`）。
   2026-12-09 起 `core/render_gpu/` 整包移除，GPU 合成路徑不存在了，這裡只剩這一條。
3. 拼接成片：`core.render_cpu.combine_full_video_direct`（渲染指紋清單 → concat 流拷貝）。

進度一律寫 `save_manifest.json` 的 `run` 欄位（`begin_run`／`update_run`／`end_run`），UI 只讀檔；
`on_progress(step, done, total, message)` 只是給 cli 印日誌的可選回呼，壞掉不影響產出。

失敗語義：前置資料不足（沒有 `video_configs.json`、沒有 main 段、準備頁正在跑）→ `NotReady`／
`CoreError`；逐段／逐圖的失敗一律回在回傳值的 `failed`／`failed_items` 裡，不吞掉。
"""
from __future__ import annotations

import os
from typing import Callable, Optional, Sequence

from core import paths as core_paths
from core import preview, save_state
from core.contracts import CoreError, NotReady
# 編碼器總表只有一份（`core.variables`）：`VIDEO_ENCODER` 要填的 `brand` 從這裡查，
# 不在本檔另抄一張「codec → 品牌」的表。`core.variables` 只 import os，沒有額外重量。
from core.variables import ENCODER_BY_CODEC

# 進度寫進 manifest 的 kind：與 prepare_ops 一樣用「步驟名」而不是「頁碼」，
# derive／UI 看到 run.kind 就知道現在在哪一頁跑。
RENDER_KIND = "export"

# GPU 渲染路徑已於 2026-12-09 隨 `core/render_gpu/` 整包移除：`plan()` 不再回任何 GPU 欄位
# （`gpu_available`／`gpu_reason`／`gpu_backend` 已無消費者——app_ui 沒有讀、cli 只是原樣印出
# plan 的鍵值），留一個恆為 False 的佔位欄位只會讓下一個人以為還有探測。

# save_paths 裡「是路徑」的鍵（core.paths.get_data_paths 的完整回傳，+ schema.SavePaths）。
# 只解析這幾個，避免把以後新增的非路徑欄位（例如 username）誤當路徑。
_PATH_KEYS = (
    "raw_file", "data_file", "meta_file", "config_yt", "config_bi", "custom_style",
    "video_config", "old_video_config", "exported_b30_search_config", "image_dir",
    "output_video_dir",
)

ProgressCb = Callable[[str, int, int, str], None]


# ============================================================================
# 小工具：路徑、身分、回呼
# ============================================================================


def _resolved(save_paths: dict) -> dict:
    """把 save_paths 裡的路徑正規化成絕對路徑（錨在 `core.paths.DATA_ROOT`）。

    core 不准依賴 cwd：舊存檔存的是 `b30_datas/<user>/<id>/...` 這種相對路徑，舊版靠
    「進場 chdir 到資料根」成立。這裡在入口一次解析完，後面所有函式（含 save_state 的
    manifest 讀寫）都只碰絕對路徑，呼叫端不必先 chdir。
    """
    paths = dict(save_paths or {})
    for key in _PATH_KEYS:
        value = paths.get(key)
        if isinstance(value, str) and value:
            paths[key] = core_paths.resolve_data_path(value)
    return paths


def _save_dir(paths: dict) -> str:
    """存檔目錄（所有產物都在它底下）。meta_file 缺了就從 output_video_dir 反推。"""
    meta_file = str(paths.get("meta_file") or "")
    if meta_file:
        return os.path.dirname(meta_file)
    return os.path.dirname(str(paths.get("output_video_dir") or ""))


def _username(paths: dict) -> str:
    """成片檔名固定是 `{username}_Best50.mp4`：username 就是存檔目錄的上一層（b30_datas/<user>）。"""
    save_dir = _save_dir(paths)
    return os.path.basename(os.path.dirname(save_dir)) or "player"


def _notify(on_progress: Optional[ProgressCb], step: str, done: int, total: int, message: str) -> None:
    """呼叫 cli 的進度回呼；回呼自己的例外不能影響產出。"""
    if on_progress is None:
        return
    try:
        on_progress(str(step), int(done or 0), int(total or 0), str(message or ""))
    except Exception as exc:  # noqa: BLE001 - 回呼壞掉是呼叫端的事，不該炸渲染
        print(f"[export_ops] on_progress 失敗（不影響產出）：{exc}")


def _update_run(paths: dict, *, done: Optional[int] = None, total: Optional[int] = None,
                message: Optional[str] = None) -> None:
    """寫一份 run 進度；manifest 寫不進去只警告（進度不該擋住產出）。"""
    fields = {}
    if done is not None:
        fields["done"] = int(done)
    if total is not None:
        fields["total"] = int(total)
    if message is not None:
        fields["message"] = str(message)[:200]
    try:
        save_state.update_run(paths, **fields)
    except Exception as exc:  # noqa: BLE001
        print(f"[export_ops] 進度寫入 manifest 失敗（不影響產出）：{exc}")


def _derive_state(paths: dict, username: str) -> dict:
    """跑 `save_state.derive`，但把「素材目錄／下載快取索引」顯式錨到資料根。

    `derive` 的預設值（`videos/downloads`、`./cache/video_cache_index.json`）是相對路徑，
    舊版靠「進場 chdir 到資料根」成立；core 不准依賴 cwd，所以在這裡解析成絕對路徑再傳進去，
    否則在 APP_ROOT 底下跑的 CLI／UI 會把「素材已下載」誤判成「缺 49 首」。
    """
    from core.video_cache import VIDEO_CACHE_INDEX_FILE, load_video_cache_index

    downloads_dir, cache_index = None, None
    try:
        downloads_dir = core_paths.resolve_data_path(core_paths.DOWNLOADS_DIR)
        cache_index = load_video_cache_index(
            core_paths.resolve_data_path(VIDEO_CACHE_INDEX_FILE))
    except Exception as exc:  # noqa: BLE001 - 索引讀不到只是少一份判據，derive 自己會退讓
        print(f"[export_ops] 素材索引解析失敗（stage 判定可能偏保守）：{exc}")
    return save_state.derive(paths, username=username, downloads_dir=downloads_dir,
                             cache_index=cache_index)


def _refresh(paths: dict, username: str) -> None:
    """把推導結果收斂進 manifest（階段／artifacts／還缺什麼）；失敗只警告。"""
    try:
        state = _derive_state(paths, username)
        save_state.refresh_manifest(paths, username=username, state=state, write=True)
    except Exception as exc:  # noqa: BLE001 - 收尾同步不是產出的一部分
        print(f"[export_ops] manifest 同步失敗（不影響本次產物）：{exc}")


def _clean_failures(messages, limit: int = 8) -> list:
    """把 on_warning 的 error 訊息收成可讀的失敗清單（去重、去裸 traceback、截長）。"""
    failures, seen = [], set()
    for raw in messages or []:
        text = str(raw or "").strip()
        if not text or text.startswith("Traceback"):
            continue
        head = text.splitlines()[0][:200]
        if head in seen:
            continue
        seen.add(head)
        failures.append(text if len(text) <= 600 else text[:600] + "…")
    return failures[:limit]


# ============================================================================
# 渲染參數：讀 global_config、探測編碼器、判斷 GPU 路
# ============================================================================


def _render_params() -> tuple[dict, dict]:
    """從 `global_config.yaml` 取本次渲染參數（與舊頁 6 同一組鍵、同一組預設值）。

    `VIDEO_ENCODER` 是「使用者點名編碼器」的唯一入口：

    - strip 後非空、且落在 `core.settings_ops.allowed_encoders()`（唯一真源是
      `core.variables` 的總表）之內 → 視為指定，`encoder_param` 必須**同時**帶
      `hwaccel=True` 與 `codec`：`core.ffmpeg.resolve_encoder` 的判據是
      `if encoder_param.get('hwaccel') and encoder_param.get('codec'):`，只塞 codec
      不會生效（會退回自動實探）。`brand` 照 `ENCODER_BY_CODEC` 填；軟編
      （libx264／libx265）也在表裡，同樣走這支，`brand` 給 `None`。
    - 空字串／不認識的名字 → 自動：`hwaccel=False`、`brand=None`、**不設 codec**，
      交給 `detect_hw_encoder()` 依 `HW_ENCODERS` 的優先序實探，指紋記的與實際用的是
      同一個值。

    `settings_ops` 在函式內延遲 import：`core.settings_ops` → `core.fetch_settings` →
    `core.crawler` 這條鏈會背下載器與網路套件，而匯出（含 CLI）只需要一份編碼器名單；
    順便也讓「日後 settings_ops 反向 import export_ops」不會變成循環 import。
    """
    from core import settings_ops  # 延遲 import：避免把抓取／下載器那條鏈拉進渲染路徑

    config = core_paths.read_global_config() or {}
    resolution = config.get("VIDEO_RES") or (1920, 1080)
    try:
        values = list(resolution)
        resolution = (int(values[0]), int(values[1]))
    except (TypeError, ValueError, IndexError):
        resolution = (1920, 1080)
    encoder_param = {
        "hwaccel": False,
        "brand": None,
        "bitrate": int(config.get("VIDEO_BITRATE") or 5000),
        "resolution": resolution,
    }
    # 音訊響度均衡（2-pass EBU R128）：渲染器只認 encoder_param["loudnorm"]，
    # 不自己讀 global_config；這裡把四個鍵一次放進去，渲染與指紋用同一份值。
    audio = settings_ops.read_audio_settings()
    encoder_param["loudnorm"] = {
        "enabled": bool(audio.get("enabled", True)),
        "target_i": float(audio.get("target_i", -14.0)),
        "target_tp": float(audio.get("target_tp", -1.5)),
        "target_lra": float(audio.get("target_lra", 11.0)),
    }
    encoder = str(config.get("VIDEO_ENCODER") or "").strip()
    if encoder and encoder in settings_ops.allowed_encoders():
        encoder_param["hwaccel"] = True
        encoder_param["codec"] = encoder
        encoder_param["brand"] = ENCODER_BY_CODEC.get(encoder, {}).get("brand") or None
    trans_param = {
        "enabled": bool(config.get("VIDEO_TRANS_ENABLE", True)),
        "duration": float(config.get("VIDEO_TRANS_TIME") or 0),
    }
    return encoder_param, trans_param


# ============================================================================
# 讀剪輯配置、列出有序片段、算「哪些要渲」
# ============================================================================


def _load_video_config(paths: dict) -> dict:
    """讀 `video_configs.json`；缺檔／沒有 main 段都是 NotReady（前置資料不足）。"""
    from core import timeline_ops

    path = str(paths.get("video_config") or "")
    if not path or not os.path.isfile(path):
        raise NotReady("這份存檔還沒有剪輯配置（video_configs.json）",
                       hint="先完成 ③ 剪輯（生成 Best50 時間軸）再匯出")
    video_config = timeline_ops.load_video_config(path)
    if not video_config.get("main"):
        raise NotReady("剪輯配置裡沒有任何 main 段（曲目片段）",
                       hint="回 ③ 剪輯補上曲目片段再匯出")
    return video_config


def _ordered_clips(video_config: dict) -> list:
    """把三段攤平成渲染順序（intro → main → ending），並算出與渲染器一致的檔名。

    檔名規則是渲染器定的：`{在清單裡的位置}_{config['id']}.mp4`。位置不是 id、也不是
    段內索引，所以這裡的走訪順序必須與 `render_all_video_clips` 完全相同。
    """
    ordered = []
    for section in ("intro", "main", "ending"):
        for config in video_config.get(section) or []:
            if not isinstance(config, dict):
                continue
            ordered.append({
                "prefix": len(ordered),
                "name": f"{len(ordered)}_{config.get('id')}.mp4",
                "section": section,
                "config": config,
                "duration": float(config.get("duration", 0) or 0),
            })
    return ordered


def _positions_for(configs, ordered: list) -> list:
    """把「待渲配置物件」對回有序位置。

    `check_rendered_clips_multithreaded` 只回配置 dict、不帶名字（它不知道自己在整條清單的
    第幾位），所以還要反查。先按物件身分比（json 讀出來的每段都是獨立物件），對不上再退
    equality（呼叫端手工組的 resources 可能共用同一個 dict 物件）。
    """
    remaining = list(range(len(ordered)))
    positions = []
    for config in configs or []:
        hit = None
        for index in remaining:
            if ordered[index]["config"] is config:
                hit = index
                break
        if hit is None:
            for index in remaining:
                if ordered[index]["config"] == config:
                    hit = index
                    break
        if hit is None:
            continue
        remaining.remove(hit)
        positions.append(hit)
    return sorted(positions)


def _names_for_keys(ordered: list, keys) -> tuple:
    """把呼叫端給的 keys 對到 `plan()["items"]` 的 `name`（`{位置}_{id}.mp4`）。

    支援三種寫法（同一段可能同時被不同寫法命中，去重後只算一次）：
    - 檔名本身：`"3_101.mp4"`（＝ `plan()["items"][i]["name"]`，UI 勾選用的就是這個）
    - 去掉附檔名：`"3_101"`
    - 段自己的識別值：`config["id"]`（如 `101`／`"intro_1"`）或 `config["clip_id"]`（如 `"Best_1"`）

    回 `(命中的 name 集合, 沒有任何段落命中的 key 清單)`。段內索引（`config["index"]`）刻意
    不參與比對：它與檔名前綴不是同一個東西，混用會把名字對到別段上。
    """
    if isinstance(keys, str):
        keys = [keys]
    wanted, seen = [], set()
    for key in keys or []:
        text = str(key or "").strip()
        if text and text not in seen:
            seen.add(text)
            wanted.append(text)
    names, used = set(), set()
    for item in ordered or []:
        name = str(item.get("name") or "")
        config = item.get("config") or {}
        aliases = {name, name[:-4] if name.endswith(".mp4") else name}
        for field in ("id", "clip_id"):
            value = config.get(field)
            if value not in (None, ""):
                aliases.add(str(value))
        hit = aliases & seen
        if hit:
            names.add(name)
            used |= hit
    return names, [key for key in wanted if key not in used]


def _inspect(save_paths: dict, *, force: bool = False, threads: int = 4) -> dict:
    """唯讀：這批要渲哪些段、能不能沿用，以及渲染／拼接要用的參數。

    片段口徑固定是 `bake`（淡變烘在片段內）：GPU 的 xfade 口徑已隨渲染器一起移除，
    舊 GPU 產物因為簽章對不上會被判 stale 而重渲一次。
    """
    from core import render_cpu

    paths = _resolved(save_paths)
    video_config = _load_video_config(paths)
    style = preview.load_style_config(paths.get("custom_style") or "")
    if not style:
        # 渲染器會直接下標 style_config['darkness']／['position']；空 dict 只會在每一段
        # 各炸一次、訊息還只出現在 console，不如在這裡就講清楚缺什麼。
        raise NotReady("樣式配置讀不出來（customization.json 缺失或不是物件）",
                       hint="回 ①② 重新生成或修好樣式配置再匯出")
    encoder_param, trans_param = _render_params()
    try:
        from core.ffmpeg import resolve_encoder

        resolve_encoder(encoder_param)
    except Exception as exc:  # noqa: BLE001 - 探測壞掉只影響指紋，不該擋住「有沒有得渲」
        print(f"[export_ops] 編碼器探測失敗，本次按現有值算指紋：{exc}")

    mode = "bake"
    global_sig = render_cpu.global_render_signature(
        encoder_param, style, trans_param, bake_fades=(mode == "bake"))

    ordered = _ordered_clips(video_config)
    clip_sigs = {}
    bg_elapsed = 0.0
    for item in ordered:
        # bg_offset 與渲染器同一個累計口徑（intro→main→ending）：前序片段時長變了，
        # 本段背景的起播秒數就變了，那一段必須跟著判廢。
        clip_sigs[item["name"]] = render_cpu.clip_render_signature(
            item["config"], bg_offset=bg_elapsed)
        bg_elapsed += item["duration"]

    clips_dir = str(paths.get("output_video_dir") or "")
    to_render, _existing = render_cpu.check_rendered_clips_multithreaded(
        video_config, clips_dir, force_render=force, max_workers=threads,
        global_sig=global_sig, clip_sigs=clip_sigs,
    )
    pending = [ordered[index] for index in _positions_for(to_render, ordered)]
    return {
        "paths": paths,
        "username": _username(paths),
        "video_config": video_config,
        "style": style,
        "theme": str((style or {}).get("themes") or "") or save_state.read_theme(paths),
        "encoder_param": encoder_param,
        "trans_param": trans_param,
        "mode": mode,
        "global_sig": global_sig,
        "clip_sigs": clip_sigs,
        "clips_dir": clips_dir,
        "ordered": ordered,
        "pending": pending,
        "force": bool(force),
    }


def _clip_status(name: str, clips_dir: str, pending_names: set) -> str:
    """單段狀態：fresh（可沿用）／stale（檔案在但判廢）／missing（沒檔或 0 位元組）。"""
    if name not in pending_names:
        return "fresh"
    if core_paths.is_artifact_valid(os.path.join(clips_dir, name)):
        return "stale"
    return "missing"


def _require_idle(paths: dict) -> None:
    """準備頁正在生成卡片／素材時不要出片：會讀到半套圖（舊頁 6 的 st.stop 同義）。"""
    if not save_state.is_running(paths):
        return
    manifest = save_state.load_manifest(paths)
    run = manifest.get("run") or {}
    what = run.get("kind") or "其他步驟"
    raise CoreError("save_busy",
                    f"存檔正在生成中（manifest run.kind={what}），先等它結束再匯出，"
                    "避免用到半套卡片／素材。")


# ============================================================================
# 1) 計畫
# ============================================================================


def plan(save_paths: dict, *, force: bool = False) -> dict:
    """唯讀：逐段待辦與目前階段（給 cli `export plan` 與 UI 清單用）。

    回傳的 counts 都是「段」：
    - `fresh`：可沿用（檔案有效、全局參數與逐段指紋都對得上）
    - `stale`：檔案在但判廢（參數／素材／背景起播偏移變了，或 `force=True`）
    - `missing`：沒有可用檔案
    - `to_render`：本次真的要渲的段數（= stale + missing；強制重渲時 = clips_total）

    `estimated_seconds` 只用片段時長總和估（不含編碼開銷與拼接）。
    """
    info = _inspect(save_paths, force=force)
    ordered, pending = info["ordered"], info["pending"]
    clips_dir = info["clips_dir"]
    pending_names = {item["name"] for item in pending}
    stale = sum(1 for item in pending
                if core_paths.is_artifact_valid(os.path.join(clips_dir, item["name"])))
    state = _derive_state(info["paths"], info["username"])
    export_state = state.get("export") or {}
    return {
        "clips_total": len(ordered),
        "fresh": len(ordered) - len(pending),
        "stale": stale,
        "missing": len(pending) - stale,
        "to_render": len(pending),
        "estimated_seconds": round(sum(item["duration"] for item in pending), 3),
        "duration_total": round(sum(item["duration"] for item in ordered), 3),
        "theme": info["theme"],
        "mode": info["mode"],
        "encoder": info["encoder_param"].get("codec"),
        "resolution": list(info["encoder_param"].get("resolution") or []),
        "bitrate": info["encoder_param"].get("bitrate"),
        "transitions": dict(info["trans_param"]),
        "clips_dir": clips_dir,
        "output": export_state.get("path") or None,
        "running": bool(state.get("running")),
        "stage": state.get("stage"),
        "stage_label": state.get("stage_label"),
        "details": list(state.get("details") or []),
        "detail_items": list(state.get("detail_items") or []),
        "items": [
            {"name": item["name"], "section": item["section"],
             "duration": item["duration"],
             "status": _clip_status(item["name"], clips_dir, pending_names)}
            for item in ordered
        ],
    }


# ============================================================================
# 2) 烘焙底圖／卡片
# ============================================================================


def bake_backgrounds(save_paths: dict, *, force: bool = False,
                     on_progress: Optional[ProgressCb] = None) -> dict:
    """烘焙底圖與卡片（`image_utils.render_all_images`）。

    `render_all_images` 自己按內容指紋跳過沒變的圖，並把 `full_image` 路徑寫回
    `video_configs.json`；失敗時它不丟例外，而是回 `([], [])` 並用 `on_warning` 報錯，
    所以這裡把 error 級訊息收成 `failed`（不吞掉），warning/info 收成 `warnings`。

    回 `{"ok": 可用圖檔數, "failed": [錯誤...], "warnings": [...], "text": n, "fullbg": n}`；
    `render_all_images` 真的丟例外（配置壞到無法載入）時包成 `CoreError`。
    """
    from core import image_utils

    paths = _resolved(save_paths)
    _load_video_config(paths)      # 前置不足在這裡就報 NotReady，不進烘焙
    _require_idle(paths)

    messages = []

    def _on_warning(level, message):
        level = str(level or "info")
        messages.append({"level": level, "message": str(message)})
        count = len(messages)
        _update_run(paths, done=count, message=f"{level}: {str(message)[:160]}")
        _notify(on_progress, "bake", count, 0, str(message))

    save_state.begin_run(paths, RENDER_KIND, total=0)
    try:
        text_files, fullbg_files = image_utils.render_all_images(
            str(paths.get("video_config") or ""),
            str(paths.get("custom_style") or ""),
            paths,
            force_regen=bool(force),
            on_warning=_on_warning,
        )
    except Exception as exc:  # noqa: BLE001 - 先把 run 收尾再往上丟
        save_state.end_run(paths, summary={"kind": RENDER_KIND, "step": "bake",
                                           "error": f"{type(exc).__name__}: {exc}"})
        raise CoreError("export_bake_failed", f"底圖／卡片烘焙失敗：{exc}") from exc

    text_files = list(text_files or [])
    fullbg_files = list(fullbg_files or [])
    failed = _clean_failures([m["message"] for m in messages if m["level"] == "error"])
    warnings = [m["message"] for m in messages if m["level"] in ("warning", "info")]
    ok = len(text_files) + len(fullbg_files)
    summary = {"kind": RENDER_KIND, "step": "bake", "ok": ok, "failed": len(failed),
               "text": len(text_files), "fullbg": len(fullbg_files)}
    save_state.end_run(paths, summary=summary)
    _refresh(paths, _username(paths))
    _notify(on_progress, "bake", ok, ok, f"烘焙完成：{ok} 張圖，失敗 {len(failed)} 項")
    return {"ok": ok, "failed": failed, "warnings": warnings,
            "text": len(text_files), "fullbg": len(fullbg_files), "messages": messages}


# ============================================================================
# 3) 逐段渲染
# ============================================================================


def _render_progress(paths: dict, total_targets: int, on_progress: Optional[ProgressCb]):
    """把「渲到第幾段」同時寫進 manifest 與（可選）cli 日誌。"""

    def cb(done, total, name):
        done = max(0, int(done or 0))
        _update_run(paths, done=done, total=total_targets, message=f"渲染 {name}")
        _notify(on_progress, "render", done, total_targets, f"渲染 {name}")

    return cb


def _render_cpu_clips(info: dict, targets: list, *, limit: Optional[int],
                      on_progress: Optional[ProgressCb],
                      only_names: Optional[set] = None):
    """走 CPU 路（`render_all_video_clips`）。回 `(後端名, failed)`。

    `limit` 的實作刻意不是「切 resources」：`render_all_video_clips` 有兩個硬前提——
    main 段必須非空（切到只剩 intro 會直接判「配置缺少 main 段」而整場不渲）、
    檔名由「在清單裡的位置」決定（切掉前段會讓編號與檔名對不上，拼出來順序就是錯的）。
    所以改用渲染器自己的取消檢查點：第 `limit` 段「該渲的時候」cancel，最後那段不會
    產出，下一圈 `_render_checkpoint()` 收尾整場——剛好渲到前 `limit` 段，已渲好的
    段與指紋照樣落盤。

    `only_names` 同理不切 resources：交給渲染器在算完完整編號與指紋之後過濾 `to_render`
    （見 `core.render_cpu.render_all_video_clips` 的暗雷說明）。
    """
    from core.render_cpu import render_all_video_clips

    paths = info["paths"]
    total_targets = len(targets)
    base_cb = _render_progress(paths, total_targets, on_progress)

    job = None
    clear_active_job = None
    if limit is not None:
        from uuid import uuid4

        from core.ffmpeg import RenderJob, clear_active_render_job, set_active_render_job

        job = RenderJob(uuid4().hex)
        set_active_render_job(job)
        clear_active_job = clear_active_render_job

    def _progress(done, total, name):
        base_cb(done, total, name)
        if job is not None and int(done or 0) >= int(limit or 0):
            job.cancel()

    # 只有真的要限制時才帶這個參數：舊呼叫點／測試替身（fake renderer）的簽名沒有它，
    # 傳 None 進去的等價寫法是錯的（TypeError 會把一場好好的渲染變成一條 traceback）。
    extra = {} if only_names is None else {"only_names": set(only_names)}
    try:
        failed = render_all_video_clips(
            info["video_config"], info["clips_dir"], info["trans_param"],
            info["encoder_param"], info["style"], force_render=info["force"],
            bake_fades=(info["mode"] == "bake"), progress=_progress, **extra,
        ) or []
    finally:
        if clear_active_job is not None:
            clear_active_job(job)
    return "cpu", [str(item) for item in failed]


def _verify_targets(clips_dir: str, targets: list, failures: list) -> tuple[int, list]:
    """以磁碟事實核對本次目標：有非零位元組檔案才算成功。

    渲染器的失敗清單只給「它有嘗試的段」，不保證覆蓋全部目標。所以一律以磁碟上的檔案
    為準，再把渲染器給的失敗原因（若有）接上去。
    """
    reasons = {}
    for label in failures or []:
        text = str(label or "").strip()
        if not text:
            continue
        reasons[text.split("（")[0].strip()] = text
    ok = 0
    failed_items = []
    for item in targets:
        name = item["name"]
        if core_paths.is_artifact_valid(os.path.join(clips_dir, name)):
            ok += 1
            continue
        stem = name[:-4] if name.endswith(".mp4") else name
        failed_items.append(reasons.get(stem, name))
    return ok, failed_items


def render_clips(save_paths: dict, *, force: bool = False, limit: Optional[int] = None,
                 threads: int = 4, keys: Optional[Sequence[str]] = None,
                 on_progress: Optional[ProgressCb] = None) -> dict:
    """逐段渲染（CPU，`render_all_video_clips`）；進度寫 manifest 的 run。

    - `force`：忽略既有片段，全部重渲（`render_all_video_clips` 的 force_render）
    - `limit`：只渲「前 N 個待渲片段」（順序 intro → main → ending）。用渲染器自己的
      取消檢查點實現：第 N 段「該渲的時候」cancel，最後那段不產出、下一圈收尾整場。
      `--limit` 是冒煙／試渲用途：這次不渲的那些段不會進指紋清單，正式出片要再跑一次全量。
    - `threads`：只影響「片段新鮮度檢查」的並行度；逐段編碼本身是序列的
      （`render_all_video_clips` 內部固定 max_workers=4）。
    - `keys`：只渲這幾段。接受 `plan()["items"]` 的 `name`（`3_101.mp4`）、去附檔名的
      `3_101`，或段自己的 `id`／`clip_id`。`None`（預設）＝與舊版完全相同。
      一個都對不上時**拋 `CoreError`**（不靜默回「沒有片段需要渲」——那會被誤讀成
      「都渲好了」）；部分對不上時照渲命中的段，沒對上的原樣列在 `unmatched`。
      選中的段若都已是最新（`force=False`），回 `total=0` 的空結果並在 `unmatched`／
      `skipped_fresh` 說明，不會偷偷擴大成全量。

    回 `{"total","ok","failed","failed_items","backend","clips_dir","mode"}`，
    另附 `requested`（keys 命中的段數）與 `unmatched`（沒有命中的 key）。
    失敗一律回在 `failed_items`，不吞掉。`backend` 固定是 `cpu`：GPU 路徑已於
    2026-12-09 移除，欄位留著是為了不改呼叫方的輸出契約。
    """
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError) as exc:
            raise CoreError("invalid_limit", f"--limit 必須是整數（收到 {limit!r}）") from exc
        if limit < 1:
            raise CoreError("invalid_limit", f"--limit 必須 >= 1（收到 {limit}）")

    paths = _resolved(save_paths)
    _require_idle(paths)
    info = _inspect(paths, force=force, threads=threads)
    clips_dir = info["clips_dir"]
    os.makedirs(clips_dir, exist_ok=True)
    pending = info["pending"]
    only_names, unmatched = None, []
    if keys is not None:
        requested_keys = [keys] if isinstance(keys, str) else list(keys or [])
        only_names, unmatched = _names_for_keys(info["ordered"], requested_keys)
        if not only_names:
            raise CoreError(
                "export_keys_not_found",
                "指定的片段在這份剪輯配置裡找不到："
                + "、".join(str(k) for k in requested_keys[:6])
                + "（可用 plan()[\"items\"] 的 name，例如 "
                + (info["ordered"][0]["name"] if info["ordered"] else "0_intro_1.mp4") + "）")
        if unmatched:
            print(f"[export_ops] {len(unmatched)} 個 key 對不上任何片段（已跳過）："
                  + "、".join(str(k) for k in unmatched[:6]))
        pending = [item for item in pending if item["name"] in only_names]
    targets = pending if limit is None else pending[:limit]
    requested = len(only_names) if only_names is not None else 0
    if not targets:
        message = "沒有片段需要渲染"
        if only_names is not None:
            message = f"選中的 {requested} 段都已是最新（沒有需要重渲的段），本次不渲染任何片段"
        _notify(on_progress, "render", 0, 0, message)
        return {"total": 0, "ok": 0, "failed": 0, "failed_items": [],
                "backend": "none", "clips_dir": clips_dir, "mode": info["mode"],
                "requested": requested, "unmatched": unmatched,
                "skipped_fresh": requested if only_names is not None else 0}
    if limit is not None:
        print(f"[export_ops] 指定了 --limit {limit}：本場只渲前 {limit} 個待渲片段")

    from core.ffmpeg import RenderCancelled

    save_state.begin_run(paths, RENDER_KIND, total=len(targets))
    backend, failures = "cpu", []
    try:
        backend, failures = _render_cpu_clips(info, targets, limit=limit,
                                              on_progress=on_progress,
                                              only_names=only_names)
    except RenderCancelled as exc:
        if limit is None:
            save_state.end_run(paths, summary={"kind": RENDER_KIND, "step": "render",
                                               "cancelled": True, "error": str(exc)})
            raise CoreError("render_cancelled", f"渲染已取消：{exc}") from exc
        # limit 的收尾：正好渲到指定段數，已渲好的段與指紋都留著，走正常核對流程。
        print(f"[export_ops] 已渲到 --limit {limit} 段，停止本場渲染")
    except Exception as exc:
        save_state.end_run(paths, summary={"kind": RENDER_KIND, "step": "render",
                                           "error": f"{type(exc).__name__}: {exc}"})
        raise

    ok, failed_items = _verify_targets(clips_dir, targets, failures)
    summary = {"kind": RENDER_KIND, "step": "render", "total": len(targets), "ok": ok,
               "failed": len(failed_items), "backend": backend}
    save_state.end_run(paths, summary=summary)
    _refresh(paths, info["username"])
    if failed_items:
        tail = "、".join(failed_items[:8]) + ("…" if len(failed_items) > 8 else "")
        print(f"[export_ops] {len(failed_items)} 段沒有產出檔案：{tail}")
    _notify(on_progress, "render", len(targets), len(targets),
            f"渲染完成 {ok}/{len(targets)}（{backend}）")
    return {"total": len(targets), "ok": ok, "failed": len(failed_items),
            "failed_items": failed_items, "backend": backend,
            "clips_dir": clips_dir, "mode": info["mode"],
            "requested": requested, "unmatched": unmatched}


# ============================================================================
# 4) 拼接成片
# ============================================================================


def _clip_convention(paths: dict, clips_dir: str) -> str:
    """磁碟上這批片段是按哪種口徑渲的：`bake`（淡變烘在片段內）／`xfade`／`unknown`。

    判據是渲染指紋清單裡的全局簽章——`global_render_signature` 的 `transition` 欄位把
    「bake」與「xfade」記成兩個不同簽章，所以比對得到時，拼接方式就有依據：
    經典 CPU 路沿 bake 口徑（concat 流拷貝即可）；GPU／SafeRender 回退路沿 xfade 口徑
    （轉場本該在拼接階段做）。讀不到清單或參數已變 → unknown，不猜。
    """
    from core import render_cpu

    try:
        manifest = render_cpu.read_render_manifest(clips_dir)
        recorded = str((manifest or {}).get("global") or "")
        if not recorded:
            return "unknown"
        encoder_param, trans_param = _render_params()
        from core.ffmpeg import resolve_encoder

        resolve_encoder(encoder_param)
        style = preview.load_style_config(paths.get("custom_style") or "")
        sig_bake = render_cpu.global_render_signature(
            encoder_param, style, trans_param, bake_fades=True)
        sig_xfade = render_cpu.global_render_signature(
            encoder_param, style, trans_param, bake_fades=False)
        if recorded == sig_bake:
            return "bake"
        if recorded == sig_xfade:
            return "xfade"
    except Exception as exc:  # noqa: BLE001 - 判斷不出來只是少一句提示，不擋拼接
        print(f"[export_ops] 判斷片段渲染口徑失敗（按未知處理）：{exc}")
    return "unknown"


def combine(save_paths: dict, *, on_progress: Optional[ProgressCb] = None) -> dict:
    """把已渲好的片段拼成 `{username}_Best50.mp4`（輸出到 `output_video_dir`）。

    走 `combine_full_video_direct`：以渲染指紋清單決定拼哪些段（含「檔案都在不在」
    與「編號是否正好 0..N-1」兩道校驗），先寫 `.part` 再原子改名，失敗不會毀掉上一次
    的成功成片。回 `{"output": 路徑, "duration": 秒, "segments": 段數}`。
    另附 `convention`（片段是按 bake／xfade 哪種口徑渲的）與 `warnings`：
    這條拼接是 CPU concat，若片段是 xfade 口徑（GPU 路徑或其內部回退）就**不會有轉場**，
    必須讓呼叫端看得見，不能靜默交出一支沒轉場的片子。
    """
    from core import render_cpu

    paths = _resolved(save_paths)
    clips_dir = str(paths.get("output_video_dir") or "")
    if not os.path.isdir(clips_dir):
        raise NotReady("還沒有任何已渲染的片段", hint="先跑逐段渲染（export render）再拼接")
    _require_idle(paths)
    username = _username(paths)
    convention = _clip_convention(paths, clips_dir)
    warnings = []
    if convention == "xfade":
        message = ("這批片段是 GPU／SafeRender 回退路徑渲的（淡變不烘在片段內、轉場原設計"
                   "交給 xfade 拼接），而本次拼接是 CPU concat 流拷貝——成片不會有轉場。"
                   "要轉場請用 CPU 經典路重渲（片段內烘焙淡變），或改接 IslandConcat xfade 拼接。")
        warnings.append(message)
        print(f"[export_ops] 警告：{message}")

    save_state.begin_run(paths, RENDER_KIND, total=1)
    _notify(on_progress, "combine", 0, 1, "拼接成片")
    try:
        output = render_cpu.combine_full_video_direct(clips_dir, username)
    except Exception as exc:  # noqa: BLE001 - 先把 run 收尾再往上丟
        save_state.end_run(paths, summary={"kind": RENDER_KIND, "step": "combine",
                                           "error": f"{type(exc).__name__}: {exc}"})
        raise CoreError("export_combine_failed", f"拼接成片失敗：{exc}") from exc

    duration = None
    probe = getattr(render_cpu, "_probe_duration", None)
    if callable(probe):
        try:
            duration = probe(output)
        except Exception as exc:  # noqa: BLE001 - 量不到時長不該否定已成功的成片
            print(f"[export_ops] 成片時長探測失敗（回報 None）：{exc}")
    segments = 0
    try:
        listed = render_cpu.concat_clip_list(clips_dir)
        segments = len(listed or [])
    except Exception as exc:  # noqa: BLE001
        print(f"[export_ops] 讀渲染清單算段數失敗（回報 0）：{exc}")

    summary = {"kind": RENDER_KIND, "step": "combine", "output": output,
               "duration": round(duration, 3) if duration else None,
               "segments": segments, "convention": convention}
    _update_run(paths, done=1, total=1, message=f"成片：{os.path.basename(output)}")
    save_state.end_run(paths, summary=summary)
    _refresh(paths, username)
    _notify(on_progress, "combine", 1, 1, f"成片 {output}")
    return {"output": output, "duration": summary["duration"], "segments": segments,
            "convention": convention, "warnings": warnings}


# ============================================================================
# 5) 一條龍
# ============================================================================


def export_all(save_paths: dict, *, force: bool = False,
               on_progress: Optional[ProgressCb] = None) -> dict:
    """烘焙 → 渲染 → 拼接。每一步的成敗都留在 `steps` 裡，不吞掉、也不假裝成功。

    渲染有段落失敗時不拼接（concat 的清單校驗會擋，硬拼就是一支缺段的成片），
    `combine` 那一步記成 `skipped` 並寫明原因。
    """
    paths = _resolved(save_paths)
    steps = []
    result = {"ok": False, "steps": steps, "output": None, "duration": None,
              "segments": None}
    render_ok = False
    render_failed = 0

    bake_step = {"step": "bake", "ok": False}
    try:
        baked = bake_backgrounds(paths, force=force, on_progress=on_progress)
        bake_step["ok"] = not baked["failed"]
        bake_step["detail"] = {"ok": baked["ok"], "text": baked["text"],
                               "fullbg": baked["fullbg"]}
        if baked["failed"]:
            bake_step["error"] = "；".join(baked["failed"][:3])
    except NotReady:
        raise
    except Exception as exc:  # noqa: BLE001 - 記進 steps，後面的步驟照跑（既有圖可能還能用）
        bake_step["error"] = f"{type(exc).__name__}: {exc}"
    steps.append(bake_step)

    render_step = {"step": "render", "ok": False}
    try:
        rendered = render_clips(paths, force=force, on_progress=on_progress)
        render_failed = int(rendered.get("failed") or 0)
        render_ok = render_failed == 0
        render_step["ok"] = render_ok
        render_step["detail"] = {"total": rendered.get("total"), "ok": rendered.get("ok"),
                                 "backend": rendered.get("backend")}
        if render_failed:
            items = rendered.get("failed_items") or []
            render_step["error"] = (f"{render_failed} 段沒有產出檔案："
                                   + "、".join(str(x) for x in items[:6]))
    except NotReady:
        raise
    except Exception as exc:  # noqa: BLE001
        render_step["error"] = f"{type(exc).__name__}: {exc}"
    steps.append(render_step)

    combine_step = {"step": "combine", "ok": False}
    if render_ok:
        try:
            combined = combine(paths, on_progress=on_progress)
            combine_step["ok"] = True
            combine_step["detail"] = combined
            result.update({"output": combined["output"], "duration": combined["duration"],
                           "segments": combined["segments"]})
        except NotReady:
            raise
        except Exception as exc:  # noqa: BLE001
            combine_step["error"] = f"{type(exc).__name__}: {exc}"
    else:
        combine_step["skipped"] = True
        combine_step["error"] = (f"渲染有 {render_failed} 段失敗／未完成，"
                                 "先不拼接，避免交付缺段的成片")
    steps.append(combine_step)

    result["ok"] = all(bool(step.get("ok")) for step in steps)
    summary = {"kind": RENDER_KIND, "step": "all", "ok": result["ok"],
               "steps": [{"step": step["step"], "ok": bool(step.get("ok"))} for step in steps]}
    save_state.end_run(paths, summary=summary)
    _refresh(paths, _username(paths))
    if not result["ok"]:
        print("[export_ops] 匯出未完成：" + "；".join(
            f"{step['step']}={step.get('error') or '失敗'}" for step in steps
            if not step.get("ok")))
    return result


__all__ = ["RENDER_KIND", "plan", "bake_backgrounds", "render_clips", "combine", "export_all"]
