"""④ 匯出：烘焙底圖 → 逐段渲染 → 拼接成片的編排層（cli 與 UI 共用；不碰 UI、不寫 session）。

由舊 `st_pages/6_Compostie_Videos.py` 的業務部分搬入，頁面只留控件與提示：

1. 烘焙：`core.image_utils.render_all_images`（按內容指紋跳過沒變的圖，並把 `full_image`
   路徑寫回 `video_configs.json`）。
2. 逐段渲染：GPU 優先（`core.render_gpu.SafeRender.render_full_video_safe`，clips_only），
   不可用或失敗自動退回 CPU（`core.render_cpu.render_all_video_clips`）。
3. 拼接成片：`core.render_cpu.combine_full_video_direct`（渲染指紋清單 → concat 流拷貝）。

進度一律寫 `save_manifest.json` 的 `run` 欄位（`begin_run`／`update_run`／`end_run`），UI 只讀檔；
`on_progress(step, done, total, message)` 只是給 cli 印日誌的可選回呼，壞掉不影響產出。

失敗語義：前置資料不足（沒有 `video_configs.json`、沒有 main 段、準備頁正在跑）→ `NotReady`／
`CoreError`；逐段／逐圖的失敗一律回在回傳值的 `failed`／`failed_items` 裡，不吞掉。
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from core import paths as core_paths
from core import preview, save_state
from core.contracts import CoreError, NotReady

# 進度寫進 manifest 的 kind：與 prepare_ops 一樣用「步驟名」而不是「頁碼」，
# derive／UI 看到 run.kind 就知道現在在哪一頁跑。
RENDER_KIND = "export"

# GPU 合成真正跑在顯示卡上的後端；`quadrants_cpu`／`cpu` 不算（那是 Quadrants 自己的
# x64 後端，本機獨顯休眠時實測就是這個狀態，速度不比經典路快）。
_GPU_BACKENDS = ("cuda", "metal", "vulkan", "amdgpu")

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

    `encoder_param` 刻意只給「使用者沒點名」的形狀（hwaccel=False）：編碼器由渲染器內的
    `resolve_encoder`／`detect_hw_encoder` 實探決定，指紋記的與實際用的是同一個值。
    """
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
    trans_param = {
        "enabled": bool(config.get("VIDEO_TRANS_ENABLE", True)),
        "duration": float(config.get("VIDEO_TRANS_TIME") or 0),
    }
    return encoder_param, trans_param


def _gpu_state() -> dict:
    """GPU 合成路能不能走 + 原因。**只做便宜判斷，不在呼叫執行緒初始化 GPU。**

    `gpu_preflight()` 看的是「發行包裝沒裝齊」與「上一次渲染的探針結果／真實後端」；
    `QuadAccel.is_available()` 只看同一進程裡 init 過沒有。CLI 進程初次呼叫時後者必然
    False，所以兩者是「或」：preflight 說不行、但本進程的運行時已經活著，仍可嘗試。
    Quadrants 有線程親和性，這裡絕不 init（真正的 init 在 SafeRender 的渲染路徑裡）。
    """
    state = {"available": False, "reason": "", "backend": "", "initialized": False}
    try:
        from core.render_gpu import QuadAccel
        from core.render_gpu.SafeRender import gpu_preflight

        available_flag, reason = gpu_preflight()
        initialized = bool(QuadAccel.is_available())
        backend = str(QuadAccel.quad_backend() or "") if initialized else ""
        available = bool(available_flag) or initialized
        if not available and backend not in _GPU_BACKENDS:
            backend = ""
        if available_flag:
            note = ""
        elif available:
            note = "本進程的 GPU 運行時已初始化（preflight 的探針紀錄較舊）"
        else:
            note = str(reason or "")
        state.update({
            "available": available,
            "reason": note,
            "backend": backend,
            "initialized": initialized,
        })
    except Exception as exc:  # noqa: BLE001 - GPU 判斷壞掉一律當「不可用」，回退 CPU
        state["reason"] = f"GPU 狀態探測失敗（按不可用處理）：{exc}"
    return state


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


