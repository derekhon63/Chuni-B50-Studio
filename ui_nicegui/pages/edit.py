"""③ 剪輯：照舊版排版的剪輯工作台。

頁面順序照 `st_pages/4_Edit_Video_Content.py`：
  頂部狀態條 → B50 版本 → 響應式工作區（窄版單欄；≥1180px 左監視器／右檢查器＋橫跨時間軸）
  → 進階／危險區域

為什麼不照 Streamlit 的交互：舊頁每次改動都 `st.rerun()` 整頁重畫；這裡
- 拖曳／剪開時間軸 → JS 直接 POST `/api/edit/event`（core 判定＋寫檔），元件就地更新；
- 選取變化由 0.6 秒輪詢同步到監視器標題列與檢查器；
- 改時長／換來源直接呼叫 core 存檔層入口，寫回後只重畫需要的區塊。

**舞台為什麼不在 `panels.refresh()` 裡（SOP P2／暗雷一）**：
`<video id="pl-video">` 一旦被 refreshable 包住，每次選取變化（含連播自動換段）
都會砍掉重建，影片在換段瞬間黑屏中斷。現在版面骨架只在頁面建構時搭一次
（`edit_player.monitor_card`），輪詢只刷新四個「可刷新把手」：
`top_panels`（狀態條／版本）、`monitor.header`（標題列）、`monitor.source`（Source tab）、
`inspector_panel`（右檢查器）。舞台元素從頭到尾只有一個。

Program 監視器的圖層全部照 `/api/player/payload` 既有欄位疊，入出點與播放控制都在
`web/components/player.js`；頁面這邊只渲染骨架並在選取變化時叫播放器換段
（`chugenSelectIfChanged` 會比對頁面側最後一次載入的段落，同一段不重複 load）。
"""
from __future__ import annotations

import inspect
import json

from nicegui import ui

from core import clip_edit_ops, frontend_assets
from ui_nicegui import i18n, shell, widgets
from ui_nicegui.pages import edit_panels, edit_player

TIMELINE_JS = r"""
window.__chugenToast = function (message) {
  var text = String(message == null ? '' : message);
  if (!text) return false;
  try {
    if (window.Quasar && window.Quasar.Notify) {
      window.Quasar.Notify.create({ message: text, type: 'negative', position: 'top', timeout: 5000 });
      return true;
    }
  } catch (err) { /* 沒有 Quasar 就走下面的 DOM 提示 */ }
  var host = document.getElementById('chugen-toast');
  if (!host) {
    host = document.createElement('div');
    host.id = 'chugen-toast';
    host.style.cssText = 'position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:9999;padding:8px 14px;border-radius:6px;background:#b91c1c;color:#fff;font-size:13px;box-shadow:0 4px 12px rgba(0,0,0,.25);';
    document.body.appendChild(host);
  }
  host.textContent = text;
  host.style.display = 'block';
  clearTimeout(window.__chugenToastTimer);
  window.__chugenToastTimer = setTimeout(function () { host.style.display = 'none'; }, 5000);
  return true;
};
window.chugenUpdateTimeline = async function (payload) {
  if (window.chugenTimeline && payload) window.chugenTimeline.update(payload);
};
// 選取同步：先用播放器目前段比對，同一段不重複 load（避免輪詢把連播換好的影片再重載）。
window.chugenSelectIfChanged = function (section, idx) {
  var wantSection = String(section || 'main'), wantIdx = Number(idx == null ? 0 : idx);
  var player = window.chugenPlayer;
  if (player && player.current) {
    var cur = player.current();
    if (cur && cur.section === wantSection && Number(cur.idx) === wantIdx) return false;
  }
  window.__chugenSelKey = wantSection + ':' + wantIdx;
  if (player && player.load) player.load(wantSection, wantIdx);
  return true;
};
"""

