"""存檔資料層：列出存檔、讀寫「上次用過哪份存檔」的錨點。

由舊 `utils/SaveChips.py` 拆出純資料部分（2026-12-08）。舊模組混了 Streamlit session
與 UI，這版全部移除：`activate()`／`restore_session()`／`current_save()`／
`render_state_banner()` 都是 Streamlit session/UI 的事。

**「目前選中哪份存檔」屬於 app_ui/state.py 的責任，不在 core。** 這裡只讀寫檔案、
回傳純 dict/list，不碰任何 UI，也不保存全域可變狀態；要不要把某份存檔設為「目前選中」、
何時顯示提示，都由呼叫方決定。

原設計取捨照舊（2026-12-08 使用者回饋）：切換存檔這件事只應該存在於「存檔」頁，
其他頁面不要再放自己的存檔下拉／chips／popover——那些是重複的入口。切換時由 app_ui
呼叫 `remember_last_save()` 記住錨點，重整後再用 `load_last_save()` + `entry_for()`
還原；core 不替呼叫方做這個決定。

路徑語義沿用舊版：`b30_datas/` 以內的相對路徑（存檔內 video_configs.json 存的就是
相對路徑，改成絕對路徑會連帶改壞存檔格式）。root 一律由呼叫方顯式傳入（預設
`core.paths.DEFAULT_SAVE_ROOT`）；要脫離當前工作目錄時傳絕對 root，模組自己不 chdir、
不讀 cwd。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

from core.paths import (
    DEFAULT_SAVE_ROOT,
    get_data_paths,
    get_user_base_dir,
    get_user_versions,
    is_save_id,
    save_config,
)


def last_save_path(root=DEFAULT_SAVE_ROOT):
    """「上次用的存檔」錨點檔位置。放在 root 之下，跟著該批存檔走，不跨 root 混用。"""
    return os.path.join(root, ".last_save.json")


def load_last_save(root=DEFAULT_SAVE_ROOT) -> dict:
    """讀回錨點（{username, save_id, saved}）；沒有或壞掉回空 dict。"""
    path = last_save_path(root)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        # 記不住上次選擇只是少一個便利，不該擋住頁面
        return {}


def remember_last_save(username, save_id, root=DEFAULT_SAVE_ROOT) -> bool:
    """記住「上次用的存檔」。回傳是否真的寫入；失敗印到 stderr，不假裝成功。"""
    path = last_save_path(root)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        save_config(path, {"username": username, "save_id": save_id,
                           "saved": datetime.now().isoformat(timespec="seconds")})
        return True
    except Exception as exc:  # noqa: BLE001 - 記錄失敗不該讓呼叫端猜，回報後由呼叫方決定
        print(f"[save_index] 記錄上次存檔失敗：{exc}", file=sys.stderr)
        return False


def clear_last_save(root=DEFAULT_SAVE_ROOT) -> bool:
    """清掉錨點。檔案本來就不存在算成功（idempotent）；真的刪不掉印 stderr 並回 False。"""
    path = last_save_path(root)
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        print(f"[save_index] 清除上次存檔記錄失敗：{exc}", file=sys.stderr)
        return False


def list_saves(root=DEFAULT_SAVE_ROOT):
    """全部存檔：[{"username","save_id","paths"}]。使用者之間按名字排序、各使用者內部新到舊。

    名稱不合形狀的目錄不算存檔（沿用舊版語義）。
    """
    if not os.path.isdir(root):
        return []
    entries = []
    users = [d for d in sorted(os.listdir(root))
             if os.path.isdir(get_user_base_dir(d, root))]
    for username in users:
        for save_id in get_user_versions(username, root):
            if not is_save_id(save_id):
                continue
            entries.append({"username": username, "save_id": save_id,
                            "paths": get_data_paths(username, save_id, root)})
    return entries


def entry_for(username, save_id, root=DEFAULT_SAVE_ROOT):
    """把 (username, save_id) 組成條目；目錄不存在就回 None。"""
    if not (username and save_id and is_save_id(str(save_id))):
        return None
    base = get_user_base_dir(username, root)
    if not os.path.isdir(os.path.join(base, str(save_id))):
        return None
    return {"username": username, "save_id": str(save_id),
            "paths": get_data_paths(username, str(save_id), root)}


def latest_entry(root=DEFAULT_SAVE_ROOT):
    """最新一份存檔，沒有就 None。

    跨使用者時按 save_id（時間戳）取全域最新；不要用 `list_saves()[0]`——那是
    「使用者名排序後第一個人的最新一份」，不一定是全域最新。
    """
    entries = list_saves(root)
    if not entries:
        return None
    return max(entries, key=lambda entry: entry["save_id"])
