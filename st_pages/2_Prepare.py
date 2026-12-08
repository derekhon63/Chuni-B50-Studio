"""準備頁：成績板卡片 ＋ 影片素材，一次按鈕把「還缺的東西」補齊。

為什麼要這一頁（前端流程改造報告 §3.3）：舊流程把「生成成績圖」與「搜片／下載」拆在兩個
頁面，靠標了「下一步」的按鈕串起來；中途失敗要自己回上一頁、狀況散在兩個頁面。這裡改成
一個佇列：按一次就按每首的實際狀態（缺卡就畫卡、無配源就搜、有配源就下載、已快取就跳過）
逐首補齊，並把逐首結果寫回 save_manifest.json，中斷後再按一次就是續跑。

Streamlit 紀律：控件只能在主執行緒碰。兩個背景 worker 只更新共用計數器與結果佇列，
主迴圈用 `while` 輪詢更新 `st.progress`／狀態列；worker 一端完全不 import/呼叫 st。
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime

import streamlit as st

from utils import SaveChips, SaveState as SS, ThemeJobs, VersionPicker
from utils.CardJobs import plan_card_jobs, run_card_jobs
from utils.ImageUtils import save_version_selection
from utils.PathUtils import load_config, read_global_config
from utils.PrepareJobs import run_video_jobs
from utils.fetch_settings import init_downloader, settings_fingerprint, settings_from_config

# 抓片預設並行度：搜尋有平台限流，B 站 1 路就夠；這裡交給使用者在舊頁調過就沿用不到，
# 所以取保守值 4（與 3_Confirm_Videos 的「同時下載幾首」預設一致）
VIDEO_THREADS = 4
CARD_THREADS = 8


# ---------- 逐首結果 → manifest ----------


def _manifest_payload(results):
    """把任務層結果翻成 record_song_results 要的格式。

    成功（含 skipped）把 reason 清空：舊的失敗原因要能被這次成功覆蓋掉，否則「問題清單」
    會一直顯示已經修好的舊帳。失敗才寫原因，供「只重跑失敗項」與事後排查。
    """
    payload = {}
    for item in results:
        key = item.get("key")
        if not key:
            continue
        ok = item.get("status") in ("ok", "skipped")
        payload[key] = {"status": "ok" if ok else "failed",
                        "reason": "" if ok else (item.get("reason") or "未知原因")}
    return payload


def _failed_from_manifest(save_paths):
    """上次失敗的曲目（卡片／素材分開）。

    以 manifest 的 `card`/`video` == "failed" 為準；另外容忍「狀態被重新推導成 missing
    但 reason 還在」的舊帳（SaveState.refresh_manifest 只保留原因、狀態照檔案事實重算）。
    """
    manifest = SS.load_manifest(save_paths)
    entries = manifest.get("songs") or {}
    cards, videos = [], []
    for key, item in entries.items():
        item = item or {}
        if item.get("card") == "failed" or (
                item.get("reason") and item.get("card") in ("missing", "stale", "pending")):
            cards.append(key)
        if item.get("video") == "failed" or (
                item.get("reason") and item.get("video") in ("missing", "stale", "no_source", "pending")):
            videos.append(key)
    return cards, videos


# ---------- 背景 worker 與主迴圈的共用板 ----------


class _QueueBoard:
    """兩個背景 worker 與主執行緒之間唯一的通道：只有數字、字串與 dict，沒有 Streamlit 物件。"""

    def __init__(self, card_total, video_total):
        self.lock = threading.Lock()
        self.card_total = card_total
        self.video_total = video_total
        self.card_done = 0
        self.video_done = 0
        self.card_ok = self.card_skip = self.card_fail = 0
        self.video_ok = self.video_skip = self.video_fail = 0
        self.card_finished = card_total == 0
        self.video_finished = video_total == 0
        self.card_error = ""
        self.video_error = ""
        self.last_card = ""
        self.last_video = ""
        self.pending_card = []
        self.pending_video = []
        self.failures = []  # [(kind, key, reason)]

    def push(self, kind, done, key, status, reason):
        with self.lock:
            if kind == "card":
                self.card_done = max(self.card_done, int(done or 0))
                self.last_card = f"{key}：{status}" + (f"（{reason}）" if reason else "")
                if status == "failed":
                    self.card_fail += 1
                    self.failures.append(("card", key, reason))
                elif status == "skipped":
                    self.card_skip += 1
                else:
                    self.card_ok += 1
                self.pending_card.append({"key": key, "status": status, "reason": reason})
            else:
                self.video_done = max(self.video_done, int(done or 0))
                self.last_video = f"{key}：{status}" + (f"（{reason}）" if reason else "")
                if status == "failed":
                    self.video_fail += 1
                    self.failures.append(("video", key, reason))
                elif status == "skipped":
                    self.video_skip += 1
                else:
                    self.video_ok += 1
                self.pending_video.append({"key": key, "status": status, "reason": reason})

    def finish(self, kind, error=""):
        with self.lock:
            if kind == "card":
                self.card_finished = True
                self.card_error = error
            else:
                self.video_finished = True
                self.video_error = error

    def drain(self):
        """取走「這次尚未落盤」的結果並回一份快照；主執行緒據此更新 UI／manifest。"""
        with self.lock:
            snapshot = {
                "card_results": self.pending_card,
                "video_results": self.pending_video,
                "card_done": self.card_done,
                "video_done": self.video_done,
                "card_ok": self.card_ok,
                "card_skip": self.card_skip,
                "card_fail": self.card_fail,
                "video_ok": self.video_ok,
                "video_skip": self.video_skip,
                "video_fail": self.video_fail,
                "card_finished": self.card_finished,
                "video_finished": self.video_finished,
                "card_error": self.card_error,
                "video_error": self.video_error,
                "last_card": self.last_card,
                "last_video": self.last_video,
                "finished_all": self.card_finished and self.video_finished,
            }
            self.pending_card = []
            self.pending_video = []
            return snapshot

    def summary(self):
        with self.lock:
            return {
                "cards": {"total": self.card_total, "ok": self.card_ok,
                          "skipped": self.card_skip, "failed": self.card_fail,
                          "error": self.card_error},
                "videos": {"total": self.video_total, "ok": self.video_ok,
                           "skipped": self.video_skip, "failed": self.video_fail,
                           "error": self.video_error},
                "failures": [{"kind": k, "key": key, "reason": reason}
                             for k, key, reason in self.failures[:30]],
            }


def _card_worker(board, save_paths, songs, version_columns, force):
    try:
        run_card_jobs(
            save_paths, songs, version_columns=version_columns, force=force,
            threads=CARD_THREADS,
            progress_cb=lambda done, total, key, status, reason:
                board.push("card", done, key, status, reason),
        )
    except Exception as exc:  # noqa: BLE001 - 執行緒不能把例外丟給人看，收成狀態列
        board.finish("card", f"卡片任务异常：{exc}")
        return
    board.finish("card")


def _video_worker(board, save_paths, songs, dl_instance, settings):
    try:
        run_video_jobs(
            save_paths, songs, dl_instance=dl_instance, settings=settings,
            threads=VIDEO_THREADS,
            progress_cb=lambda done, total, key, status, reason:
                board.push("video", done, key, status, reason),
        )
    except Exception as exc:  # noqa: BLE001
        board.finish("video", f"素材任务异常：{exc}")
        return
    board.finish("video")


def _prepare_downloader():
    """建下載器（可能聯網查登入狀態，所以只在真的要抓片時做）。沿用同一份設定就不重建。"""
    try:
        settings = settings_from_config(read_global_config())
    except Exception as exc:  # noqa: BLE001 - 讀不到設定就讓素材任務逐首記失敗
        return None, None, f"读取抓取设置失败：{exc}"
    fingerprint = settings_fingerprint(settings)
    if (st.session_state.get("prepare_downloader") is not None
            and st.session_state.get("prepare_downloader_fp") == fingerprint):
        return st.session_state.prepare_downloader, settings, ""
    try:
        dl_instance = init_downloader(settings)
    except Exception as exc:  # noqa: BLE001
        return None, settings, f"下载器初始化失败：{exc}"
    if dl_instance is None:
        return None, settings, "下载器初始化失败：请到设置页确认抓取来源"
    st.session_state.prepare_downloader = dl_instance
    st.session_state.prepare_downloader_fp = fingerprint
    return dl_instance, settings, ""


def _summary_text(summary):
    parts = []
    cards = summary["cards"]
    if cards["total"]:
        parts.append(f"卡片 成功 {cards['ok']}／跳过 {cards['skipped']}／失败 {cards['failed']}")
    videos = summary["videos"]
    if videos["total"]:
        parts.append(f"素材 成功 {videos['ok']}／跳过 {videos['skipped']}／失败 {videos['failed']}")
    return "；".join(parts) or "没有需要产出的项目"


# ---------- 佇列執行（主執行緒；唯一的 Streamlit 操作者） ----------


def _run_queue(save_paths, songs, version_columns, area, *, username,
               force=False, retry_failed=False):
    """跑一輪產出。card 與 video 各一個背景執行緒，主迴圈輪詢更新進度並逐首落盤。"""
    if SS.is_running(save_paths, (SS.load_manifest(save_paths) or {}).get("run")):
        st.warning("另一轮产出还在进行（或上次异常退出未满 15 分钟）。等它结束，"
                   "或先到旧页面确认没有后台任务再试。", icon="⏳")
        return

    card_songs = list(songs)
    video_songs = list(songs)
    force_cards = bool(force)

    if not retry_failed and not force_cards:
        # 「续跑」要补的是 dirty（缺卡 ＋ 過期），不只是缺卡。改了分數或模板之後卡片檔案
        # 還在磁碟上，但內容已經對不上（改造報告 §5：「只重做 dirty 與 failed」）。
        # 過期的卡片必須覆蓋寫入，所以這條路徑一律 force —— 只 force 這幾首，不是全部。
        current = SS.derive(save_paths, username=username,
                            selected_versions=version_columns)
        dirty_keys = set(current["lists"]["cards_missing"]) | set(current["lists"]["cards_stale"])
        if dirty_keys:
            by_key = {SS.song_key(song, index): song for index, song in enumerate(songs)}
            card_songs = [by_key[key] for key in by_key if key in dirty_keys]
            force_cards = True
        else:
            card_songs = []

    if retry_failed:
        card_keys, video_keys = _failed_from_manifest(save_paths)
        by_key = {SS.song_key(song, index): song for index, song in enumerate(songs)}
        card_songs = [by_key[key] for key in card_keys if key in by_key]
        video_songs = [by_key[key] for key in video_keys if key in by_key]
        missing = [key for key in card_keys + video_keys if key not in by_key]
        if not card_songs and not video_songs:
            st.info("manifest 里没有上次失败的曲目，不用重跑。", icon="✅")
            return
        if missing:
            st.caption(f"另有 {len(missing)} 条失败记录在当前曲目清单里找不到（可能删过曲目），已忽略。")
        # 重跑失败项就是要重画：不必等使用者再勾「强制重画」
        force_cards = True

    if not card_songs and not video_songs:
        st.info("没有需要处理的项目。", icon="✅")
        return

    dl_instance = None
    settings = None
    dl_error = ""
    # 只有真的要抓片才初始化下載器（初始化可能花幾秒甚至聯網）
    if video_songs:
        with st.spinner("正在准备下载器…"):
            dl_instance, settings, dl_error = _prepare_downloader()

    board = _QueueBoard(len(card_songs), len(video_songs))
    SS.begin_run(save_paths, "prepare", len(card_songs) + len(video_songs))

    threads = []
    if card_songs:
        threads.append(threading.Thread(
            target=_card_worker,
            args=(board, save_paths, card_songs, version_columns, force_cards),
            daemon=True,
            name="prepare-cards",
        ))
    if video_songs:
        threads.append(threading.Thread(
            target=_video_worker,
            args=(board, save_paths, video_songs, dl_instance, settings or {}),
            daemon=True,
            name="prepare-videos",
        ))
    for thread in threads:
        thread.start()

    with area:
        st.markdown("**本轮进度**")
        progress_bar = st.progress(0.0, text="已开始…")
        card_slot = st.empty()
        video_slot = st.empty()
        run_slot = st.empty()
        if dl_error:
            st.warning(dl_error, icon="⚠️")

        total_all = len(card_songs) + len(video_songs)
        last_heartbeat = time.time()
        last_heartbeat_done = 0
        snapshot = board.drain()
        try:
            while True:
                snapshot = board.drain()

                # 逐首落盤：中斷／當掉之後，「重跑失败项」才有依据
                if snapshot["card_results"]:
                    SS.record_song_results(
                        save_paths, _manifest_payload(snapshot["card_results"]), "card")
                if snapshot["video_results"]:
                    SS.record_song_results(
                        save_paths, _manifest_payload(snapshot["video_results"]), "video")

                done_all = snapshot["card_done"] + snapshot["video_done"]
                progress_bar.progress(
                    min(done_all / total_all, 1.0) if total_all else 1.0,
                    text=(f"卡片 {snapshot['card_done']}/{board.card_total}"
                          f"｜素材 {snapshot['video_done']}/{board.video_total}"),
                )
                if board.card_total:
                    card_slot.markdown(
                        f"卡片：成功 {snapshot['card_ok']}／跳过 {snapshot['card_skip']}"
                        f"／失败 {snapshot['card_fail']}"
                        + (f"　·　{snapshot['last_card']}" if snapshot["last_card"] else ""))
                if board.video_total:
                    video_slot.markdown(
                        f"素材：成功 {snapshot['video_ok']}／跳过 {snapshot['video_skip']}"
                        f"／失败 {snapshot['video_fail']}"
                        + (f"　·　{snapshot['last_video']}" if snapshot["last_video"] else ""))
                run_slot.caption(
                    "素材抓取失败不会挡住剪辑：可以先剪，导出时缺素材的曲目会被逐条拦下。")

                now = time.time()
                if now - last_heartbeat >= 2 or done_all - last_heartbeat_done >= 5:
                    # 心跳：剪輯頁看到 run 旗標就知道還有人在產，太久沒心跳會自動解鎖；
                    # 每 2 秒或每 5 首寫一次，網路慢時也不會讓鎖過期
                    SS.update_run(
                        save_paths, done=done_all,
                        card_done=snapshot["card_done"], video_done=snapshot["video_done"],
                        card_total=board.card_total, video_total=board.video_total,
                    )
                    last_heartbeat = now
                    last_heartbeat_done = done_all

                if snapshot["finished_all"]:
                    break
                time.sleep(0.2)
        finally:
            for thread in threads:
                thread.join(timeout=30)
            # 迴圈最後一次 drain 之後可能還有尾巴（worker 剛 finish）
            tail = board.drain()
            if tail["card_results"]:
                SS.record_song_results(
                    save_paths, _manifest_payload(tail["card_results"]), "card")
            if tail["video_results"]:
                SS.record_song_results(
                    save_paths, _manifest_payload(tail["video_results"]), "video")

    # 版本布局記錄（與 Step 2 舊頁同一步）：寫不進去只影響下次是否重畫，不擋這次結果
    if card_songs:
        try:
            save_version_selection(save_paths["image_dir"], version_columns)
        except Exception as exc:  # noqa: BLE001
            st.warning(f"版本布局记录写入失败（下次会重复生成卡片）：{exc}", icon="⚠️")

    summary = board.summary()
    if summary["cards"]["error"]:
        st.error(summary["cards"]["error"], icon="❌")
    if summary["videos"]["error"]:
        st.error(summary["videos"]["error"], icon="❌")

    SS.refresh_manifest(save_paths, username=username,
                        selected_versions=version_columns)
    # refresh 會把逐首狀態按檔案事實重算（failed 的曲目通常沒有產物 → missing），
    # 再補一次失敗標記，否則「只重跑失敗項」下次找不到是誰失敗。
    for kind in ("card", "video"):
        failed = {}
        for item in summary["failures"]:
            if item["kind"] == kind:
                failed[item["key"]] = {"status": "failed", "reason": item["reason"]}
        if failed:
            SS.record_song_results(save_paths, failed, kind)

    summary_payload = dict(summary)
    summary_payload.update({"kind": "prepare",
                            "at": datetime.now().isoformat(timespec="seconds"),
                            "retry_failed": bool(retry_failed),
                            "force_cards": force_cards,
                            "versions": list(version_columns or [])})
    SS.end_run(save_paths, summary_payload)

    st.session_state["prepare_last_summary"] = _summary_text(summary)
    # 重跑一次讓頁首階段／問題清單換成「剛剛這輪之後」的事實
    st.rerun()


# ---------- 頁面 ----------


def _open_settings(step: str, tool_page: str = "") -> None:
    """開「⚙ 設定」彈窗，跳到指定步驟，並可順便展開某個內嵌工具。

    使用者要求（2026-12-08）：設定＝詳細版的步驟，進階工具內嵌在各步驟底下。
    設定彈窗由 st_app 的側欄按鈕繪製，所以頁面只能先寫 session 再 rerun，
    由 st_app 在下一輪把它消費掉、打開彈窗。
    """
    st.session_state["settings_view"] = step
    if tool_page:
        st.session_state["settings_open_tool"] = tool_page
    st.session_state["open_settings_requested"] = True
    st.rerun()


st.title("准备：成绩板与素材")

# 存檔只在「① 存檔」頁切換；這裡只讀目前存檔（重整後由 st_app 從 last_save 還原）
entry = SaveChips.current_save()
save_paths = entry["paths"]
state = SaveChips.render_state_banner(entry) or SS.derive(
    save_paths, username=entry.get("username"))

songs = SS.load_songs(save_paths)
if not songs:
    st.warning("这份存档还没有曲目数据，先完成建档（上传成绩或生成配置）。", icon="⚠️")
    st.stop()

# 上一輪跑完的摘要：st.rerun() 會清掉 st.toast 之外的東西，存在 session 裡撐過一次
if st.session_state.get("prepare_last_summary"):
    st.success(f"上一轮产出完成：{st.session_state.pop('prepare_last_summary')}", icon="✅")


# ===== 區塊①：模板與分數 =====
st.divider()
st.subheader("① 模板与分数")
try:
    style_data = load_config(save_paths["custom_style"]) if os.path.exists(
        save_paths.get("custom_style", "")) else {}
    theme = style_data.get("themes", "") if isinstance(style_data, dict) else ""
except Exception:  # noqa: BLE001 - 樣式檔壞掉不該讓人看不到準備頁
    theme = ""

# custom_default 這種前綴是「可編輯模式」的標記，選模板時對回基礎模板名
base_theme = theme[7:] if str(theme).startswith("custom_") else str(theme)

info_cols = st.columns([1, 1, 2])
with info_cols[0]:
    st.metric("当前模板", theme or "未设置")
with info_cols[1]:
    st.metric("曲目数", f"{len(songs)} 首")
with info_cols[2]:
    stored_versions = SS.current_versions(save_paths)
    st.metric("版本对比", " / ".join(stored_versions) if stored_versions else "单一版面")

# --- 模板：在這裡直接換，不用跳去樣式編輯器 ---
theme_names = ThemeJobs.list_available_themes()
default_theme = base_theme if base_theme in theme_names else theme_names[0]
picked_theme = st.pills(
    "模板", options=theme_names, selection_mode="single", default=default_theme,
    key="prepare_theme_pick",
    help="选一个模板；按下面的按钮就会套用到这份存档，已生成的成绩板会用新模板重画。")
theme_pending = bool(picked_theme) and picked_theme != base_theme
apply_col, hint_col = st.columns([1, 3], vertical_alignment="center")
with apply_col:
    if st.button(f"套用「{picked_theme}」" if picked_theme else "套用模板",
                 key="prepare_apply_theme", type="primary" if theme_pending else "secondary",
                 disabled=not theme_pending, width="stretch",
                 help="复制模板到存档（旧样式先备份成 .bak），已生成过成绩板就用新模板重画"):
        _slot = st.empty()
        with _slot.container():
            _bar = st.progress(0.0, text="正在套用模板…")

            def _on_theme_progress(done, total):
                _bar.progress(min(1.0, done / max(1, total)),
                              text=f"正在用新模板重画成绩板 {done}/{total}")

            _res = ThemeJobs.apply_and_regen(save_paths, picked_theme,
                                             progress_cb=_on_theme_progress)
            _bar.empty()
        if not _res.get("ok"):
            st.error(f"套用模板失败：{_res.get('message') or _res.get('error')}", icon="❌")
        elif _res.get("regen") and not _res.get("failed"):
            st.toast(f"已套用「{picked_theme}」，并用新模板重画 {_res['regen']} 张成绩板", icon="✅")
            st.rerun()
        elif _res.get("regen"):
            st.warning(f"已套用模板，重画 {_res['regen']} 张，另有 {_res['failed']} 张失败（详见日志）",
                       icon="⚠️")
        else:
            st.toast(f"已套用「{picked_theme}」；这份存档还没生成过卡片，产出一轮就会用新模板", icon="✅")
            st.rerun()
with hint_col:
    if theme_pending:
        st.caption(f"「{picked_theme}」还没套用：按左边按钮会写入存档并重画已生成的卡片。")
    elif picked_theme:
        st.caption(f"「{picked_theme}」就是目前使用的模板。")

# 所選模板的能力表：皮膚自己在 assets/themes/<模板>.json 宣告「會畫什麼／能改什麼」，
# 換模板就看該模板的宣告，不寫死在頁面裡。
with st.container(border=True):
    st.markdown(f"**{picked_theme or base_theme} 模板：有什么 / 没什么**"
                f"（宣告在 assets/themes/{picked_theme or base_theme}.json）")
    _caps_lines = ThemeJobs.capabilities_lines(picked_theme or base_theme)
    if _caps_lines:
        for _line in _caps_lines:
            st.markdown(f"- {_line}")
    else:
        st.caption("这个模板没有宣告能力说明（缺 capabilities 欄位）。")

version_columns = VersionPicker.render_version_picker(save_paths, key_prefix="prepare")
if version_columns:
    changed = [str(v) for v in version_columns] != [str(v) for v in stored_versions]
    st.caption("卡片会按 " + "／".join(version_columns) + " 三服定数版面生成。"
               + ("版本组合与上次记录不同，下一轮生成会自动重画全部卡片。" if changed else ""))
elif stored_versions:
    st.caption(f"上次生成用的是 {'／'.join(stored_versions)} 版面；当前模板/选择不启用三服面板，"
               "下一轮生成会改回单一版面（等同于重画）。")

# 拿到版本選擇後重推一次：卡片是否過期取決於「現在選的版本組合」與「上次真的畫了哪幾版」，
# 只用頁首那份（沒有 UI 選擇）推導會少算這一條。這份 state 供下面兩個區塊使用。
state = SS.derive(save_paths, username=entry.get("username"),
                  selected_versions=version_columns) or state

style_cols = st.columns(2)
with style_cols[0]:
    if st.button("進階樣式編輯（座標／顏色）", key="prepare_edit_style", width="stretch",
                 help="換模板用上面的 chips 就好；要調座標、顏色、字號才進樣式編輯器（在設定彈窗內開啟）"):
        _open_settings("step:edit", "st_pages/Custom_Video_Style.py")
with style_cols[1]:
    if st.button("改 B50 分数", key="prepare_edit_scores", width="stretch",
                 help="到 Best50 数据编辑器改分數／曲目（在設定彈窗內開啟）；改完回来重画即可套用"):
        _open_settings("step:setup", "st_pages/Make_Custom_Save.py")


# ===== 區塊②：一鍵產出佇列 =====
st.divider()
st.subheader("② 一键产出")
counts = state["counts"]
# 本輪實際會重畫的卡片數：權威來源是 CardJobs 的預掃（它包含「版本版面變了 → 全部重畫」），
# 不能只看 derive 的「缺卡＋過期」——換版本時那邊是 0、實際會重畫全部 50 張，
# 兩個數字打架比不顯示更糟。
preview = plan_card_jobs(save_paths, songs, version_columns=version_columns, force=False)
pending_cards = len(preview["to_generate"])
stale_count = len(state["lists"]["cards_stale"])
count_cols = st.columns(4)
with count_cols[0]:
    st.metric("卡片就绪", f"{counts['cards_ok']}/{counts['total']}")
with count_cols[1]:
    st.metric("本轮待重画", pending_cards,
              help="缺卡 ＋ 過期 ＋（版本版面與上次不同時的全部卡片）")
with count_cols[2]:
    st.metric("素材就绪", f"{counts['videos_ok']}/{counts['total']}")
with count_cols[3]:
    st.metric("无来源", counts["no_source"])

if state.get("running"):
    st.warning("manifest 显示上一轮产出还在进行（或异常退出未满 15 分钟）；等它结束后再按。",
               icon="⏳")

force_cards = st.checkbox(
    "强制重画全部卡片（忽略已存在的底图）", value=False, key="prepare_force_cards",
    help="等同于旧页面的「强制重新生成」：换过模板、改过分數却已生成过底图时用。")

action_cols = st.columns(2)
with action_cols[0]:
    run_all_clicked = st.button("一键产出（续跑）", key="prepare_run_all", type="primary",
                                width="stretch",
                                help="按每首当前状态补：缺卡或过期就重画、无配源就搜、有配源就下载、已缓存就跳过")
with action_cols[1]:
    retry_clicked = st.button("只重跑失败项", key="prepare_retry_failed", width="stretch",
                              help="只重做 save_manifest.json 里上次失败的曲目（卡片与素材各自判断）")
st.caption("卡片与素材会同时跑。素材抓取失败不挡剪辑：可以先去做剪辑，缺素材的曲目在导出时会被拦下。")

last_run = (SS.load_manifest(save_paths) or {}).get("last_run") or {}
if last_run:
    st.caption(f"上次执行：{last_run.get('kind', '')} · {last_run.get('at', '')}")

# 預掃結果與上面「本轮待重画」是同一次計算，這裡只把它講清楚（尤其換版本時會全部重畫）
if preview["force"]:
    st.caption(f"卡片预扫：版本版面与上次不同，本轮会重画全部 {pending_cards} 张"
               f"（不是只补缺卡；换模板后重画也是同理）。")
else:
    st.caption(f"卡片预扫：缺 {len(state['lists']['cards_missing'])} 张、过期 {stale_count} 张、"
               f"沿用 {len(preview['existing'])} 张")

queue_area = st.container()


# ===== 區塊③：問題清單 =====
st.divider()
st.subheader("③ 问题清单")
problem_cols = st.columns(4)
with problem_cols[0]:
    st.metric("缺卡", len(state["lists"]["cards_missing"]))
with problem_cols[1]:
    st.metric("卡片过期", len(state["lists"]["cards_stale"]))
with problem_cols[2]:
    st.metric("缺素材", len(state["lists"]["videos_missing"]))
with problem_cols[3]:
    st.metric("无来源", len(state["lists"]["no_source"]))

problem_retry_clicked = False
with st.container(border=True):
    if state["details"]:
        st.markdown("**还缺什么**")
        for line in state["details"]:
            st.write(f"- {line}")
    else:
        st.success("这张清单是空的：卡片与素材都齐了。", icon="✅")

    failed_cards, failed_videos = _failed_from_manifest(save_paths)
    # 同一首可能卡片與素材都失敗，只列一次（先卡片後素材，順序固定）
    failed_keys = list(dict.fromkeys(failed_cards + failed_videos))
    if failed_keys:
        st.error(f"上次运行有 {len(failed_keys)} 条失败记录：", icon="❌")
        songs_by_key = {SS.song_key(song, index): song for index, song in enumerate(songs)}
        manifest_songs = (SS.load_manifest(save_paths) or {}).get("songs") or {}
        for shown, key in enumerate(failed_keys[:10], start=1):
            song = songs_by_key.get(key) or {}
            entry = manifest_songs.get(key) or {}
            # 卡片與素材的失敗原因分開顯示（manifest 逐類記 card_reason/video_reason）：
            # 共用一個 reason 時，素材後來成功會把卡片的失敗原因洗掉。
            reasons = []
            if key in failed_cards and entry.get("card_reason"):
                reasons.append(f"卡片：{entry['card_reason']}")
            if key in failed_videos and entry.get("video_reason"):
                reasons.append(f"素材：{entry['video_reason']}")
            reason = "；".join(reasons) or entry.get("reason") or "原因未记录"
            st.write(f"- `{key}` {song.get('song_name', '')}：{reason}")
        if len(failed_keys) > 10:
            st.caption(f"还有 {len(failed_keys) - 10} 条未列出。")
        problem_retry_clicked = st.button(
            "重跑失败项", key="prepare_retry_failed_problems", width="stretch",
            help="只重做上面这些失败的曲目")
    else:
        st.caption("没有上次失败的记录。")

    missing_cards = state["lists"]["cards_missing"] + state["lists"]["cards_stale"]
    if missing_cards:
        with st.expander(f"待生成卡片 {len(missing_cards)} 首"):
            st.write("、".join(str(key) for key in missing_cards[:30]))
    if state["lists"]["no_source"]:
        with st.expander(f"没有配源的曲目 {len(state['lists']['no_source'])} 首（可到旧页面手动配源）"):
            st.write("、".join(str(key) for key in state["lists"]["no_source"][:30]))


# ===== 底部：進階入口（人工校對用；已內嵌進設定彈窗，不再是獨立頁面） =====
st.divider()
st.caption("进阶：人工校对入口（已内嵌进「⚙ 设定 → 进阶工具」，不再另开页面）")
link_cols = st.columns(2)
with link_cols[0]:
    if st.button("生成 Best50 图 / 查看数据", key="prepare_open_gen_pic",
                 icon=":material/photo_library:", width="stretch"):
        _open_settings("step:prepare", "st_pages/Generate_Pic_Resources.py")
with link_cols[1]:
    if st.button("搜索、检查和下载视频", key="prepare_open_confirm",
                 icon=":material/video_settings:", width="stretch"):
        _open_settings("step:prepare", "st_pages/3_Confirm_Videos.py")


# ===== 按鈕處理放最後：先把整頁 UI 長出來，執行中的進度才不會蓋掉下面的清單 =====
if run_all_clicked or retry_clicked or problem_retry_clicked:
    _run_queue(
        save_paths, songs, version_columns, queue_area,
        username=entry.get("username"),
        force=force_cards,
        retry_failed=retry_clicked or problem_retry_clicked,
    )

