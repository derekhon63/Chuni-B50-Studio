"""三服定數版本選擇器（基準＋對比 1＋對比 2）的共用元件。

原本這 ~100 行只存在於 Step 2（Generate_Pic_Resources.py）裡；新「準備」頁也要
同一份選擇，所以抽出來。兩邊共用同一組 session_state 鍵（version_ref／version_cmp1／
version_cmp2），在 Step 2 選好的版本，切到準備頁不用重選。

回傳值語義刻意與原本一致：只有「模板吃三服對比面板」且「至少選了兩版」時才回 list，
否則回 None —— 呼叫端據此決定要傳 version_columns 給生成函式還是走單一版面。
"""
from __future__ import annotations

import os

import streamlit as st

from utils import SaveState as SS
from utils.DataUtils import _load_optional_json
from utils.ImageUtils import positive_constant
from utils.PageUtils import (build_song_indexes, load_config, lookup_song_fields,
                             read_save_meta, record_levels)
from utils.Variables import (intl_music_info_path, jp_music_info_path,
                             music_info_path)

VERSION_LABELS = {"CN": "国服", "JP": "日服", "INT": "国际服"}
# 只有這兩個模板會畫「定数变动」三欄面板；其他模板選了對比也沒有欄位可放
VERSION_AWARE_THEMES = ("default", "custom_default")


def load_song_indexes():
    """三服曲庫索引。曲庫還沒載好時回 None（呼叫端要能處理「還不能選版本」）。"""
    try:
        return build_song_indexes(
            load_config(music_info_path, use_cache=True) or [],
            load_config(jp_music_info_path, use_cache=True) or [],
            _load_optional_json(intl_music_info_path) or [],
        )
    except Exception:
        return None


def version_coverage(songs, indexes):
    """每一服有幾首查得到定數。口徑必須與真正渲染時一致：CN 按 id、
    日服/國際服按曲名，不能這裡按曲名、下面按 id 各算一套。
    """
    stats = {"CN": 0, "JP": 0, "INT": 0}
    for item in songs or []:
        _, levels = lookup_song_fields(
            item.get("id"), item.get("song_name") or "",
            item.get("level_index"), indexes,
        )
        stored = record_levels(item)
        for key in stats:
            if positive_constant(levels.get(key) or stored.get(key)) is not None:
                stats[key] += 1
    return stats


def selected_versions():
    """目前三個選擇框的值（依序：基準、對比1、對比2，已去掉空值）。"""
    return [v for v in (st.session_state.get("version_ref"),
                        st.session_state.get("version_cmp1"),
                        st.session_state.get("version_cmp2")) if v]


def selection_token(save_paths):
    """這份存檔的版本選擇「屬於誰」的識別（沿用舊 Step 2 的 (username, save_id, region) 形狀）。"""
    region = read_region(save_paths)
    save_dir = os.path.dirname(save_paths.get("meta_file", ""))
    return (os.path.basename(os.path.dirname(save_dir)),
            os.path.basename(save_dir), region)


def selected_versions_for(save_paths):
    """session 裡目前的版本選擇——但只有當它確實屬於這份存檔時才回。

    頁首橫幅、側欄這種「沒有選擇器」的地方要用它：把上一份存檔留下的三個 session 鍵
    直接丟進 derive，會讓剛切過來的存檔莫名被判「版本組合換了 → 全部卡片過期」。
    """
    if st.session_state.get("_version_ref_sync_token") != selection_token(save_paths):
        return None
    return selected_versions() or None


def read_region(save_paths):
    meta = read_save_meta(save_paths.get("meta_file")) or {}
    region = meta.get("region")
    return region if region in ("CN", "INT", "JP") else ""


