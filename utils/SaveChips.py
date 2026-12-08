"""全站共用的存檔列：頁面頂部一列 chips，取代七個頁面各自複製的「選存檔」下拉。

為什麼要共用（前端流程改造報告 §2 坑 1）：舊做法把「目前存檔」只放在 session_state，
頁面之間各貼一段下拉當備援，重新整理或換瀏覽器就退回只剩首頁，得重選一次。
這裡做三件事：
1. 一列 chips 顯示全部存檔（可帶階段標記），點一下就切換；
2. 選擇寫回 session_state，並持久化到 `b30_datas/.last_save.json`——
   browser refresh 後 session 沒了也能還原上次那份存檔；
3. 依 SaveState 的檔案事實顯示「顯示 N/M 份存檔」與目前階段的缺口。

UI 偏好：頂部一列 chips，不用下拉；保留「顯示 N/M」計數與重設按鈕。
"""
from __future__ import annotations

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

# 階段短標記：塞在 chip 標籤後面會太長，只在 caption 裡用中文全名
STAGE_MARKS = {
    "empty": "·",
    "uploaded": "①",
    "tuned": "②",
    "cards_ready": "🃏",
    "videos_ready": "🎬",
    "edited": "✂️",
    "exported": "✅",
}


def _save_label(username, save_id, multi_user=False):
    """chips 上的短標籤：日期＋時間，多用戶時前面帶用戶名。"""
    try:
        stamp = datetime.strptime(save_id, "%Y%m%d_%H%M%S")
        short = stamp.strftime("%m-%d %H:%M")
    except ValueError:
        short = save_id
    return f"{username} · {short}" if multi_user else short


def load_last_save() -> dict:
    """讀上次選的存檔（跨 browser refresh / 換瀏覽器都还在）。"""
    path = LAST_SAVE_FILE
    if not os.path.exists(path):
        return {}
    try:
        import json
        with open(path, "r", encoding="utf-8") as f:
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
    except Exception as exc:  # 寫不進去只影響自動還原，不影響本次操作
        print(f"[SaveChips] 記錄上次存檔失敗：{exc}")


def clear_last_save() -> None:
    try:
        if os.path.exists(LAST_SAVE_FILE):
            os.remove(LAST_SAVE_FILE)
    except OSError:
        pass


def list_saves():
    """列出全部存檔（新到舊）：[{"username","save_id","paths","state"}]。

    名稱不合 `YYYYmmdd_HHMMSS` 的目錄不算存檔（沿用 PathUtils.is_save_id 的口徑），
    否則 `backup` 這種手動目錄會讓日期格式化整排 ValueError。
    """
    if not os.path.isdir("b30_datas"):
        return []
    entries = []
    users = [d for d in sorted(os.listdir("b30_datas"))
             if os.path.isdir(get_user_base_dir(d))]
    for username in users:
        for save_id in get_user_versions(username):
            if not is_save_id(save_id):
                continue
            paths = get_data_paths(username, save_id)
            try:
                state = SS.derive(paths, username=username)
            except Exception as exc:
                # 單一存檔壞掉不能讓整條 chips 列消失
                print(f"[SaveChips] 存檔判定失敗 {username}/{save_id}: {exc}")
                state = None
            entries.append({"username": username, "save_id": save_id,
                            "paths": paths, "state": state})
    return entries


def resolve_current(entries, last_saved=None):
    """決定目前選哪一份：session → 上次記住的 → 最新一份。"""
    session_user = st.session_state.get("username")
    session_save = st.session_state.get("save_id")
    for entry in entries:
        if entry["username"] == session_user and entry["save_id"] == session_save:
            return entry
    last_saved = last_saved if last_saved is not None else load_last_save()
    for entry in entries:
        if (entry["username"] == last_saved.get("username")
                and entry["save_id"] == last_saved.get("save_id")):
            return entry
    return entries[0] if entries else None


def _apply_selection(entry, key_prefix=""):
    st.session_state.username = entry["username"]
    st.session_state.save_id = entry["save_id"]
    remember_last_save(entry["username"], entry["save_id"])
    # 換存檔要清掉那些「跟著上一份存檔」的頁面暫存，否則新存檔會沿用舊清單
    for stale_key in ("vc_missing_report", "vc_pending_scan", "viewing_data_loaded",
                      "viewing_b50_data", "processed_data"):
        st.session_state.pop(stale_key, None)