def _inspect(save_paths: dict, *, force: bool = False, threads: int = 4,
             force_cpu: bool = False) -> dict:
    """唯讀：這批要渲哪些段、能不能沿用，以及渲染／拼接要用的參數。

    `force_cpu=True` 表示「本次確定走 CPU 經典路」（例如 `--limit` 試渲）：
    這時指紋要用 bake 口徑，否則會把「片段內烘淡變」的產物記成 xfade 那套簽章。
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
        from core.render_gpu.RenderIO import resolve_encoder

        resolve_encoder(encoder_param)
    except Exception as exc:  # noqa: BLE001 - 探測壞掉只影響指紋，不該擋住「有沒有得渲」
        print(f"[export_ops] 編碼器探測失敗，本次按現有值算指紋：{exc}")

    gpu = _gpu_state()
    # 兩條路對「有沒有烘淡變」的約定不同，指紋也必須跟著分岔：
    # CPU 經典路把淡變烘進片段內（bake），GPU 路留給拼接階段做 xfade。
    # 用與實際會走的那條路一致的約定算指紋，plan 的 fresh/stale 才不會說謊。
    mode = "bake" if (force_cpu or not gpu["available"]) else "xfade"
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
        "gpu": gpu,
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
        "gpu_available": bool(info["gpu"]["available"]),
        "gpu_reason": info["gpu"]["reason"],
        "gpu_backend": info["gpu"]["backend"],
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


def _render_gpu_clips(info: dict, *, on_progress: Optional[ProgressCb]):
    """走 GPU 路（`render_full_video_safe`，clips_only）。回 `(後端名或 None, failed)`。

    回 None 代表「GPU 不可用或失敗」→ 呼叫端回退 CPU。只有「已有渲染在跑」、
    缺素材這類**回退也只會撞同一面牆**的錯誤才直接上拋。
    """
    from core.render_gpu.SafeRender import render_full_video_safe

    paths = info["paths"]
    total_targets = len(info["pending"])

    def _cb(clip_idx, total_clips, frame, total_frames, clip_name):
        # GPU 路的回呼是逐幀的（frame/total_frames）；這裡只在意段級進度，
        # 逐幀的那一份留給 UI 的 RENDER_STATUS 顯示。
        _update_run(paths, done=int(clip_idx or 0),
                    total=int(total_clips or total_targets),
                    message=f"渲染 {clip_name}")
        _notify(on_progress, "render", int(clip_idx or 0),
                int(total_clips or total_targets), f"渲染 {clip_name}")

    result = render_full_video_safe(
        info["video_config"], info["clips_dir"], info["trans_param"],
        info["encoder_param"], info["style"], info["username"],
        force_render=info["force"], clips_only=True,
        progress_callback=_cb, prefer="quadrants",
    )
    result = result if isinstance(result, dict) else {}
    status = str(result.get("status") or "error")
    info_text = str(result.get("info") or "未知原因")
    if status != "success":
        if "已有渲染" in info_text:
            # 併發保護：SafeRender 的渲染鎖被別人占著。此時回退 CPU 只會兩個任務
            # 同時寫同一個片段目錄，寧可報可操作的錯誤。
            raise CoreError("render_busy", info_text)
        print(f"[export_ops] GPU 路徑失敗，回退 CPU：{info_text}")
        return None, []
    backend = str(result.get("backend") or "quadrants")
    if backend == "segmentutils":
        # render_full_video_safe 內部已經自己回退過一次（GPU 探針／上下文失敗）：片段是
        # 用「不烘淡變、留給拼接階段 xfade」的口徑渲的。本機實測 gpu_preflight() 在新進程
        # 只看得到「套件裝了」，第一次渲染就是走這條，所以這句話必須說出來、不能靜默。
        print("[export_ops] GPU 路徑內部已回退 SegmentUtils：片段按 xfade 口徑渲染，"
              "轉場需由拼接階段處理（本模組的 combine 是 CPU concat，不會補轉場）")
    return backend, []


def _render_cpu_clips(info: dict, targets: list, *, limit: Optional[int],
                      on_progress: Optional[ProgressCb]):
    """走 CPU 路（`render_all_video_clips`）。回 `(後端名, failed)`。

    `limit` 的實作刻意不是「切 resources」：`render_all_video_clips` 有兩個硬前提——
    main 段必須非空（切到只剩 intro 會直接判「配置缺少 main 段」而整場不渲）、
    檔名由「在清單裡的位置」決定（切掉前段會讓編號與檔名對不上，拼出來順序就是錯的）。
    所以改用渲染器自己的取消檢查點：第 `limit` 段「該渲的時候」cancel，最後那段不會
    產出，下一圈 `_render_checkpoint()` 收尾整場——剛好渲到前 `limit` 段，已渲好的
    段與指紋照樣落盤。
    """
    from core.render_cpu import render_all_video_clips

    paths = info["paths"]
    total_targets = len(targets)
    base_cb = _render_progress(paths, total_targets, on_progress)

    job = None
    clear_active_job = None
    if limit is not None:
        from uuid import uuid4

        from core.render_gpu.RenderIO import (clear_active_render_job,
                                              set_active_render_job)
        from core.render_gpu.SafeRender import RenderJob

        job = RenderJob(uuid4().hex)
        set_active_render_job(job)
        clear_active_job = clear_active_render_job

    def _progress(done, total, name):
        base_cb(done, total, name)
        if job is not None and int(done or 0) >= int(limit or 0):
            job.cancel()

    try:
        failed = render_all_video_clips(
            info["video_config"], info["clips_dir"], info["trans_param"],
            info["encoder_param"], info["style"], force_render=info["force"],
            bake_fades=(info["mode"] == "bake"), progress=_progress,
        ) or []
    finally:
        if clear_active_job is not None:
            clear_active_job(job)
    return "cpu", [str(item) for item in failed]


def _verify_targets(clips_dir: str, targets: list, failures: list) -> tuple[int, list]:
    """以磁碟事實核對本次目標：有非零位元組檔案才算成功。

    渲染器的失敗清單只給「它有嘗試的段」；GPU 路根本回不了逐段失敗。所以兩條路都以
    磁碟上的檔案為準，再把渲染器給的失敗原因（若有）接上去。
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
                 threads: int = 4, on_progress: Optional[ProgressCb] = None) -> dict:
    """逐段渲染：GPU 優先、不可用或失敗自動退回 CPU；進度寫 manifest 的 run。

    - `force`：忽略既有片段，全部重渲（`render_all_video_clips` 的 force_render）
    - `limit`：只渲「前 N 個待渲片段」（順序 intro → main → ending）。給 `limit` 時
      強制走 CPU 路：GPU 路沒有「渲到一半停」的機制，硬切只會留下半套產物。
      `--limit` 是冒煙／試渲用途：這次不渲的那些段不會進指紋清單，正式出片要再跑一次全量。
    - `threads`：只影響「片段新鮮度檢查」的並行度；逐段編碼本身是序列的
      （`render_all_video_clips` 內部固定 max_workers=4）。

    回 `{"total","ok","failed","failed_items","backend","clips_dir","mode"}`，
    失敗一律回在 `failed_items`，不吞掉。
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
    info = _inspect(paths, force=force, threads=threads, force_cpu=(limit is not None))
    clips_dir = info["clips_dir"]
    os.makedirs(clips_dir, exist_ok=True)
    pending = info["pending"]
    targets = pending if limit is None else pending[:limit]
    if not targets:
        _notify(on_progress, "render", 0, 0, "沒有片段需要渲染")
        return {"total": 0, "ok": 0, "failed": 0, "failed_items": [],
                "backend": "none", "clips_dir": clips_dir, "mode": info["mode"]}
    if limit is not None and info["gpu"]["available"]:
        print("[export_ops] 指定了 --limit：本次走 CPU 路徑（GPU 路沒有中途停止機制）")

    from core.render_gpu.SafeRender import RenderCancelled

    save_state.begin_run(paths, RENDER_KIND, total=len(targets))
    backend, failures = "cpu", []
    try:
        if info["gpu"]["available"] and limit is None:
            backend_name, failures = _render_gpu_clips(info, on_progress=on_progress)
            if backend_name:
                backend = backend_name
            else:
                # 回退沿用本次規劃的口徑（info["mode"]）：GPU 可用時規劃的是 xfade，
                # 補渲也不烘淡變——否則同一份片段清單裡會有兩種約定互相作廢。
                print("[export_ops] GPU 路徑不可用，回退 CPU 逐段渲染")
                backend, failures = _render_cpu_clips(info, targets, limit=None,
                                                      on_progress=on_progress)
        else:
            backend, failures = _render_cpu_clips(info, targets, limit=limit,
                                                  on_progress=on_progress)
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
            "clips_dir": clips_dir, "mode": info["mode"]}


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
        from core.render_gpu.RenderIO import resolve_encoder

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