def render_version_picker(save_paths, *, key_prefix="", show_coverage=True) -> list | None:
    """畫出版本選擇器並回傳要交給生成函式的 version_columns（或 None）。

    key_prefix 給需要避開 widget 鍵衝突的頁面用；session_state 的資料鍵不分頁，
    這樣兩頁看到的是同一個選擇。
    """
    songs = SS.load_songs(save_paths)
    if not songs:
        st.info("這份存檔還沒有曲目資料，先在上一步完成建檔。", icon="ℹ️")
        return None
    indexes = load_song_indexes()
    if indexes is None:
        st.info("曲庫還沒載入完成，稍後再選版本（不影響已生成的卡片）。", icon="⏳")
        return None

    region = read_region(save_paths)
    stats = version_coverage(songs, indexes)
    total = len(songs)

    base_order = ["CN", "INT", "JP"]
    if region in base_order:
        base_order = [region] + [v for v in base_order if v != region]
    available = [v for v in base_order if stats[v] > 0]
    if not available:
        st.warning("這份存檔查不到任何一服的定數（曲庫或曲名對不上），只能走單一版面。", icon="⚠️")
        return None

    # 換存檔／換區服時把選擇撥回上次生成用的版本組合，避免帶著上一份存檔的選擇。
    # 一定要優先用 versions_manifest.json 記下的組合，而不是區服預設：session 一沒，
    # 只選基準版（單一版面）會讓 CardJobs 判定「版本版面變了」，把一份已經畫好的存檔
    # 全部重畫（實測：重整後準備頁顯示「本輪待重畫 50 張」，而內容其實沒變）。
    # token 沿用舊 Step 2 的 (username, save_id, region) 形狀：兩頁共用同一個 session
    # 鍵時，切換頁面才不會互相把選擇撥回預設。
    sync_token = selection_token(save_paths)
    if (st.session_state.get("_version_ref_sync_token") != sync_token
            or st.session_state.get("version_ref") not in available):
        stored = [v for v in SS.current_versions(save_paths) if v in available]
        if stored:
            seed_ref = stored[0]
            seed_cmp = (stored[1:3] + [None, None])[:2]
        else:
            seed_ref = region if region in available else available[0]
            seed_cmp = [None, None]
        st.session_state["version_ref"] = seed_ref
        st.session_state["version_cmp1"] = seed_cmp[0]
        st.session_state["version_cmp2"] = seed_cmp[1]
        st.session_state["_version_ref_sync_token"] = sync_token

    st.caption("首个基准版本必选，其余可选。每项服务器仅可分配给一个选择框。")
    col1, col2, col3 = st.columns(3)
    with col1:
        excluded = {st.session_state.get("version_cmp1"), st.session_state.get("version_cmp2")} - {None}
        st.selectbox("基准", [v for v in available if v not in excluded],
                     key="version_ref", format_func=lambda v: VERSION_LABELS[v],
                     help="用作比对基准的版本，必选。所有曲目以此版本的定数为基准进行对比。")
    with col2:
        excluded = {st.session_state.get("version_ref"), st.session_state.get("version_cmp2")} - {None}
        st.selectbox("对比 1", [None] + [v for v in available if v not in excluded],
                     key="version_cmp1",
                     format_func=lambda v: VERSION_LABELS[v] if v else "— 不对比 —",
                     help="可选，选择第二个版本与基准进行对比。")
    with col3:
        excluded = {st.session_state.get("version_ref"), st.session_state.get("version_cmp1")} - {None}
        st.selectbox("对比 2", [None] + [v for v in available if v not in excluded],
                     key="version_cmp2",
                     format_func=lambda v: VERSION_LABELS[v] if v else "— 不对比 —",
                     help="可选，选择第三个版本与基准进行对比。")

    chosen = selected_versions()
    if show_coverage and chosen:
        cols = st.columns(len(chosen))
        for index, version in enumerate(chosen):
            with cols[index]:
                missing = total - stats[version]
                if missing == 0:
                    st.success(f"✅ {VERSION_LABELS[version]}：全部有数据")
                else:
                    st.info(f"ℹ️ {VERSION_LABELS[version]}：{missing} 首缺失")

    if len(chosen) < 2:
        return None
    theme = SS.read_theme(save_paths)
    if theme not in VERSION_AWARE_THEMES:
        st.info("当前模板不是 default/custom_default，三服对比面板不会生效；"
                "如需对比请先切换模板。", icon="ℹ️")
        return None
    return chosen
