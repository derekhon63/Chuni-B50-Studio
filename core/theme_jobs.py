"""模板（成績板皮膚）的共用任務層：列模板、看模板能力、套用模板並重畫。

為什麼要抽出來（使用者回饋 2026-12-08）：「② 準備」頁要能直接換模板，而不是只給一顆
跳去樣式編輯器的按鈕；樣式編輯器也要顯示「這個模板會畫什麼、能改什麼」。同一套邏輯
（複製模板 json → 重畫已生成的成績板 → 重烘評論文字圖）不能抄兩份，否則兩邊行為會漂。

這裡只做檔案與繪圖，不碰界面框架；進度用 progress_cb(done, total) 回呼，
由頁面自己決定顯示在哪。`st.session_state.preset_style` 這種 UI 狀態留在頁面。
"""
from __future__ import annotations

import copy
import os
import shutil

from core.contracts import CoreError
from core.paths import load_config, save_config
from core.schema import validate_customization
from core.variables import root_path


def themes_dir() -> str:
    return os.path.join(root_path, "themes")


def list_available_themes():
    """可用模板：themes/ 下 themes 欄位屬於 default/init/ra16/mmj 的 json（檔名＝顯示名）。

    渲染器只認 default/custom_default/init/custom_init/ra16/mmj 幾個分支，
    列表裡混入其他名字等於讓人選一個必炸的模板。
    """
    directory = themes_dir()
    if not os.path.isdir(directory):
        return ["default", "init"]
    themes = []
    for file_name in sorted(os.listdir(directory)):
        if not file_name.endswith(".json"):
            continue
        name = os.path.splitext(file_name)[0]
        try:
            data = load_config(os.path.join(directory, file_name))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("themes") in ("default", "init", "ra16", "mmj"):
            themes.append(name)
    return themes or ["default", "init"]


def theme_capabilities(theme_name: str):
    """回傳該模板宣告的能力 dict（assets/themes/<name>.json 的 capabilities）；沒有就 None。"""
    name = str(theme_name or "").strip()
    if name.startswith("custom_"):
        name = name[7:]
    path = os.path.join(themes_dir(), f"{name}.json")
    if not name or not os.path.exists(path):
        return None
    try:
        data = load_config(path, use_cache=False)
    except Exception:
        return None
    caps = (data or {}).get("capabilities")
    return caps if isinstance(caps, dict) else None


def caps_text(caps: dict, key: str) -> str:
    val = caps.get(key)
    if isinstance(val, (list, tuple)):
        return "、".join(str(v) for v in val if str(v).strip())
    return str(val or "").strip()


def capabilities_lines(theme_name: str):
    """給 UI 用的「有什麼／沒什麼」四行；模板沒宣告就回 None（呼叫端自行降級成一句話）。"""
    caps = theme_capabilities(theme_name)
    if not caps:
        return None
    return [
        f"**成绩图会画**：{caps_text(caps, 'draw')}",
        f"**可改**：{caps_text(caps, 'edit')}",
        f"**不支援**：{caps_text(caps, 'no')}",
        "**背景素材／背景音乐**：底图与 bg.mp4 同一层，可上传图片或视频",
    ]