RTE_GLUE_JS = r"""
/* 富文本編輯器 ←→ core 的膠水（③ 剪輯頁專用；掛載點與 data 由 edit_rte_panel 組）。
   回寫走 `/api/edit/text`（文字）與 `/api/edit/style`（樣式），兩條端點都只回 HTTP 200，
   所以一律看 body.ok，不看 HTTP 狀態。
   成功才動畫面：狀態列寫「已保存 HH:MM:SS」、段說明列就地換字、重抓左側監視器圖層；
   失敗只把 message 寫進狀態列（不 throw、不寫錯誤級 console 訊息；驗收會查 console 錯誤數）。
   整段只有「賦值」，沒有 top-level return（`ui.run_javascript` 會把代碼包進函式執行）。 */
function rteText(key, vars) {
  var tpl = (window.__chugenEditText || {})[key] || '';
  return String(tpl).replace(/\{(\w+)\}/g, function (_, name) {
    return (vars && vars[name] != null) ? String(vars[name]) : '';
  });
}
window.chugenRteStatus = function (text, bad) {
  var el = document.getElementById('rte-status');
  if (!el) return false;
  el.textContent = String(text == null ? '' : text);
  el.classList.toggle('rte-status-bad', !!bad);
  return true;
};

window.chugenRteMarkSaved = function (text) {
  var markers = window.__chugenRteMarkers;
  if (!markers || typeof markers.markSaved !== 'function') return false;
  return markers.markSaved(text);
};

window.chugenRteAttach = function (host, ctx) {
  if (!host || !window.chugenRichText) return null;
  var c = ctx || {};
  var section = String(c.section || 'main');
  var clipId = String(c.clip_id || '');
  var segIdx = Number(c.seg_idx == null ? 0 : c.seg_idx);
  var segNo = Number(c.seg_no || (segIdx + 1));
  var segPrefix = String(c.seg_prefix || '');

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function stamp() {
    var d = new Date();
    return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }
  // 段說明列的預覽：把渲染器語法（[center]、#、>、-、**、~~、`、<tag:…>）剝掉再截 40 字。
  function preview(text) {
    var s = String(text == null ? '' : text)
      .replace(/<[^>]*>/g, '')
      .replace(/^\s*\[(left|center|right)\]\s*/gim, '')
      .replace(/^\s*(#{1,3}|>|[-*])\s+/gm, '')
      .replace(/[*~`]/g, '')
      .replace(/\s+/g, ' ')
      .trim();
    return s ? s.slice(0, 40) : rteText('empty');
  }
  function paintSeg(text) {
    var el = document.getElementById('rte-seg-' + segIdx);
    if (!el) return;
    el.textContent = rteText('segment', {no: segNo, prefix: segPrefix, preview: preview(text)});
  }
  function markSaved(text) {
    if (typeof text === 'string') paintSeg(text);
    window.chugenRteStatus(rteText('saved', {time: stamp()}), false);
    return true;
  }
  // 外部顯式保存入口（若日後恢復）可在寫檔成功後呼叫 markSaved，不重建編輯器。
  window.__chugenRteMarkers = { markSaved: markSaved };

  function repaint() {
    if (typeof window.chugenRefreshPreview !== 'function') return;
    try {
      window.chugenRefreshPreview();
    } catch (err) {
      console.warn('chugenRefreshPreview 失敗', err);
    }
  }
  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(function (res) {
      return res.json();
    }).catch(function (err) {
      return { ok: false, message: rteText('connect_failed', {
        error: (err && err.message) ? err.message : rteText('unknown_error') }) };
    });
  }
  function failText(res) {
    return rteText('save_failed', {
      error: (res && res.message) ? res.message : rteText('unknown_error') });
  }
  // 同一個編輯器只允許一筆寫檔在飛：打字與拉滑桿都會連續觸發，兩筆 POST 併發會讓
  // 「讀檔→改→原子寫回」交錯，後到的舊內容可能蓋掉新內容。排隊後仍是最後一次為準。
  var queue = Promise.resolve();
  function enqueue(task) {
    queue = queue.then(task, task);
    return queue;
  }
  function afterStyle(res) {
    if (!res || res.ok !== true) {
      window.chugenRteStatus(failText(res), true);
      return;
    }
    var ignored = (res.ignored || []).join('、');
    window.chugenRteStatus(rteText(ignored ? 'saved_ignored' : 'saved',
      {time: stamp(), ignored: ignored}), false);
    repaint();
  }
  function onAction(payload) {
    var p = payload || {};
    if (p.type === 'change') {
      var text = String(p.text == null ? '' : p.text);
      enqueue(function () {
        return post('/api/edit/text',
                    { section: section, clip_id: clipId, seg_idx: segIdx, text: text })
          .then(function (res) {
            if (!res || res.ok !== true) {
              window.chugenRteStatus(failText(res), true);
              return;
            }
            markSaved(text);
            repaint();
          });
      });
      return;
    }
    if (p.type === 'style') {
      enqueue(function () {
        return post('/api/edit/style', Object.assign({ section: section }, p.style || {}))
          .then(afterStyle);
      });
    }
  }
  return window.chugenRichText.mount(host, {
    onAction: onAction,
    memKey: 'clip:' + section + ':' + clipId + ':' + segIdx,
    data: c.data || {},
  });
};
"""

