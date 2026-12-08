"""存檔事實層：用存檔目錄裡的檔案回答「我到哪一階段、哪幾首還缺、哪些已過期」。

為什麼要有這一層（前端流程改造報告 §3）：舊導航靠 `config_saved`／`save_id`／
`data_updated_step1` 三個 session 變數決定顯示哪些頁面，重新整理或換瀏覽器就退回只剩首頁；
頁面之間用隱藏頁 + `st.switch_page` 硬跳，能往前不能表達「退回去改了分數，現在哪一步作廢」。
這裡改成全部由檔案事實推導：mtime 比大小 + 一份 sidecar（save_manifest.json）記逐首狀態。

約束：
- 只讀既有檔案，只新增／更新 `save_manifest.json`，不改任何既有格式（MCP 插件、
  出片核心、舊頁面全部照舊讀 b30_config.json / video_configs.json / images/）。
- 推導不出來（舊存檔沒有 manifest、曲庫缺欄位）一律降級為「不阻擋」，只警告不報錯：
  誤判成「要全部重做」比漏判更糟（報告 §7）。
- 判定是純函式，UI 只負責顯示；同一份存檔在兩個入口（Streamlit / MCP）看到同一個階段。

CLI（dry-run，預設不寫任何檔案）：
    python utils/SaveState.py --all
    python utils/SaveState.py --save b30_datas/player/20261207_185747 --json
    python utils/SaveState.py --all --write      # 才真的寫 save_manifest.json
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta

# 直接 `python utils/SaveState.py` 執行時沒有 -m，套件根不在 sys.path；
# 必須在 import utils.* 之前補上，否則 dry-run CLI 一啟動就 ModuleNotFoundError。
if __package__ in (None, ""):
    _APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _APP_ROOT not in sys.path:
        sys.path.insert(0, _APP_ROOT)

from utils.PathUtils import (
    DOWNLOADS_DIR,
    get_data_paths,
    get_user_base_dir,
    get_user_versions,
    is_artifact_valid,
    is_save_id,
    load_config,
    read_global_config,
    save_config,
)

MANIFEST_NAME = "save_manifest.json"
SCHEMA = 1

# 階段由「完成度低」排到高；derive 取達到的最後一個
STAGES = ("uploaded", "tuned", "cards_ready", "videos_ready", "edited", "exported")

STAGE_LABELS = {
    "empty": "空白（還沒有存檔檔案）",
    "uploaded": "已上傳（只有原始成績）",
    "tuned": "已定稿（分數與曲目已生成配置）",
    "cards_ready": "卡片已就緒",
    "videos_ready": "影片已就緒",
    "edited": "已排好剪輯配置",
    "exported": "已輸出成片",
}

# 每個階段「還缺什麼」的一句話。導航與頁首用它，不寫死在頁面裡。
STAGE_HINTS = {
    "empty": "這份目錄還沒有存檔資料，先到「存檔」頁上傳或重建。",
    "uploaded": "還沒有生成成績配置：到「準備」頁確認模板與版本後按下產出。",
    "tuned": "卡片還沒生成齊：到「準備」頁一鍵產出。",
    "cards_ready": "影片還沒抓齊：到「準備」頁續跑抓片，邊抓邊可以先剪輯。",
    "videos_ready": "素材齊了：到「剪輯」頁排時間軸與評論。",
    "edited": "剪輯配置好了：到「匯出」頁渲染成片。",
    "exported": "成片已輸出。之後若改了模板、分數或素材，只有受影響的部分要重做。",
}

# 生成中的互斥鎖放在 manifest 裡（不另建檔案）。超過這個秒數還沒更新就當成
# 上次的進程已經死了（斷線/關頁面/被殺），不再鎖住剪輯入口。
RUN_STALE_SECONDS = 900

_SOURCE_FILES = (
    ("b30_raw.json", "raw_file"),
    ("b30_config.json", "data_file"),
    ("customization.json", "custom_style"),
    ("video_configs.json", "video_config"),
)


# ---------- 小工具 ----------


def _mtime(path):
    """檔案 mtime；不存在或不可讀回 None（不拋例外：缺檔本身就是一種狀態）。"""
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time()).isoformat(timespec="seconds")


def _safe_json(path, default):
    if not path or not os.path.exists(path):
        return default
    try:
        return load_config(path)
    except Exception:
        # 壞檔不該讓整個頁面炸掉；降級成 default，由呼叫端以「缺檔」處理
        return default


def save_dir_of(save_paths):
    """存檔目錄：所有產物都在它底下（b30_datas/<user>/<save_id>）。"""
    return os.path.dirname(save_paths["meta_file"])


def save_title(save_paths):
    save_dir = save_dir_of(save_paths)
    return os.path.basename(save_dir)


def manifest_path(save_paths):
    return os.path.join(save_dir_of(save_paths), MANIFEST_NAME)


# ---------- manifest 讀寫 ----------


def load_manifest(save_paths) -> dict:
    """讀 sidecar；缺失或損壞都回空殼，呼叫端不需判斷 None。"""
    data = _safe_json(manifest_path(save_paths), None)
    if not isinstance(data, dict):
        data = {}
    data.setdefault("schema", SCHEMA)
    data.setdefault("sources", {})
    data.setdefault("artifacts", {})
    data.setdefault("songs", {})
    data.setdefault("run", {})
    return data


def write_manifest(save_paths, manifest: dict) -> str:
    """原子寫回 sidecar（沿用 PathUtils.save_config 的臨時檔 + 重試，不自己造寫法）。"""
    manifest = dict(manifest or {})
    manifest["schema"] = SCHEMA
    manifest["updated"] = datetime.now().isoformat(timespec="seconds")
    path = manifest_path(save_paths)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    save_config(path, manifest)
    return path


# ---------- 讀存檔內容 ----------


def load_songs(save_paths) -> list:
    """曲目清單的單一口徑：優先已定稿的 b30_config.json，退回 b30_raw.json。

    先 config 後 raw 是因為 Step 2 / 剪輯 / 出片全部讀 config；raw 只有剛上傳、
    還沒生成配置時才存在。
    """
    for key in ("data_file", "raw_file"):
        data = _safe_json(save_paths.get(key), None)
        if isinstance(data, list) and data:
            return [s for s in data if isinstance(s, dict)]
    return []


def song_key(song, index=None):
    clip = song.get("clip_id")
    if clip:
        return str(clip)
    if song.get("id") is not None:
        return f"{song.get('id')}-{song.get('level_index')}"
    return f"#{index}"


def current_versions(save_paths):
    """這份存檔「上次生成用的一組三服版本」（記在 images/versions_manifest.json）。"""
    manifest = _safe_json(os.path.join(save_paths.get("image_dir", ""), "versions_manifest.json"), {})
    if isinstance(manifest, dict):
        versions = manifest.get("versions")
        if isinstance(versions, list):
            return [v for v in versions if v]
    return []


def load_match_songs(save_paths) -> dict:
    """抓片索引（clip_id → 曲目）：Step 3 真正讀的是 b30_config_youtube.json /
    b30_config_bilibili.json，不是 b30_config.json —— 後者是已定稿的成績資料，
    裡面沒有 video_info_match。判定素材時必須跟著下載器走，否則每一首都會被
    誤判成「未指定來源」（實測：最新存檔 50/50 全誤判）。
    """
    order = ["config_yt", "config_bi"]
    try:
        downloader = str((read_global_config() or {}).get("DOWNLOADER") or "").strip().lower()
    except Exception:
        downloader = ""
    if downloader == "bilibili":
        order = ["config_bi", "config_yt"]
    for key in order:
        data = _safe_json(save_paths.get(key), None)
        if isinstance(data, list) and data:
            indexed = {}
            for index, song in enumerate(data):
                if isinstance(song, dict):
                    indexed[song_key(song, index)] = song
            return indexed
    return {}


def read_theme(save_paths):
    style = _safe_json(save_paths.get("custom_style"), {})
    if isinstance(style, dict):
        return style.get("themes") or ""
    return ""


def read_sources(save_paths) -> dict:
    """參與「過期判定」的來源檔 mtime。改了哪個檔，就知道哪些產物要重做。"""
    sources = {}
    for name, key in _SOURCE_FILES:
        path = save_paths.get(key)
        if path and os.path.exists(path):
            sources[name] = _mtime(path)
    versions_manifest = os.path.join(save_paths.get("image_dir", ""), "versions_manifest.json")
    if os.path.exists(versions_manifest):
        sources["versions_manifest.json"] = _mtime(versions_manifest)
    sources["theme"] = read_theme(save_paths)
    return sources


# ---------- 逐首：卡片 ----------


def card_status(song, save_paths, sources=None, key=None):
    """單首卡片狀態。

    stale 的判據：PNG 比任何一個「會改變畫面」的來源都舊（分數/曲目、樣式、版本組合）。
    舊存檔第一次打開一定判不出來（PNG 可能就是當時生成的），所以只有當 PNG 存在、
    且明確舊於來源時才判 stale；缺檔一律 missing，不猜。
    """
    key = key or song_key(song)
    path = os.path.join(save_paths.get("image_dir", ""), "background", f"{key}.png")
    if not is_artifact_valid(path):
        return {"status": "missing", "path": path, "mtime": None}
    png_mtime = _mtime(path)
    if sources is None:
        sources = read_sources(save_paths)
    newest_source = max(
        [t for n, t in sources.items() if n in ("b30_config.json", "b30_raw.json",
                                                "customization.json", "versions_manifest.json")
         and t is not None] or [0]
    )
    if png_mtime and newest_source and png_mtime + 1 < newest_source:
        return {"status": "stale", "path": path, "mtime": png_mtime,
                "reason": "來源比卡片新"}
    return {"status": "ok", "path": path, "mtime": png_mtime}


# ---------- 逐首：影片 ----------


def video_status(song, downloads_dir=None, cache_index=None):
    """單首素材狀態。判據全部委派給 DataUtils.describe_video_source（單一口徑，
    不在這裡另寫一套「檔案存在就算有」——0 字節的殼子會被誤判成已下載）。
    """
    from utils.DataUtils import describe_video_source, load_video_cache_index

    if cache_index is None:
        cache_index = load_video_cache_index()
    info = describe_video_source(song, downloads_dir or DOWNLOADS_DIR, cache_index)
    state = info.get("cache_status")
    status = {
        "cached": "ok",
        "local_ok": "ok",
        "missing": "missing",
        "local_missing": "missing",
        "stale": "stale",
        "none": "no_source",
    }.get(state, "missing")
    return {
        "status": status,
        "label": info.get("cache_status_label", ""),
        "clip_file": info.get("clip_file", ""),
        "source": info.get("source_label", ""),
        "cache_status": state,
    }


# ---------- 逐首：剪輯配置與成片 ----------


def edit_state(save_paths, songs, cards, videos):
    """剪輯配置是否已排好：有 main 段，且比卡片與素材新。"""
    path = save_paths.get("video_config")
    if not is_artifact_valid(path):
        return {"status": "missing", "main": 0, "mtime": None}
    config = _safe_json(path, {})
    main = config.get("main") if isinstance(config, dict) else None
    main = main if isinstance(main, list) else []
    if not main:
        return {"status": "missing", "main": 0, "mtime": _mtime(path)}
    config_mtime = _mtime(path)
    newest_input = 0
    for item in cards.values():
        newest_input = max(newest_input, item.get("mtime") or 0)
    for item in videos.values():
        newest_input = max(newest_input, item.get("mtime") or 0)
    if config_mtime and newest_input and config_mtime + 1 < newest_input:
        return {"status": "stale", "main": len(main), "mtime": config_mtime}
    return {"status": "ok", "main": len(main), "mtime": config_mtime}


def export_state(save_paths, username=None):
    """成片是否存在且比剪輯配置新。"""
    output_dir = save_paths.get("output_video_dir") or os.path.join(save_dir_of(save_paths), "videos")
    config_mtime = _mtime(save_paths.get("video_config")) or 0
    candidates = []
    try:
        for name in os.listdir(output_dir):
            if not name.lower().endswith(".mp4"):
                continue
            if username and not name.startswith(str(username)):
                continue
            path = os.path.join(output_dir, name)
            if is_artifact_valid(path):
                candidates.append((_mtime(path) or 0, path))
    except OSError:
        pass
    if not candidates:
        return {"status": "missing", "path": "", "mtime": None}
    mtime, path = max(candidates)
    if config_mtime and mtime + 1 < config_mtime:
        return {"status": "stale", "path": path, "mtime": mtime,
                "reason": "剪輯配置比成片新"}
    return {"status": "ok", "path": path, "mtime": mtime, "name": os.path.basename(path)}


# ---------- 主推導 ----------


def derive(save_paths, username=None, downloads_dir=None, cache_index=None) -> dict:
    """把一份存檔推導成「階段 + 逐首狀態 + 還缺什麼」。

    純讀取（不寫 manifest）。write=False 的 refresh_manifest 也走這裡，
    dry-run 與 UI 顯示用的是同一份結論。
    """
    sources = read_sources(save_paths)
    songs = load_songs(save_paths)
    if cache_index is None:
        from utils.DataUtils import load_video_cache_index
        cache_index = load_video_cache_index()
    # 卡片看定稿資料；素材看抓片索引（兩者是不同的檔案，見 load_match_songs 說明）
    match_songs = load_match_songs(save_paths)
    cards, videos = {}, {}
    for index, song in enumerate(songs):
        key = song_key(song, index)
        cards[key] = card_status(song, save_paths, sources, key)
        videos[key] = video_status(match_songs.get(key, song), downloads_dir, cache_index)
        videos[key]["song_name"] = song.get("song_name") or key
        videos[key]["mtime"] = _mtime(
            os.path.join(downloads_dir or DOWNLOADS_DIR, videos[key].get("clip_file") or ""))

    total = len(songs)
    cards_ok = sum(1 for v in cards.values() if v["status"] == "ok")
    cards_stale = [k for k, v in cards.items() if v["status"] == "stale"]
    cards_missing = [k for k, v in cards.items() if v["status"] == "missing"]
    videos_ok = sum(1 for v in videos.values() if v["status"] == "ok")
    videos_missing = [k for k, v in videos.items() if v["status"] in ("missing", "stale")]
    no_source = [k for k, v in videos.items() if v["status"] == "no_source"]

    edit = edit_state(save_paths, songs, cards, videos)
    export = export_state(save_paths, username)

    raw_exists = is_artifact_valid(save_paths.get("raw_file"))
    data_exists = is_artifact_valid(save_paths.get("data_file"))
    raw_mtime = _mtime(save_paths.get("raw_file")) or 0
    data_mtime = _mtime(save_paths.get("data_file")) or 0

    flags = {
        "uploaded": raw_exists or data_exists,
        # 定稿 = 有 b30_config.json，且不比 raw 舊（重新上傳 raw 後要重算配置）
        "tuned": data_exists and data_mtime + 1 >= raw_mtime,
        "cards_ready": total > 0 and cards_ok == total,
        "videos_ready": total > 0 and videos_ok == total,
        "edited": edit["status"] == "ok",
        "exported": export["status"] == "ok",
    }

    stage = "empty"
    for name in STAGES:
        if flags.get(name):
            stage = name

    # 還缺什麼：按階段給一句話，再把具體缺口補在後面（導航與頁首共用）
    hints = [STAGE_HINTS.get(stage, "")]
    details = []
    if not data_exists:
        details.append("缺少 b30_config.json（還沒生成成績配置）")
    if total and cards_missing:
        details.append(f"卡片缺 {len(cards_missing)} 首")
    if cards_stale:
        details.append(f"卡片過期 {len(cards_stale)} 首（改了分數或模板）")
    if total and videos_missing:
        details.append(f"素材缺 {len(videos_missing)} 首")
    if no_source:
        details.append(f"{len(no_source)} 首沒有指定影片來源")
    if edit["status"] == "stale":
        details.append("剪輯配置比素材舊（要重播/重排）")
    if export["status"] == "stale":
        details.append("成片比剪輯配置舊（要重新匯出）")

    manifest = load_manifest(save_paths)
    run = manifest.get("run") or {}

    return {
        "schema": SCHEMA,
        "save_dir": save_dir_of(save_paths),
        "save_id": save_title(save_paths),
        "stage": stage,
        "stage_label": STAGE_LABELS.get(stage, stage),
        "hint": hints[0],
        "details": details,
        "flags": flags,
        "total": total,
        "cards": cards,
        "videos": videos,
        "counts": {
            "total": total,
            "cards_ok": cards_ok,
            "cards_stale": len(cards_stale),
            "cards_missing": len(cards_missing),
            "videos_ok": videos_ok,
            "videos_missing": len(videos_missing),
            "no_source": len(no_source),
        },
        "lists": {
            "cards_missing": cards_missing,
            "cards_stale": cards_stale,
            "videos_missing": videos_missing,
            "no_source": no_source,
        },
        "edit": edit,
        "export": export,
        "sources": sources,
        "manifest": manifest,
        "running": run if is_running(save_paths, run) else {},
        "dirty": {
            "cards": cards_missing + cards_stale,
            "videos": videos_missing,
        },
    }


# ---------- manifest 同步 ----------


def refresh_manifest(save_paths, username=None, state=None, write=True) -> dict:
    """把推導結果收斂進 manifest（保留上次的失敗原因，不清空）。

    保留失敗原因很重要：佇列跑完後留下「哪幾首、為什麼」才是「重跑失敗項」的依據；
    每次推導都覆蓋掉就退化成只能全部重跑。
    """
    state = state or derive(save_paths, username=username)
    manifest = state["manifest"] if isinstance(state.get("manifest"), dict) else {}
    old_songs = manifest.get("songs") or {}
    songs = {}
    for key, item in state["cards"].items():
        previous = old_songs.get(key) or {}
        entry = {
            "card": item["status"],
            "video": state["videos"][key]["status"],
            "video_label": state["videos"][key].get("label", ""),
        }
        if previous.get("reason"):
            entry["reason"] = previous["reason"]
        songs[key] = entry

    manifest["sources"] = state["sources"]
    manifest["songs"] = songs
    manifest["artifacts"] = {
        "cards": {"count": state["counts"]["cards_ok"], "stale": state["counts"]["cards_stale"],
                  "total": state["total"]},
        "videos": {"count": state["counts"]["videos_ok"], "total": state["total"]},
        "edit": state["edit"].get("status"),
        "export": state["export"].get("status"),
    }
    manifest["stage"] = state["stage"]
    manifest["details"] = list(state["details"])
    if write:
        write_manifest(save_paths, manifest)
    return manifest


def record_song_results(save_paths, results: dict, kind: str) -> dict:
    """一次產出後把逐首結果寫回 manifest。kind ∈ {card, video}。

    results: {clip_key: {"status": "ok"|"failed"|"pending"|"unconfirmed", "reason": str}}
    """
    manifest = load_manifest(save_paths)
    songs = manifest.setdefault("songs", {})
    now = _iso()
    for key, result in results.items():
        entry = songs.setdefault(key, {})
        entry[kind] = result.get("status", "pending")
        if result.get("reason"):
            entry["reason"] = result["reason"]
        else:
            entry.pop("reason", None)
        entry[f"{kind}_at"] = now
    manifest["last_run"] = {"kind": kind, "at": now, "count": len(results)}
    write_manifest(save_paths, manifest)
    return manifest


# ---------- 生成中的互斥鎖 ----------


def is_running(save_paths, run=None) -> bool:
    run = run if run is not None else (load_manifest(save_paths).get("run") or {})
    if not run:
        return False
    try:
        started = datetime.fromisoformat(run.get("started") or "")
    except ValueError:
        return False
    return datetime.now() - started < timedelta(seconds=RUN_STALE_SECONDS)


def begin_run(save_paths, kind: str, total: int = 0) -> dict:
    """標記「生成中」。剪輯頁看到這個旗標就擋住入口，避免看到半套圖。"""
    manifest = load_manifest(save_paths)
    manifest["run"] = {
        "kind": kind,
        "started": datetime.now().isoformat(timespec="seconds"),
        "pid": os.getpid(),
        "total": int(total or 0),
    }
    write_manifest(save_paths, manifest)
    return manifest["run"]


def update_run(save_paths, **fields) -> dict:
    manifest = load_manifest(save_paths)
    run = manifest.get("run") or {}
    run.update(fields)
    run["heartbeat"] = datetime.now().isoformat(timespec="seconds")
    manifest["run"] = run
    write_manifest(save_paths, manifest)
    return run


def end_run(save_paths, summary=None) -> dict:
    manifest = load_manifest(save_paths)
    manifest["run"] = {}
    if summary:
        manifest["last_run"] = summary
    write_manifest(save_paths, manifest)
    return manifest


# ---------- 給 UI 的一行摘要 ----------


def summary_line(state) -> str:
    """一屏一行的進度摘要，頁首與 chips 共用。"""
    counts = state["counts"]
    if not counts["total"]:
        return "還沒有曲目資料"
    return (f"{state['stage_label']}｜卡片 {counts['cards_ok']}/{counts['total']}"
            f"｜素材 {counts['videos_ok']}/{counts['total']}")


def save_paths_for(save_dir, username=None):
    """從存檔目錄反推 paths（CLI 與測試用）。"""
    save_dir = os.path.abspath(save_dir)
    save_id = os.path.basename(save_dir)
    user = username or os.path.basename(os.path.dirname(save_dir))
    return get_data_paths(user, save_id)


def iter_saves(root="b30_datas"):
    """列出全部存檔（CLI 用）：[(username, save_id, save_paths)]，新到舊。"""
    found = []
    if not os.path.isdir(root):
        return found
    for user in sorted(os.listdir(root)):
        base = get_user_base_dir(user)
        if not os.path.isdir(base):
            continue
        for save_id in get_user_versions(user):
            found.append((user, save_id, get_data_paths(user, save_id)))
    found.sort(key=lambda item: item[1], reverse=True)
    return found


# ---------- CLI：dry-run 印表 ----------


def format_report(state) -> str:
    counts = state["counts"]
    lines = [
        f"存檔: {state['save_dir']}",
        f"階段: {state['stage']}（{state['stage_label']}）",
        f"曲目: {counts['total']} 首",
        f"卡片: ok {counts['cards_ok']}/{counts['total']}"
        f"｜過期 {counts['cards_stale']}｜缺 {counts['cards_missing']}",
        f"素材: ok {counts['videos_ok']}/{counts['total']}"
        f"｜缺 {counts['videos_missing']}｜無來源 {counts['no_source']}",
        f"剪輯配置: {state['edit'].get('status')}（main {state['edit'].get('main', 0)}）",
        f"成片: {state['export'].get('status')}"
        + (f"（{state['export'].get('name')}）" if state["export"].get("name") else ""),
        f"還缺什麼: {'；'.join([h for h in [state['hint']] if h])}",
    ]
    if state["details"]:
        lines.append("具體缺口: " + "；".join(state["details"]))
    return "\n".join(lines)


def _print_json(state):
    payload = {k: v for k, v in state.items() if k != "manifest"}
    payload["video_states"] = state["videos"]
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except Exception:
                pass

    targets = []
    if "--all" in argv:
        targets = [(user, save_id, paths) for user, save_id, paths in iter_saves()]
    elif "--save" in argv:
        save_dir = argv[argv.index("--save") + 1]
        targets = [(",".join(save_dir.split(os.sep)[-2:-1]), os.path.basename(save_dir),
                    save_paths_for(save_dir))]
    else:
        # 沒給參數就列出全部，不猜
        targets = [(user, save_id, paths) for user, save_id, paths in iter_saves()]

    write = "--write" in argv
    as_json = "--json" in argv
    if not targets:
        print("沒有任何存檔（b30_datas/<user>/<save_id>）")
        return 1

    exit_code = 0
    for username, save_id, paths in targets:
        try:
            state = derive(paths, username=username)
            if write:
                refresh_manifest(paths, username=username, state=state, write=True)
            if as_json:
                _print_json(state)
            else:
                print(format_report(state))
                print("-" * 60)
            if state["stage"] == "empty":
                exit_code = max(exit_code, 2)
        except Exception as exc:  # 單一存檔壞掉不該讓 --all 整批中斷
            print(f"存檔讀取失敗 {paths.get('meta_file')}: {exc}")
            exit_code = max(exit_code, 3)
    return exit_code


if __name__ == "__main__":
    # 直接 `python utils/SaveState.py` 執行時，utils 套件還不在 sys.path（沒有 -m）
    if __package__ in (None, ""):
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())
