"""存檔選擇（只在「① 存檔」頁）＋各頁讀取目前存檔。

使用者回饋（2026-12-08）：切換存檔這件事只應該存在於「存檔」頁，其他頁面不要再放
自己的存檔下拉／chips／popover —— 那些是重複的入口，也是上一輪我加錯的地方。
所以這個模組分兩半：

- `restore_session()`：由 st_app.py 在導航前呼叫，把「上次用的存檔」放回 session。
  瀏覽器重整／換瀏覽器後，其他頁面立刻就能讀到該用哪份存檔。
- `current_save()`：給「其他頁」用。只讀 session，沒有任何切換控件；
  沒有可用存檔時直接給一句「去存檔頁選」並停住。
- `render_picker()`：只有「① 存檔」頁用。頂部一列 chips＋「顯示 N/M／目前階段」，
  點一下即切換（不再需要「載入此存檔」按鈕）。
"""
from __future__ import annotations

import json
import os
from datetime import datetime

import streamlit as st

from utils import SaveState as SS
from utils.PathUtils import (
    get_data_paths,
    get_user_base_dir,
    get_user_versions,
    is_save_id,
    save_config,
)

LAST_SAVE_FILE = os.path.join("b30_datas", ".last_save.json")

STAGE_MARKS = {
    "empty": "·",
    "uploaded": "①",
    "tuned": "②",
    "cards_ready": "🃏",
    "videos_ready": "🎬",
    "edited": "✂️",
    "exported": "✅",
}

# 換存檔時要清掉的頁面暫存：這些 key 記的是「上一份存檔」的清單／報告，
# 不清掉新存檔會沿用舊資料顯示。
_SAVE_SCOPED_KEYS = (
    "vc_missing_report", "vc_pending_scan", "viewing_data_loaded",
    "viewing_b50_data", "processed_data", "prepare_downloader",
    "prepare_downloader_fp", "prepare_last_summary",
)


def _save_label(username, save_id, multi_user=False):
    try:
        stamp = datetime.strptime(save_id, "%Y%m%d_%H%M%S")
        short = stamp.strftime("%m-%d %H:%M")
    except ValueError:
        short = save_id
    return f"{username} · {short}" if multi_user else short