RTE_TEXT_KEYS = ("segment", "saved", "saved_ignored", "connect_failed", "save_failed")


def _rte_texts(lang=None) -> dict:
    texts = {key: i18n.t("edit.rte." + key, lang) for key in RTE_TEXT_KEYS}
    texts["empty"] = i18n.t("common.empty", lang)
    texts["unknown_error"] = i18n.t("common.unknown_error", lang)
    return texts


def _install_assets(session) -> None:
    """注入前端資產（CSS＋JS），必須在舞台骨架之前呼叫。

    監視器一建好就會 fire-and-forget 叫 `chugenSelectIfChanged`／`chugenPlayer.load`；
    NiceGUI 的下行訊息有順序，資產先送才不會出現「函式還沒定義就呼叫」而整個舞台空白。
    富文本資產（`rich_text.*`）同一批送：檢查器建完就會叫 `window.chugenRteAttach`。
    """
    for name in ("player.css", "timeline.css", "rich_text.css"):
        ui.add_css(frontend_assets.read_asset(name))
    for name in ("timeline.js", "player.js", "rich_text.js"):
        ui.run_javascript(frontend_assets.read_asset(name))
    ui.run_javascript("window.__chugenEditText = %s;"
                      % json.dumps(_rte_texts(session.language), ensure_ascii=False))
    ui.run_javascript(TIMELINE_JS)
    ui.run_javascript(RTE_GLUE_JS)


def register(session) -> None:
    @ui.page("/edit")
    async def edit_page():
        with shell.frame(i18n.t("edit.title", session.language), session=session,
                         active="/edit"):
            state = {"section": "main", "idx": 0, "text_seg": 0, "clips": [],
                     "clips_key": None, "mounted": False,
                     # 素材庫（T11～T14）的頁面級狀態：插入類型與 T13 背景下載任務。
                     "insert_kind": "b30_song", "insert_bg": None}
            _install_assets(session)
            targets: list = []

            @ui.refreshable
            async def top_panels() -> None:
                """狀態條＋B50 版本：換存檔／改片段後重畫，不含舞台。"""
                if not session.paths():
                    widgets.empty(i18n.t("common.no_save", session.language),
                                  i18n.t("edit.no_save_hint", session.language))
                    return
                await _load_clips(session, state)
                if not widgets.ui_alive():
                    return
                edit_panels.status_bar(session, state, edit_panels.jump_to_export)
                edit_panels.version_card(session, state,
                                         on_switched=on_version_switched)

            async def on_version_switched() -> None:
                """切換 B50 版本成功後：選取歸零（core 已重寫主軌），重畫全部區塊。"""
                state.update({"section": "main", "idx": 0, "text_seg": 0,
                              "clips": [], "clips_key": None})
                session.section, session.idx = "main", 0
                await _refresh_targets(targets)
                _push_timeline(session)
                _push_selection(state)
                # 切換前若已在 (main, 0)，`chugenSelectIfChanged` 的去重會直接跳過，
                # 播放器就停在舊版本的片上；這裡無條件重載，確保換版本後一定播新片。
                ui.run_javascript(
                    'window.chugenLoadPlayer && window.chugenLoadPlayer("main", 0);')

            await top_panels()

            if session.paths():
                refresh = _refresh(session, state, targets)
                with ui.element("div").classes("edit-workspace w-full"):
                    with ui.column().classes("edit-area-monitor min-w-0 gap-2"):
                        monitor = edit_player.monitor_card(session, state, refresh)
                    with ui.column().classes("edit-area-inspector min-w-0 gap-2"):

                        @ui.refreshable
                        def inspector_panel() -> None:
                            edit_panels.inspector_card(session, state, refresh)

                        inspector_panel()
                    with ui.column().classes("edit-area-timeline min-w-0 gap-2"):
                        edit_panels.timeline_card(session, state)
                targets.extend((top_panels, monitor["header"], monitor["source"],
                                inspector_panel))
                edit_panels.advanced_card(session, state, refresh)
                _mount_timeline(session, state)
                ui.timer(0.6, _poll(session, state, targets, inspector_panel))