def regen_generated_images(save_paths, progress_cb=None):
    """換模板後，把「已生成過」的成績板與評論文字圖用新模板重畫；沒生成過就回 None。

    成績板與評論文都是「模板＋文字」一起烘焙的；只換 themes 不重畫，4-1 預覽與出片
    都還是舊模板的樣子（實測踩過「切到 default、畫面仍是 mmj 的板」）。只重畫圖，
    不動成績、順序、時間軸。
    """
    try:
        vc_path = (save_paths or {}).get("video_config") or ""
        image_dir = (save_paths or {}).get("image_dir") or ""
        style_path = (save_paths or {}).get("custom_style") or ""
        if not (vc_path and image_dir and style_path):
            return None
        if not (os.path.exists(vc_path) and os.path.exists(style_path)):
            return None
        try:
            vc = load_config(vc_path, use_cache=False) or {}
        except Exception:
            return None
        if not vc.get("main"):
            return None
        bg_dir = os.path.join(image_dir, "background")
        # 從沒生成過（目錄空）就不在這裡補做：交給準備頁／生成配置時再畫
        if not os.path.isdir(bg_dir) or not any(f.endswith(".png") for f in os.listdir(bg_dir)):
            return None
        style_cfg = load_config(style_path, use_cache=False) or {}
        if not style_cfg.get("themes"):
            return None

        from core.image_utils import generate_single_image, render_all_images

        # 三服對比面板沿用上次生成時記在 versions_manifest.json 的組合；讀不到退回基本版面
        version_columns, version_indexes = None, None
        try:
            manifest = load_config(os.path.join(image_dir, "versions_manifest.json"),
                                   use_cache=False) or {}
            vers = [v for v in (manifest.get("versions") or []) if v][:3]
            theme_now = str(style_cfg.get("themes") or "")
            if len(vers) >= 2 and theme_now in ("default", "custom_default"):
                from core.data_utils import _load_optional_json
                from core.page_utils import build_song_indexes
                from core.variables import (intl_music_info_path, jp_music_info_path,
                                            music_info_path)
                version_indexes = build_song_indexes(
                    load_config(music_info_path, use_cache=True) or [],
                    load_config(jp_music_info_path, use_cache=True) or [],
                    _load_optional_json(intl_music_info_path) or [],
                )
                version_columns = vers
        except Exception as exc:
            print(f"[模板] 三服面板版本读取失败，改用基本版面：{exc}")
            version_columns, version_indexes = None, None

        # 原始成績記錄（b30_config.json）才帶 play_count／full_combo／full_chain／artist；
        # video_configs.json 只存時間軸播放欄位，重畫時要先按 clip_id 合併回來，
        # 否則套模板重畫會把遊玩次數與 FC／AJ 徽章全洗掉。
        b30_by_cid = {}
        data_file = (save_paths or {}).get("data_file") or os.path.join(
            os.path.dirname(vc_path), "b30_config.json")
        if data_file and os.path.exists(data_file):
            try:
                raw_b30 = load_config(data_file, use_cache=False) or []
                if isinstance(raw_b30, list):
                    b30_by_cid = {
                        str(item.get("clip_id")): item
                        for item in raw_b30
                        if isinstance(item, dict) and item.get("clip_id")
                    }
            except Exception as exc:
                print(f"[模板] 讀取 b30_config.json 失敗（略過合併）：{exc}")

        pending = [c for c in (vc.get("main") or []) if "_" in str(c.get("clip_id") or "")]
        regen, failed = 0, []
        if progress_cb:
            progress_cb(0, len(pending))
        for clip in pending:
            cid = str(clip.get("clip_id") or "")
            base_rec = b30_by_cid.get(cid)
            rec = dict(base_rec) if base_rec else {}
            rec.update(clip)
            rec["clip_id"] = cid
            if base_rec:
                for field in ("play_count", "full_combo", "full_chain", "artist", "level_next"):
                    if rec.get(field) in (None, "") and base_rec.get(field) not in (None, ""):
                        rec[field] = base_rec[field]
            rec.setdefault("play_count", None)
            rec.setdefault("level_next", rec.get("level"))
            rec.setdefault("full_combo", "")
            rec.setdefault("full_chain", "")
            rec.setdefault("artist", "")
            try:
                if version_columns and version_indexes is not None:
                    from core.page_utils import lookup_song_fields, record_levels
                    stored = record_levels(rec)
                    _, live = lookup_song_fields(
                        rec.get("id"), rec.get("song_name") or "",
                        rec.get("level_index"), version_indexes,
                    )
                    vlevels = {k: live.get(k) or stored.get(k) for k in version_columns}
                    generate_single_image(rec, style_cfg, bg_dir,
                                          version_columns=version_columns,
                                          version_levels=vlevels)
                else:
                    generate_single_image(rec, style_cfg, bg_dir)
                regen += 1
            except Exception as exc:
                failed.append(cid)
                print(f"[模板] 重画 {cid} 失败：{exc}")
            if progress_cb:
                progress_cb(regen + len(failed), len(pending))
        if not regen:
            return {"regen": 0, "failed": len(failed), "error": "全部成绩板都重画失败"}
        # 文字圖與合成圖（fullbg）也要依新模板重烘，否則評論位置／字樣還是舊模板的
        render_all_images(vc_path, style_path, save_paths, force_regen=True)
        return {"regen": regen, "failed": len(failed), "error": ""}
    except Exception as exc:
        print(f"[模板] 换模板后重画成绩板失败：{exc}")
        return {"regen": 0, "failed": 0, "error": str(exc)}


def apply_preset_theme(save_paths, template_name: str, *, customize: bool = False) -> dict:
    """把 themes/<template_name>.json 複製成存檔的 customization.json。

    已有樣式檔先備份成 .bak（以前要先「刪除模板」才能換，等於強迫丟掉全部自訂參數）。
    customize=True 時把 themes 改成 custom_ 前綴，解鎖座標／顏色／字號編輯。
    """
    style_path = (save_paths or {}).get("custom_style") or ""
    source = os.path.join(themes_dir(), f"{template_name}.json")
    if not style_path:
        return {"ok": False, "message": "存檔路徑不完整"}
    if not os.path.exists(source):
        return {"ok": False, "message": f"找不到模板檔：{template_name}.json"}
    try:
        os.makedirs(os.path.dirname(style_path), exist_ok=True)
        if os.path.exists(style_path):
            shutil.copy2(style_path, style_path + ".bak")
        shutil.copy2(source, style_path)
        if customize:
            data = load_config(style_path)
            current = str(data.get("themes", "") or template_name)
            if not current.startswith("custom_"):
                data["themes"] = f"custom_{current}"
                save_config(style_path, data)
        return {"ok": True, "theme": template_name, "customize": customize, "message": ""}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