def render_save_bar(key="save_bar", *, allow_none=False, show_reset=True) -> dict | None:
    """畫出存檔列並回傳目前選中的存檔。

    回 {"username","save_id","paths","state"}；沒有任何存檔時回 None
    （allow_none=False 時直接 st.stop()，避免頁面在後半段才炸 KeyError）。
    """
    entries = list_saves()
    if not entries:
        st.info("目前沒有任何存檔。先到「存檔」頁上傳成績或建立一份。", icon="📦")
        if allow_none:
            return None
        st.stop()

    current = resolve_current(entries)
    multi_user = len({e["username"] for e in entries}) > 1
    labels = [_save_label(e["username"], e["save_id"], multi_user) for e in entries]
    current_index = entries.index(current)
    # session 裡沒有存檔時，直接把「上次的選擇」寫回去：其他頁面（舊頁 4-1/6）
    # 讀的是 session_state.username/save_id，不先寫回它們會判定成「未選存檔」
    if (st.session_state.get("save_id") != current["save_id"]
            or st.session_state.get("username") != current["username"]):
        _apply_selection(current, key)

    state = current["state"] or {}
    marks = STAGE_MARKS.get(state.get("stage", ""), "")
    if marks:
        labels = [f"{label} {marks}" for label in labels]

    picked = st.pills(
        "存檔",
        options=labels,
        selection_mode="single",
        default=labels[current_index],
        label_visibility="collapsed",
        key=f"{key}_pills",
    )
    if picked and picked != labels[current_index]:
        _apply_selection(entries[labels.index(picked)], key)
        st.rerun()

    info_col, reset_col = st.columns([4, 1], vertical_alignment="center")
    with info_col:
        counts = state.get("counts") or {}
        detail = ""
        if counts.get("total"):
            detail = (f"｜卡片 {counts.get('cards_ok', 0)}/{counts['total']}"
                      f"｜素材 {counts.get('videos_ok', 0)}/{counts['total']}")
        st.caption(f"顯示 {len(entries)}/{len(entries)} 份存檔｜{state.get('stage_label', '')}{detail}")
    with reset_col:
        if show_reset and st.button("重設", key=f"{key}_reset", width="stretch",
                                    help="回到最新一份存檔，並清除「記住上次選擇」"):
            clear_last_save()
            latest = entries[0]
            _apply_selection(latest, key)
            st.rerun()

    return {"username": current["username"], "save_id": current["save_id"],
            "paths": current["paths"], "state": state, "entries": entries}


def require_save(key="save_bar") -> dict:
    """頁面需要存檔時用這個：沒有存檔就停住，不要讓後半段去讀不存在的路徑。"""
    entry = render_save_bar(key, allow_none=False)
    assert entry is not None
    if not entry.get("paths"):
        st.warning("這份存檔的路徑解析不出來，請回到「存檔」頁確認。", icon="⚠️")
        st.stop()
    return entry


def render_state_banner(entry, *, show_details=True) -> dict | None:
    """頁首橫幅：目前階段 + 一句「還缺什麼」+ 具體缺口；生成中另給警告。

    回傳最新的 state（有現算就回現算的，避免呼叫端再 derive 一次）。
    """
    if not entry:
        return None
    state = entry.get("state") or {}
    paths = entry.get("paths")
    if paths:
        # chips 列可能已經是好幾秒前的推導；頁面要顯示的是「這一刻」的事實。
        # 版本組合也要傳：只在準備頁傳的話，其他頁的頁首永遠看不到「版本換了要重畫」。
        # 使用 selected_versions_for（會確認這組 session 選擇屬於這份存檔）。
        selected = None
        try:
            from utils.VersionPicker import selected_versions_for
            selected = selected_versions_for(paths)
        except Exception as exc:  # 版本模組載入失敗不該讓頁首整個消失
            print(f"[SaveChips] 讀取版本選擇失敗：{exc}")
        state = SS.derive(paths, username=entry.get("username"),
                          selected_versions=selected)
        entry["state"] = state

    stage = state.get("stage_label", "")
    hint = state.get("hint", "")
    if stage:
        st.markdown(f"**{stage}**　{hint}")
    if show_details and state.get("details"):
        st.caption("還缺：" + "；".join(state["details"]))
    if state.get("running"):
        st.warning("準備頁正在生成卡片／抓素材。期間剪輯頁的預覽會被鎖住，避免看到半套圖。", icon="⏳")
    return state