async def _load_clips(session, state: dict) -> None:
    key = (session.username, session.save_id, state["section"])
    if state["clips_key"] == key and state["clips"]:
        return
    result = await widgets.run_task(session, i18n.t("edit.task.read_clips", session.language),
                                    clip_edit_ops.list_clips,
                                    dict(session.paths() or {}), state["section"])
    state["clips"] = list(result["result"] or []) if result["ok"] else []
    state["clips_key"] = key


def _mount_timeline(session, state: dict) -> None:
    """把目前 payload 掛到 `#nle-host`（時間軸資產已在 `_install_assets` 送過）。

    一律 fire-and-forget（不 await）：頁面建構階段客戶端還沒連上，
    `await ui.run_javascript` 會等 1 秒然後丟 TimeoutError。訊息本身有順序，
    `timeline_card` 的 `#nle-host` 先建、這條後送，掛得到。
    """
    payload = edit_panels.safe_payload(session)
    if payload is None:
        return
    state["mounted"] = True
    ui.run_javascript(
        "window.chugenTimeline && window.chugenTimeline.mount("
        "document.getElementById('nle-host'), %s);"
        % json.dumps(payload, ensure_ascii=False))


def _push_timeline(session) -> None:
    payload = edit_panels.safe_payload(session)
    if payload is not None:
        ui.run_javascript(
            "window.chugenUpdateTimeline(%s);" % json.dumps(payload, ensure_ascii=False))


def _push_selection(state: dict) -> None:
    """叫播放器換到目前選取的段落；頁面側去重，同一段不重載。"""
    ui.run_javascript(
        "window.chugenSelectIfChanged && window.chugenSelectIfChanged(%s, %d);"
        % (json.dumps(state["section"]), int(state["idx"])))


async def _refresh_targets(targets) -> None:
    """逐一呼叫 refreshable 的 `.refresh()`（可能是 async，一律等它跑完）。"""
    if not widgets.ui_alive():
        return
    for target in targets:
        refresher = getattr(target, "refresh", None)
        if not callable(refresher):
            continue
        result = refresher()
        if inspect.isawaitable(result):
            await result


async def _sync_panels(session, state: dict, targets) -> None:
    """選取同步的唯一出口：重讀片段清單 → 推時間軸 → 叫播放器換段 → 刷新可刷新區塊。"""
    await _load_clips(session, state)
    _push_timeline(session)
    _push_selection(state)
    await _refresh_targets(targets)


def _refresh(session, state: dict, targets):
    """子面板的重畫入口：把選取同步到 session，再走同一個同步出口。"""
    async def on_refresh() -> None:
        session.section, session.idx = state["section"], state["idx"]
        await _sync_panels(session, state, targets)
    return on_refresh


def _poll(session, state: dict, targets, inspector_panel):
    """選取變化同步各面板；只有貼圖版本變動時只刷新右側檢查器，不重載舞台／時間軸。"""
    seen = {"key": (session.username, session.save_id, session.section, session.idx,
                    session.text_seg_idx, session.overlay_rev)}

    async def on_tick() -> None:
        current = (session.username, session.save_id, session.section, session.idx,
                   session.text_seg_idx, session.overlay_rev)
        if current == seen["key"]:
            return
        if current[:-1] == seen["key"][:-1]:
            seen["key"] = current
            if not widgets.ui_alive():
                return
            result = inspector_panel.refresh()
            if inspect.isawaitable(result):
                await result
            return
        seen["key"] = current
        state["section"] = session.section or "main"
        state["text_seg"] = int(session.text_seg_idx or 0)
        state["idx"] = int(session.idx or 0)
        state["clips"] = []
        await _sync_panels(session, state, targets)

    return on_tick

__all__ = ["register"]