def _deep_merge(base: dict, patch: dict) -> dict:
    """深度合併：只覆蓋 patch 給的鍵，其餘鍵（含深層巢狀物件）與值原樣保留。

    與「整份換掉」的差別在 `styleConfig.content` 這種巢狀物件：只改字號時，同層的
    `color` 與 `stroke.color` 必須還在，否則存一次字號等於把整段樣式清成預設。
    """
    merged = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _custom_theme(theme) -> str:
    """`custom_` 前綴只加一次（`custom_mmj` 不會變成 `custom_custom_mmj`）。"""
    name = str(theme or "").strip()
    if not name or name.startswith("custom_"):
        return name
    return f"custom_{name}"


def update_customization_file(style_path: str, patch: dict, *, mark_custom: bool = True) -> dict:
    """更新存檔的 `customization.json`：深度合併 → 校驗 → 備份 → 原子寫入，回傳完整內容。

    寫檔慣例與 `apply_preset_theme` 完全同一套（不另起第二種寫法）：原檔先
    `shutil.copy2` 成 `<路徑>.bak`，再用 `core.paths.save_config`（暫存檔 + `os.replace`）
    原子替換，中途失敗不會留半份壞檔。

    步驟（少一步就等於會吃資料）：
    1. 讀原 JSON。缺檔 → `CoreError("customization_missing")`；壞檔或根節點不是映射 →
       `CoreError("customization_unreadable")`。**不**為了寫入而建一份空樣式檔（空樣式
       會讓渲染器失去 `themes`，只剩「重新套模板」能救）。
    2. 深度合併 `patch`：只覆蓋 patch 給的鍵，`position`／`styleConfig` 等巢狀物件裡
       沒被 patch 到的欄位一個都不動。
    3. `mark_custom=True` 時把 `themes` 補成 `custom_` 前綴（已是前綴不重複疊加；
       `themes` 本來就空的不亂塞，交給呼叫端先套模板）。
    4. `core.schema.validate_customization()` 不通過 → `CoreError("customization_invalid")`，
       **一個位元組都不寫進檔案**（連 `.bak` 都不產生）。
    5. 寫檔失敗 → `CoreError("customization_write_failed")`（舊副本仍完整）。

    `patch` 不是映射 → `CoreError("customization_invalid")`；`style_path` 空 →
    `CoreError("save_paths_invalid")`。
    """
    if not isinstance(patch, dict):
        raise CoreError("customization_invalid",
                        f"樣式更新必須是一個映射（dict），讀到 {type(patch).__name__}")
    path = str(style_path or "")
    if not path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    try:
        original = load_config(path, use_cache=False)
    except FileNotFoundError as exc:
        raise CoreError("customization_missing",
                        f"這份存檔還沒有樣式檔：{path}（請先在 ② 準備套用模板）") from exc
    except (OSError, ValueError) as exc:
        raise CoreError("customization_unreadable", f"樣式檔讀不出來：{exc}") from exc
    if not isinstance(original, dict):
        raise CoreError("customization_invalid",
                        f"樣式檔根節點不是物件（讀到 {type(original).__name__}）")

    merged = _deep_merge(original, patch)
    if mark_custom and str(merged.get("themes") or "").strip():
        merged["themes"] = _custom_theme(merged.get("themes"))
    errors = validate_customization(merged)
    if errors:
        raise CoreError("customization_invalid",
                        "樣式配置格式不對：" + "；".join(errors[:6]))

    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        shutil.copy2(path, path + ".bak")
        save_config(path, merged)
    except OSError as exc:
        raise CoreError("customization_write_failed", f"樣式檔寫回失敗：{exc}") from exc
    return merged


def apply_and_regen(save_paths, template_name: str, *, customize: bool = False,
                    progress_cb=None) -> dict:
    """套用模板 → 已生成過就順手用新模板重畫（含評論文字）。回傳合併結果。"""
    applied = apply_preset_theme(save_paths, template_name, customize=customize)
    if not applied.get("ok"):
        return {**applied, "regen": 0, "failed": 0, "error": applied.get("message", "")}
    regen = regen_generated_images(save_paths, progress_cb=progress_cb) or {
        "regen": 0, "failed": 0, "error": ""}
    return {**applied, **regen}