def load_last_save() -> dict:
    if not os.path.exists(LAST_SAVE_FILE):
        return {}
    try:
        with open(LAST_SAVE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        # 記不住上次選擇只是少一個便利，不該擋住頁面
        return {}


def remember_last_save(username, save_id) -> None:
    try:
        os.makedirs(os.path.dirname(LAST_SAVE_FILE), exist_ok=True)
        save_config(LAST_SAVE_FILE, {"username": username, "save_id": save_id,
                                     "saved": datetime.now().isoformat(timespec="seconds")})
    except Exception as exc:
        print(f"[SaveChips] 記錄上次存檔失敗：{exc}")


def clear_last_save() -> None:
    try:
        if os.path.exists(LAST_SAVE_FILE):
            os.remove(LAST_SAVE_FILE)
    except OSError:
        pass


def list_saves():
    """全部存檔（新到舊）：[{"username","save_id","paths"}]。名稱不合形狀的目錄不算存檔。"""
    if not os.path.isdir("b30_datas"):
        return []
    entries = []
    users = [d for d in sorted(os.listdir("b30_datas"))
             if os.path.isdir(get_user_base_dir(d))]
    for username in users:
        for save_id in get_user_versions(username):
            if not is_save_id(save_id):
                continue
            entries.append({"username": username, "save_id": save_id,
                            "paths": get_data_paths(username, save_id)})
    return entries


def _entry_for(username, save_id):
    """把 (username, save_id) 組成條目；目錄不存在就回 None。"""
    if not (username and save_id and is_save_id(str(save_id))):
        return None
    base = get_user_base_dir(username)
    if not os.path.isdir(os.path.join(base, str(save_id))):
        return None
    return {"username": username, "save_id": str(save_id),
            "paths": get_data_paths(username, str(save_id))}


def activate(entry) -> None:
    """把選定的存檔寫進 session 並記住（跨重整）。"""
    if not entry:
        return
    st.session_state.username = entry["username"]
    st.session_state.save_id = entry["save_id"]
    for key in _SAVE_SCOPED_KEYS:
        st.session_state.pop(key, None)
    remember_last_save(entry["username"], entry["save_id"])


def restore_session():
    """st_app 在導航前呼叫：session 沒存檔時，用「上次記住的」→「最新一份」補上。

    回傳目前生效的條目（可能 None）。這一步不是 UI，不會畫任何控件。
    """
    current = _entry_for(st.session_state.get("username"), st.session_state.get("save_id"))
    if current:
        return current
    last = load_last_save()
    entry = _entry_for(last.get("username"), last.get("save_id"))
    if entry:
        activate(entry)
        return entry
    entries = list_saves()
    if entries:
        activate(entries[0])
        return entries[0]
    # 一份都沒有：清掉殘留的 session，讓各頁一致地顯示「先去存檔頁」
    st.session_state.username = None
    st.session_state.save_id = None
    return None


def current_save(require=True, *, with_state=False):
    """其他頁用的「目前存檔」。沒有任何切換控件。

    require=True 且沒有可用存檔時，給一句話並 st.stop()——不要讓頁面在後半段
    拿空路徑去炸 KeyError。
    """
    entry = _entry_for(st.session_state.get("username"), st.session_state.get("save_id"))
    if not entry:
        if require:
            st.info("還沒有選定存檔。請先到左側「① 存檔」頁建立或選擇一份存檔；"
                    "其他頁面不提供切換。", icon="📦")
            st.stop()
        return None
    if with_state:
        entry["state"] = SS.derive(entry["paths"], username=entry["username"])
    return entry


def render_picker(key="save_picker") -> dict | None:
    """「① 存檔」頁專用的存檔列：一列 chips ＋ 顯示 N/M／階段；點一下即切換。

    回傳目前選中的條目（含 derive 出來的 state）；一份存檔都沒有時回 None。
    """
    entries = list_saves()
    if not entries:
        st.info("目前沒有任何存檔。下面可以新建一份。", icon="📦")
        return None

    current = restore_session()
    if current is None:
        return None
    current_index = next((i for i, e in enumerate(entries)
                          if e["save_id"] == current["save_id"]
                          and e["username"] == current["username"]), 0)
    multi_user = len({e["username"] for e in entries}) > 1
    labels = [_save_label(e["username"], e["save_id"], multi_user) for e in entries]

    state = SS.derive(current["paths"], username=current["username"])
    mark = STAGE_MARKS.get(state.get("stage", ""), "")
    if mark:
        labels = [f"{label} {mark}" for label in labels]

    info_col, reset_col = st.columns([4, 1], vertical_alignment="center")
    with info_col:
        counts = state.get("counts") or {}
        detail = ""
        if counts.get("total"):
            detail = (f"｜卡片 {counts.get('cards_ok', 0)}/{counts['total']}"
                      f"｜素材 {counts.get('videos_ok', 0)}/{counts['total']}")
        st.caption(f"顯示 {len(entries)}/{len(entries)} 份存檔｜{state.get('stage_label', '')}{detail}")
    with reset_col:
        if st.button("重設", key=f"{key}_reset", width="stretch",
                     help="回到最新一份存檔，並清除「記住上次選擇」"):
            clear_last_save()
            activate(entries[0])
            st.rerun()

    picked = st.pills("存檔", options=labels, selection_mode="single",
                      default=labels[current_index], label_visibility="collapsed",
                      key=f"{key}_pills")
    if picked and picked != labels[current_index]:
        activate(entries[labels.index(picked)])
        st.rerun()

    current["state"] = state
    return current


def render_state_banner(entry) -> dict | None:
    """頁首「目前階段＋還缺什麼」。只顯示，不提供切換；只在需要看的頁面用。"""
    if not entry:
        return None
    state = SS.derive(entry["paths"], username=entry.get("username")) if entry.get("paths") else {}
    if not state:
        return None
    entry["state"] = state
    if state.get("stage_label"):
        st.markdown(f"**{state['stage_label']}**　{state.get('hint', '')}")
    if state.get("details"):
        st.caption("還缺：" + "；".join(state["details"]))
    if state.get("running"):
        st.warning("準備頁正在生成卡片／抓素材。期間剪輯頁的預覽會被鎖住，避免看到半套圖。", icon="⏳")
    return state
