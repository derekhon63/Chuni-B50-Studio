/* ③ 剪輯 Program 監視器（舊倉 NlePlayerComponent 的 DOM 契約 ＋ v2 橋接層）。
 *
 * 資料唯一來源是 GET /api/player/payload，這裡不造欄位、不猜座標，只把既有欄位畫成圖層：
 *   still      → clip.still（已含文字／底板的整幀合成）＋ clip.overlays
 *   transition → 全畫幅 <video>（inset:0，object-fit:cover）
 *   video      → bgStill（底）→ board（依 clip.boardAbove 在 video 上／下）
 *                → video（videoRect 定位）→ text（1920×1080 透明 PNG）→ overlays（最上層）
 *
 * 三條硬規則（違反任一條即回退）：
 * 1. 暫停只停住：任何手動暫停／點畫面／拖曳 scrubbing／set_trim 成功後都不准改寫
 *    video.currentTime，播放頭與滑桿停在原地。回跳入點只由「明確的再次播放」觸發。
 * 2. 播放頭只有一個出口：影片用 media time、靜態段用段內時鐘，兩支都經 pushPlayhead()
 *    派發 chugen-nle-playhead 事件；loop 內節流，seek／切段／暫停強制派發。
 * 3. 正片三區間狀態機（EPS＝0.05）：區間只在起播與拖曳結束（seeked）時鎖定；
 *    PRE_IN 播到入點自動停在入點、不切段；IN_RANGE 播到出點（或出點即片尾且 ended）
 *    才切段；POST_OUT 自由預覽到物理片尾且 ended 絕不切段。
 *
 * 契約：DOM id 用舊倉 pl-*（由 edit_player.py 提供骨架）；回寫一律 POST /api/edit/event。
 * 舊倉元件用 Streamlit 的 trigger 回寫，v2 沒有對應通道，這裡全部改成 HTTP 事件；
 * `select_step`／`select_overlay` 兩種類型在 core 沒有入口，改由前端本地換算成
 * `select`（上／下一段）與純 CSS `.selected`（貼圖選中）。
 */
(function () {
  'use strict';

  // 同一窗口重複注入（回到 /edit 再送一次資產）只做 rebind，否則 keydown 會疊成兩套。
  var previous = window.__nlePlayer;
  if (previous && previous.__installed) {
    if (typeof previous.__rebind === 'function') previous.__rebind();
    return;
  }

  var DEFAULT_RECT = { l: 0.0, t: 0.0, h: 1080 };
  var EPS = 0.05;        // 三區間容差（秒）
  var EDGE = 0.02;       // 「物理片尾」容差
  var PH_THROTTLE = 80;  // 播放頭節流（毫秒，SOP 指定 60–90ms）
  var SCALE_MIN = 0.0101; // core 的貼圖 scale 合法區間是 (0.01, 2.0]
  var SCALE_MAX = 2.0;
  var TIP_MS = 4200;

  function tr(key, fallback, vars) {
    var dict = window.__chugenI18n || {};
    var text = dict['js.player.' + key];
    if (typeof text !== 'string' || !text) text = fallback;
    if (vars) {
      Object.keys(vars).forEach(function (name) {
        text = text.split('{' + name + '}').join(String(vars[name]));
      });
    }
    return text;
  }

  var state = {
    section: 'main', index: 0, key: '',
    clip: null, kind: 'still',
    clips: [], current: 0, mode: 'clip',
    playing: false, clock: 0, raf: 0, last: 0, src: '',
    zone: '', dragging: false, scrubbing: false, pendingSeek: null, pendingPlay: false,
    muted: false, phAt: 0, loadToken: 0, selectedOverlay: '', tipTimer: 0
  };

  // ---------------------------------------------------------------- 小工具
  function byId(id) { return document.getElementById(id); }

  function num(value, fallback) {
    var parsed = Number(value);
    return isFinite(parsed) ? parsed : fallback;
  }

  function clamp(value, low, high) {
    return value < low ? low : (value > high ? high : value);
  }

  function now() {
    if (typeof performance !== 'undefined' && performance.now) return performance.now();
    return Date.now();
  }

  function fmt(seconds) {
    var total = Math.max(0, Math.floor(num(seconds, 0)));
    var minutes = Math.floor(total / 60);
    return String(minutes).padStart(2, '0') + ':' + String(total % 60).padStart(2, '0');
  }

  function pct(value, length) {
    return (clamp(num(value, 0) / Math.max(0.001, length), 0, 1) * 100).toFixed(3) + '%';
  }

  function round4(value) {
    return Math.round(num(value, 0) * 10000) / 10000;
  }

  // 全部元素現查現用：腳本比舞台骨架先送（NiceGUI 下行訊息有順序），不能在載入期快取。
  function els() {
    return {
      stage: byId('pl-stage'),
      // #pl-transport 本身不參與播放邏輯，列在這裡是為了讓 DOM 契約（Step 3 的骨架）對帳。
      transport: byId('pl-transport'),
      bg: byId('pl-bg'),
      board: byId('pl-board'),
      video: byId('pl-video'),
      still: byId('pl-still'),
      text: byId('pl-text'),
      layers: byId('pl-layers'),
      play: byId('pl-play'),
      time: byId('pl-time'),
      mode: byId('pl-mode'),
      badge: byId('pl-badge'),
      tip: byId('pl-tip'),
      prev: byId('pl-prev'),
      playall: byId('pl-playall'),
      next: byId('pl-next'),
      clock: byId('pl-clock'),
      trim: byId('pl-trim'),
      mute: byId('pl-mute'),
      markIn: byId('pl-mark-in'),
      markOut: byId('pl-mark-out'),
      scrub: byId('pl-scrub'),
      scrubTrack: byId('pl-scrub-track'),
      scrubTrim: byId('pl-scrub-trim'),
      markInLine: byId('pl-mark-in-line'),
      markOutLine: byId('pl-mark-out-line'),
      playhead: byId('pl-playhead')
    };
  }

  function show(el, visible) {
    if (el) el.style.display = visible ? 'block' : 'none';
  }

  function setImage(img, url) {
    if (!img) return;
    var target = String(url || '');
    if (!target) {
      img.removeAttribute('src');
      show(img, false);
      return;
    }
    if (img.getAttribute('src') !== target) img.setAttribute('src', target);
    show(img, true);
  }

  function setTip(message) {
    var tip = byId('pl-tip');
    if (!tip) return;
    tip.textContent = String(message || '');
    tip.hidden = !message;
    if (state.tipTimer) clearTimeout(state.tipTimer);
    if (message) state.tipTimer = setTimeout(function () { tip.hidden = true; }, TIP_MS);
  }

  // ---------------------------------------------------------------- 入出點
  function clipIn(clip) { return num(clip && clip.in, 0); }

  function clipOut(clip) {
    var value = num(clip && clip.out, num(clip && clip.dur, 0));
    return Math.max(clipIn(clip) + 0.001, value);
  }

  function clipDurValue(clip) {
    return Math.max(0.001, num(clip && clip.dur, clipOut(clip) - clipIn(clip)));
  }

  // 影片段：進度條與片尾判定用「原片總長」；metadata 還沒來時退回 max(out, dur)。
  function fullDuration() {
    var video = byId('pl-video');
    if (video && isFinite(video.duration) && video.duration > 0) return video.duration;
    var clip = state.clip || {};
    return Math.max(clipOut(clip), clipDurValue(clip));
  }

  // 存檔出點是整數秒：片尾線取「片長向下取整」，避免 out=119／片長 119.699 被判成不在片尾。
  function endMark() {
    var total = fullDuration();
    var floored = Math.floor(total);
    return (floored >= 1) ? floored - EPS : total - EPS;
  }

  function rangeMax() {
    var clip = state.clip;
    return (state.kind === 'still') ? clipDurValue(clip) : Math.max(0.001, fullDuration());
  }

  // 三區間：PRE_IN（入點前）／IN_RANGE（正片區間）／POST_OUT（出點外，且出點不在片尾）。
  function zoneAt(t) {
    var clip = state.clip;
    if (!clip) return 'IN_RANGE';
    var cin = clipIn(clip);
    var cout = clipOut(clip);
    if (t < cin - EPS) return 'PRE_IN';
    if (t >= cout - EPS) return (cout >= endMark()) ? 'IN_RANGE' : 'POST_OUT';
    return 'IN_RANGE';
  }

  // ---------------------------------------------------------------- 播放頭（唯一出口）
  function localTime() {
    var clip = state.clip;
    if (!clip) return 0;
    if (state.kind === 'still') return clamp(num(state.clock, 0), 0, clipDurValue(clip));
    var video = byId('pl-video');
    if (video) return Math.max(0, num(video.currentTime, 0));
    return Math.max(0, num(state.clock, 0));
  }

  // 影片段送絕對 media time（時間軸對 main 用 (t-start)/(end-start)）；
  // 靜態段送段內 0..dur（時間軸對 intro/ending 用 t/dur）。
  function pushPlayhead(force) {
    var clip = state.clip;
    if (!clip) return;
    var stamp = now();
    if (!force && stamp - state.phAt < PH_THROTTLE) return;
    state.phAt = stamp;
    window.dispatchEvent(new CustomEvent('chugen-nle-playhead', {
      detail: {
        section: String(clip.section || state.section),
        idx: num(clip.idx, state.index),
        t: localTime()
      }
    }));
  }

  // ---------------------------------------------------------------- 貼圖圖層
  function selectOverlay(overlayId) {
    state.selectedOverlay = String(overlayId || '');
    var host = byId('pl-layers');
    if (!host || !host.children) return;
    for (var i = 0; i < host.children.length; i += 1) {
      var node = host.children[i];
      if (!node || !node.classList || !node.dataset) continue;
      node.classList.toggle('selected', node.dataset.id === state.selectedOverlay);
    }
  }

  function saveOverlay(overlay, clip) {
    var section = String((clip && clip.section) || state.section);
    var clipId = String((clip && clip.id) || '');
    var overlayId = String((overlay && overlay.id) || '');
    // 片頭／片尾的圖層沒有 core 寫入入口（payload 的 id 是合成值），拖了也存不進去。
    if (section !== 'main' || !clipId || !overlayId) {
      setTip(tr('overlay_only_main', '只有正片段的贴图可以存档位置'));
      return Promise.resolve(false);
    }
    return postEvent({
      type: 'update_overlay',
      section: section,
      clip_id: clipId,
      overlay_id: overlayId,
      x: round4(overlay.x),
      y: round4(overlay.y),
      scale: round4(overlay.scale)
    }).then(function (data) {
      if (!data || data.ok !== true) {
        setTip(tr('overlay_save_failed', '贴图位置保存失败：' + ((data && (data.message || data.error)) || '未知原因'),
      { reason: (data && (data.message || data.error)) || tr('unknown_reason', '未知原因') }));
        return false;
      }
      setTip(tr('overlay_saved', '贴图位置已保存'));
      return true;
    });
  }

  function bindOverlayDrag(box, handles, overlay, clip) {
    box.addEventListener('pointerdown', function (event) {
      if (event.target && event.target.classList && event.target.classList.contains('pl-resize')) return;
      if (state.playing) return;   // 播放中拖圖層會跟播放頭搶幀，先暫停再拖
      event.preventDefault();
      event.stopPropagation();
      selectOverlay(overlay.id);
      var stage = byId('pl-stage');
      if (!stage) return;
      var rect = stage.getBoundingClientRect();
      var startX = event.clientX;
      var startY = event.clientY;
      var originX = clamp(num(overlay.x, 0.5), 0, 1);
      var originY = clamp(num(overlay.y, 0.5), 0, 1);
      var moved = false;
      try { box.setPointerCapture(event.pointerId); } catch (err) { /* 舊瀏覽器沒有 capture，忽略 */ }
      box.onpointermove = function (moveEvent) {
        var dx = moveEvent.clientX - startX;
        var dy = moveEvent.clientY - startY;
        if (!moved && (Math.abs(dx) > 2 || Math.abs(dy) > 2)) moved = true;
        if (!moved) return;
        overlay.x = clamp(originX + dx / Math.max(1, rect.width), 0, 1);
        overlay.y = clamp(originY + dy / Math.max(1, rect.height), 0, 1);
        box.style.left = (overlay.x * 100).toFixed(3) + '%';
        box.style.top = (overlay.y * 100).toFixed(3) + '%';
      };
      var finish = function () {
        box.onpointermove = null;
        box.onpointerup = null;
        box.onpointercancel = null;
        try { box.releasePointerCapture(event.pointerId); } catch (err) { /* 同上 */ }
        if (moved) saveOverlay(overlay, clip);
      };
      box.onpointerup = finish;
      box.onpointercancel = finish;
    });

    handles.forEach(function (entry) {
      var handle = entry.el;
      var dirX = entry.dirX;
      var dirY = entry.dirY;
      handle.addEventListener('pointerdown', function (event) {
        if (state.playing) return;
        event.preventDefault();
        event.stopPropagation();
        selectOverlay(overlay.id);
        var stage = byId('pl-stage');
        if (!stage) return;
        var rect = stage.getBoundingClientRect();
        var startX = event.clientX;
        var startY = event.clientY;
        var originScale = clamp(num(overlay.scale, 0.25), SCALE_MIN, SCALE_MAX);
        var resized = false;
        try { handle.setPointerCapture(event.pointerId); } catch (err) { /* 同上 */ }
        handle.onpointermove = function (moveEvent) {
          var dx = moveEvent.clientX - startX;
          var dy = moveEvent.clientY - startY;
          if (!resized && (Math.abs(dx) > 1 || Math.abs(dy) > 1)) resized = true;
          if (!resized) return;
          var outward = Math.abs(dx) >= Math.abs(dy) ? dx * dirX : dy * dirY;
          // 把手往外拖 1px 讓寬度變 2px：scale 是「佔畫布寬度比例」，中心對稱縮放。
          overlay.scale = clamp(originScale + (outward * 2) / Math.max(1, rect.width), SCALE_MIN, SCALE_MAX);
          box.style.width = (overlay.scale * 100).toFixed(3) + '%';
        };
        var finish = function () {
          handle.onpointermove = null;
          handle.onpointerup = null;
          handle.onpointercancel = null;
          try { handle.releasePointerCapture(event.pointerId); } catch (err) { /* 同上 */ }
          if (resized) saveOverlay(overlay, clip);
        };
        handle.onpointerup = finish;
        handle.onpointercancel = finish;
      });
    });
  }

  function renderOverlays(clip) {
    var host = byId('pl-layers');
    if (!host) return;
    host.innerHTML = '';
    var list = (clip && clip.overlays) || [];
    var corners = [
      { cls: 'pl-resize-nw', dirX: -1, dirY: -1 },
      { cls: 'pl-resize-ne', dirX: 1, dirY: -1 },
      { cls: 'pl-resize-sw', dirX: -1, dirY: 1 },
      { cls: 'pl-resize-se', dirX: 1, dirY: 1 }
    ];
    for (var i = 0; i < list.length; i += 1) {
      var overlay = list[i] || {};
      if (!overlay.src) continue;
      var box = document.createElement('div');
      box.className = 'pl-ov';
      box.dataset.id = String(overlay.id || '');
      box.style.left = (clamp(num(overlay.x, 0.5), 0, 1) * 100).toFixed(3) + '%';
      box.style.top = (clamp(num(overlay.y, 0.5), 0, 1) * 100).toFixed(3) + '%';
      box.style.width = (clamp(num(overlay.scale, 0.25), SCALE_MIN, SCALE_MAX) * 100).toFixed(3) + '%';
      box.style.opacity = String(clamp(num(overlay.opacity, 1), 0, 1));
      if (state.selectedOverlay && String(overlay.id || '') === state.selectedOverlay) {
        box.classList.add('selected');
      }
      var image = document.createElement('img');
      image.src = String(overlay.src);
      image.alt = '';
      box.appendChild(image);
      var handles = [];
      for (var c = 0; c < corners.length; c += 1) {
        var handle = document.createElement('div');
        handle.className = 'pl-resize ' + corners[c].cls;
        box.appendChild(handle);
        handles.push({ el: handle, dirX: corners[c].dirX, dirY: corners[c].dirY });
      }
      host.appendChild(box);
      bindOverlayDrag(box, handles, overlay, clip);
    }
  }

  // ---------------------------------------------------------------- 圖層與版面
  function placeVideo(clip) {
    var video = byId('pl-video');
    if (!video || !clip) return;
    if (String(clip.kind || '') === 'transition') {
      // 過場是整屏背景影片：cover 鋪滿，避免拉伸變形。
      video.style.left = '0%';
      video.style.top = '0%';
      video.style.width = '100%';
      video.style.height = '100%';
      video.style.objectFit = 'cover';
      return;
    }
    var rect = clip.videoRect || DEFAULT_RECT;
    video.style.left = (num(rect.l, DEFAULT_RECT.l) * 100).toFixed(4) + '%';
    video.style.top = (num(rect.t, DEFAULT_RECT.t) * 100).toFixed(4) + '%';
    video.style.height = (num(rect.h, DEFAULT_RECT.h) / 1080 * 100).toFixed(4) + '%';
    video.style.width = 'auto';
    video.style.objectFit = 'contain';
  }

  function applyLayers(clip) {
    var kind = String((clip && clip.kind) || 'still');
    var e = els();
    if (kind === 'still') {
      // still 是 compose_program_frame 合成好的整幀（文字已在裡面），再疊文字會重複。
      setImage(e.bg, '');
      setImage(e.board, '');
      setImage(e.text, '');
      setImage(e.still, clip && clip.still);
    } else if (kind === 'transition') {
      setImage(e.bg, '');
      setImage(e.board, '');
      setImage(e.text, '');
      setImage(e.still, '');
    } else {
      setImage(e.bg, clip && clip.bgStill);
      setImage(e.board, clip && clip.board);
      setImage(e.text, clip && clip.text);
      setImage(e.still, '');
    }
    if (e.board) e.board.style.zIndex = (clip && clip.boardAbove) ? '4' : '2';
    if (e.text) e.text.style.zIndex = '5';
    renderOverlays(clip);
  }

  // ---------------------------------------------------------------- 控制條
  function paintMuteButton(button) {
    if (!button) return;
    button.textContent = state.muted ? '🔇' : '🔊';
    button.title = tr('mute_title', '切换静音（M）');
    button.setAttribute('aria-pressed', state.muted ? 'true' : 'false');
  }

  function setMuted(value) {
    state.muted = !!value;
    var video = byId('pl-video');
    if (video) video.muted = state.muted;
    paintMuteButton(byId('pl-mute'));
    syncControls();
  }

  function toggleMute() {
    setMuted(!state.muted);
    setTip(state.muted ? tr('mute', '静音') : tr('unmute', '取消静音'));
  }

  function syncControls() {
    var e = els();
    var clip = state.clip;
    if (!clip) return;
    var length = rangeMax();
    var position = localTime();
    var cin = clipIn(clip);
    var cout = clipOut(clip);
    if (e.playhead) e.playhead.style.left = pct(position, length);
    if (e.markInLine) e.markInLine.style.left = pct(cin, length);
    if (e.markOutLine) e.markOutLine.style.left = pct(cout, length);
    if (e.scrubTrim) {
      e.scrubTrim.style.left = pct(cin, length);
      var band = clamp((cout - cin) / Math.max(0.001, length), 0, 1) * 100;
      e.scrubTrim.style.width = band.toFixed(3) + '%';
    }
    if (e.clock) e.clock.textContent = fmt(position) + ' / ' + fmt(length);
    if (e.trim) {
      // 監視器欄只有 ~460px：本段秒數 HUD 已有，這裡只留入／出秒數，
      // 免得整段文字把「設出點」擠到第二行、走帶變兩倍高。
      e.trim.textContent = tr('trim_in_label', '入') + ' ' + fmt(cin) + ' '
      + tr('trim_out_label', '出') + ' ' + fmt(cout);
    }
    if (e.time) e.time.textContent = fmt(Math.max(0, position - cin)) + ' / ' + fmt(Math.max(0, cout - cin));
    if (e.mode) e.mode.textContent = (state.mode === 'sequence')
      ? tr('sequence', '全序列') : tr('clip_mode', '本段');
    if (e.badge) e.badge.textContent = String(clip.label || '') + ' · ' + (state.current + 1) + '/' + state.clips.length;
    if (e.play) {
      // 播放中把中央 ▶ 收起來（用走帶／空白鍵暫停），暫停時恢復；顯示/隱藏交給 CSS。
      e.play.style.display = state.playing ? 'none' : '';
      e.play.textContent = state.playing ? '❚❚' : '▶';
    }
    if (e.playall) e.playall.textContent = (state.playing && state.mode === 'sequence') ? '⏸' : '▶';
    var trimable = state.kind !== 'still' && String(clip.section || '') === 'main';
    if (e.markIn) e.markIn.disabled = !trimable;
    if (e.markOut) e.markOut.disabled = !trimable;
    if (e.mute) paintMuteButton(e.mute);
  }

  // ---------------------------------------------------------------- 播放時鐘
  function stopClock() {
    if (state.raf) { cancelAnimationFrame(state.raf); state.raf = 0; }
    state.last = 0;
  }

  function seekVideo(seconds) {
    var video = byId('pl-video');
    if (!video || !isFinite(seconds)) return;
    try {
      video.currentTime = Math.max(0, seconds);
    } catch (err) {
      // 尚不可 seek（metadata 未到）：由 onMetadata 的 pendingSeek 補上。
    }
  }

  // 停住不動：不寫播放位置，除非呼叫端明確指定要對齊到某個位置（自動停在入點／出點）。
  function pauseHere(seekTo) {
    var video = byId('pl-video');
    stopClock();
    state.playing = false;
    if (video && !video.paused) {
      try { video.pause(); } catch (err) { /* 已卸載的 <video>，忽略 */ }
    }
    if (typeof seekTo === 'number' && isFinite(seekTo)) {
      if (state.kind === 'still') state.clock = seekTo;
      else seekVideo(seekTo);
    }
    syncControls();
    pushPlayhead(true);
  }

  function settleAtEnd() {
    stopClock();
    state.playing = false;
    var video = byId('pl-video');
    if (video) state.clock = num(video.currentTime, state.clock);
    syncControls();
    pushPlayhead(true);
  }

  // ---------------------------------------------------------------- 播放迴圈
  function advance() {
    var next = state.current + 1;
    if (next >= state.clips.length) { pauseHere(); return; }
    var clip = state.clips[next];
    if (!clip) { pauseHere(); return; }
    state.current = next;
    applyClip(clip, false);
    state.mode = 'sequence';
    postSelect(clip);        // 讓右側檢查器與時間軸高亮跟上目前正在播的段落
    beginPlayback('sequence');
  }

  function loop() {
    state.raf = 0;
    if (!state.playing || !state.clip) return;
    if (state.kind === 'still') {
      var stamp = now();
      var previous = state.last || stamp;
      var dur = clipDurValue(state.clip);
      state.clock = Math.min(dur, num(state.clock, 0) + Math.max(0, (stamp - previous) / 1000));
      state.last = stamp;
      if (state.clock >= dur - 0.001) {
        state.clock = dur;
        if (state.mode === 'sequence') { advance(); return; }
        pauseHere(dur);
        return;
      }
    } else {
      var video = byId('pl-video');
      if (!video) return;
      var t = num(video.currentTime, 0);
      state.clock = t;
      if (!state.dragging && !state.scrubbing) {
        var cin = clipIn(state.clip);
        var cout = clipOut(state.clip);
        if (state.zone === 'PRE_IN') {
          if (t >= cin - EPS) { pauseHere(cin); return; }   // 到入點自動停在入點，不切段
        } else if (state.zone === 'IN_RANGE' && t >= cout) {
          if (state.mode === 'sequence') { advance(); return; }
          pauseHere(Math.min(cout, Math.max(0, fullDuration() - EDGE)));
          return;
        }
        // POST_OUT：自由預覽到物理片尾，交 onEnded 收尾，絕不切段。
      }
    }
    syncControls();
    if (state.playing) {
      pushPlayhead(false);
      state.raf = requestAnimationFrame(loop);
    }
  }

  function retryMuted(video, reason) {
    if (!state.muted) {
      setMuted(true);
      var retry = video.play();
      if (retry && retry.then) {
        retry.then(function () {
          setTip(tr('play_blocked', '浏览器阻止了自动播放，已静音播放'));
        }).catch(function () {
          pauseHere();
          setTip(tr('play_failed', '此片段无法播放（文件缺失或被占用）'));
        });
        return;
      }
    }
    pauseHere();
    setTip(tr('play_failed_reason', '此片段无法播放（文件缺失或被占用）：' + String(reason || ''),
      { reason: String(reason || '') }));
  }

  function beginPlayback(mode) {
    var clip = state.clip;
    if (!clip) return;
    state.mode = (mode === 'sequence') ? 'sequence' : 'clip';
    if (state.kind === 'still') {
      var dur = clipDurValue(clip);
      if (num(state.clock, 0) >= dur - 0.001) state.clock = 0;
      state.playing = true;
      state.last = 0;
      if (!state.raf) state.raf = requestAnimationFrame(loop);
      syncControls();
      pushPlayhead(true);
      return;
    }
    var video = byId('pl-video');
    if (!video) return;
    var total = fullDuration();
    var t = num(video.currentTime, 0);
    if (video.ended || t >= total - EDGE) {
      if (state.mode === 'sequence') { advance(); return; }
      seekVideo(clipIn(clip));       // clip 模式停在片尾：再按播放＝重播本段
    } else if (zoneAt(t) !== 'POST_OUT' && t >= clipOut(clip) - EPS) {
      // clip 模式停在出點：再按播放＝重播本段；POST_OUT 則照常往後預覽，不回跳。
      if (state.mode === 'sequence') { advance(); return; }
      seekVideo(clipIn(clip));
    }
    if (video.readyState < 1) {   // metadata 未到：等 onMetadata 再開播，避免播出入點前畫面
      state.pendingPlay = true;
      syncControls();
      return;
    }
    state.zone = zoneAt(num(video.currentTime, 0));   // 起播時鎖定區間
    state.playing = true;
    state.last = 0;
    if (!state.raf) state.raf = requestAnimationFrame(loop);
    var started = video.play();
    if (started && started.catch) {
      started.catch(function (err) { retryMuted(video, err && err.message); });
    }
    syncControls();
  }

  function toggle(mode) {
    var want = (mode === 'sequence') ? 'sequence' : 'clip';
    if (!state.clip) return;
    if (state.playing) {
      if (state.mode === want) { pauseHere(); return; }
      // 播放中切換模式：不暫停、不重載、不動播放位置，只改模式並更新按鈕狀態。
      state.mode = want;
      syncControls();
      return;
    }
    beginPlayback(want);
  }

  // ---------------------------------------------------------------- 影片事件
  function onMetadata(video) {
    var clip = state.clip;
    if (!clip) return;
    if (state.kind === 'still') return;
    var target = (state.pendingSeek === null) ? clipIn(clip) : state.pendingSeek;
    state.pendingSeek = null;
    var limit = Math.max(0, num(video.duration, fullDuration()) - EDGE);
    seekVideo(clamp(num(target, 0), 0, limit));
    state.clock = num(video.currentTime, 0);
    state.zone = zoneAt(state.clock);
    syncControls();
    pushPlayhead(true);
    if (state.pendingPlay) {
      state.pendingPlay = false;
      beginPlayback(state.mode);
    }
  }

  function onEnded() {
    var clip = state.clip;
    if (!clip) { settleAtEnd(); return; }
    if (state.zone === 'POST_OUT') { settleAtEnd(); return; }   // 出點外預覽：停在片尾
    if (state.zone === 'IN_RANGE' && clipOut(clip) >= endMark()) {
      if (state.mode === 'sequence') { advance(); return; }     // 出點即片尾：正確切下一段
    }
    settleAtEnd();
  }

  function wireVideo() {
    var video = byId('pl-video');
    if (!video) return;
    video.onloadedmetadata = function () { onMetadata(video); };
    video.onseeking = function () { state.dragging = true; };
    video.onseeked = function () {
      state.dragging = false;
      if (!state.playing) state.clock = num(video.currentTime, 0);
      state.zone = zoneAt(num(video.currentTime, 0));   // 拖曳結束才重鎖區間
      syncControls();
      pushPlayhead(true);
    };
    video.onplay = function () {
      state.playing = true;
      state.last = 0;
      if (!state.zone) state.zone = zoneAt(num(video.currentTime, 0));
      if (!state.raf) state.raf = requestAnimationFrame(loop);
      syncControls();
    };
    video.onpause = function () {
      if (!state.playing) { syncControls(); return; }
      // 使用者按了原生控制或系統暫停：停住不動，不寫播放位置。
      pauseHere();
    };
    video.onended = function () { onEnded(); };
  }

  // ---------------------------------------------------------------- 走帶／scrub
  function seekToRatio(ratio) {
    var clip = state.clip;
    if (!clip) return;
    var total = rangeMax();
    var target = clamp(num(ratio, 0), 0, 0.9999) * total;
    if (state.kind === 'still') {
      state.clock = clamp(target, 0, clipDurValue(clip));
    } else {
      state.clock = target;
      seekVideo(target);
    }
    syncControls();
    pushPlayhead(true);    // 拖曳中也要讓時間軸游標跟上
  }

  function scrubSeek(clientX) {
    var track = byId('pl-scrub-track') || byId('pl-scrub');
    if (!track) return;
    var rect = track.getBoundingClientRect();
    seekToRatio((clientX - rect.left) / Math.max(1, rect.width));
  }

  function endScrub(event) {
    if (!state.scrubbing) return;
    state.scrubbing = false;
    var scrub = byId('pl-scrub');
    if (scrub && event && event.pointerId !== undefined) {
      try { scrub.releasePointerCapture(event.pointerId); } catch (err) { /* 未 capture 過 */ }
    }
    state.zone = zoneAt(localTime());   // 拖曳結束才重鎖區間
    syncControls();
    pushPlayhead(true);
  }

  function wireScrub() {
    var scrub = byId('pl-scrub');
    if (!scrub) return;
    scrub.onpointerdown = function (event) {
      if (!state.clip) return;
      event.preventDefault();
      state.scrubbing = true;
      try { scrub.setPointerCapture(event.pointerId); } catch (err) { /* 同上 */ }
      if (state.playing) pauseHere();    // 拖累進度條＝先停住，不把播放位置歸回入點
      scrubSeek(event.clientX);
    };
    scrub.onpointermove = function (event) {
      if (!state.scrubbing) return;
      scrubSeek(event.clientX);
    };
    scrub.onpointerup = endScrub;
    scrub.onpointercancel = endScrub;
  }

  // 上／下一段：core 沒有 select_step 入口，前端自己算好目標再送純選取事件。
  function step(delta) {
    if (!state.clips.length) return;
    var target = state.current + (delta < 0 ? -1 : 1);
    if (target < 0) { setTip(tr('first_clip', '已经是第一段')); return; }
    if (target >= state.clips.length) { setTip(tr('last_clip', '已经是最后一段')); return; }
    var clip = state.clips[target];
    if (!clip) return;
    if (state.playing) pauseHere();   // 手動切段才暫停；暫停本身不 seek 回入點
    state.current = target;
    state.mode = 'clip';
    applyClip(clip, false);
    postSelect(clip);
  }

  // ---------------------------------------------------------------- 回寫 core
  function postEvent(body) {
    return fetch('/api/edit/event', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then(function (resp) {
      return resp.json().catch(function () { return null; });
    }).catch(function (err) {
      setTip(tr('request_failed', '请求失败：' + String((err && err.message) || '网络异常'),
      { reason: String((err && err.message) || tr('network_error', '网络异常')) }));
      return null;
    });
  }

  function postSelect(clip) {
    return postEvent({
      type: 'select',
      section: String(clip.section || 'main'),
      idx: num(clip.idx, 0)
    }).then(function (data) {
      if (!data || data.ok !== true) return false;
      if (window.chugenTimeline && data.payload) window.chugenTimeline.update(data.payload);
      return true;
    });
  }

  function applyTrimPayload(payload, clip) {
    var items = (payload && payload[String(clip.section)]) || [];
    var item = items[num(clip.idx, 0)] || {};
    if (isFinite(Number(item.start))) clip.in = Number(item.start);
    if (isFinite(Number(item.end))) clip.out = Number(item.end);
    if (isFinite(Number(item.duration))) clip.dur = Math.max(1, Number(item.duration));
    if (state.clips[state.current]) state.clips[state.current] = clip;
    state.zone = zoneAt(localTime());   // 出入點變了就地重算區間，不重載影片、不動播放位置
    syncControls();
    pushPlayhead(true);
    if (window.chugenTimeline && payload) window.chugenTimeline.update(payload);
  }

  function setTrim(which, time) {
    var clip = state.clip;
    if (!clip) return Promise.resolve(false);
    var target = (String(which || '') === 'out') ? 'out' : 'in';
    if (state.kind === 'still' || String(clip.section || '') !== 'main') {
      setTip(tr('trim_only_video', '只有有原片的正片段落能设入出点'));
      return Promise.resolve(false);
    }
    var video = byId('pl-video');
    var at = (typeof time === 'number' && isFinite(time))
      ? time
      : num(video && video.currentTime, num(state.clock, 0));
    var body = { type: 'set_trim', which: target, time: at,
                 section: clip.section, idx: clip.idx };
    var duration = video && isFinite(video.duration) ? video.duration : 0;
    if (duration > 0) body.video_duration = duration;
    return postEvent(body).then(function (data) {
      if (!data || data.ok !== true) {
        setTip((data && (data.message || data.error)) || tr('trim_failed', '设定入出点失败'));
        return false;
      }
      applyTrimPayload(data.payload, clip);
      setTip(target === 'in' ? tr('trim_in', '已设为入点') : tr('trim_out', '已设为出点'));
      return true;
    });
  }

  // ---------------------------------------------------------------- 換段／載入
  function bindVideo(clip, keep) {
    var video = byId('pl-video');
    if (!video) return;
    video.muted = state.muted;
    var kind = String(clip.kind || 'still');
    var src = String(clip.src || '');
    var playable = (kind === 'video' || kind === 'transition') && !!src;
    if (!playable) {
      if (state.playing) pauseHere();
      try { video.pause(); } catch (err) { /* 已卸載，忽略 */ }
      video.removeAttribute('src');
      video.dataset.src = '';
      state.src = '';
      state.clock = clipIn(clip);
      show(video, false);
      return;
    }
    placeVideo(clip);
    show(video, true);
    // 同一支片只是刷新文案／貼圖：什麼都不動，保留播放進度與已緩衝的流。
    if (keep && video.dataset.src === src) return;
    if (video.dataset.src === src) {
      // 同一支原片換段（切分片段／連播同素材）：只 seek 到新入點，不重載影片。
      state.src = src;
      state.clock = clipIn(clip);
      state.pendingSeek = null;
      seekVideo(clipIn(clip));
      state.zone = zoneAt(clipIn(clip));
      return;
    }
    state.src = src;
    stopClock();
    state.playing = false;
    state.clock = clipIn(clip);
    state.pendingSeek = clipIn(clip);
    state.pendingPlay = false;
    video.dataset.src = src;
    wireVideo();
    video.src = src;      // 同一個 <video> 元素換 src，不重建舞台
  }

  function applyClip(clip, keepVideo) {
    if (!clip) return;
    state.clip = clip;
    state.kind = String(clip.kind || 'still');
    state.key = String(clip.key || (String(clip.section) + ':' + num(clip.idx, 0)));
    state.section = String(clip.section || state.section);
    state.index = num(clip.idx, state.index);
    state.selectedOverlay = '';
    applyLayers(clip);
    bindVideo(clip, !!keepVideo);
    wireControls();
    if (!keepVideo) {
      state.playing = false;
      stopClock();
    }
    syncControls();
    pushPlayhead(true);
  }

  function wireControls() {
    var e = els();
    if (e.play) e.play.onclick = function (event) { event.stopPropagation(); toggle('clip'); };
    if (e.playall) e.playall.onclick = function (event) { event.stopPropagation(); toggle('sequence'); };
    if (e.prev) e.prev.onclick = function (event) { event.stopPropagation(); step(-1); };
    if (e.next) e.next.onclick = function (event) { event.stopPropagation(); step(1); };
    if (e.markIn) e.markIn.onclick = function (event) { event.stopPropagation(); setTrim('in'); };
    if (e.markOut) e.markOut.onclick = function (event) { event.stopPropagation(); setTrim('out'); };
    if (e.mute) e.mute.onclick = function (event) { event.stopPropagation(); toggleMute(); };
    if (e.stage) {
      // 點監視器畫面＝播放／暫停「這一段」；貼圖與按鈕的點擊不算。
      e.stage.onclick = function (event) {
        var target = event.target;
        if (target && target.closest && target.closest('.pl-ov')) return;
        if (target && target.closest && target.closest('button')) return;
        if (!state.clip) return;
        if (state.playing) { pauseHere(); return; }
        beginPlayback('clip');
      };
    }
    wireScrub();
  }

  async function fetchPayload(section, index) {
    var url = '/api/player/payload?section=' + encodeURIComponent(String(section == null ? 'main' : section))
      + '&index=' + encodeURIComponent(String(index == null ? 0 : index));
    try {
      var resp = await fetch(url, { cache: 'no-store' });
      var data = null;
      try { data = await resp.json(); } catch (err) { data = null; }
      if (!resp.ok) {
        // 未選存檔／索引超界是正常狀態（400/404），用舞台提示講人話，不讓它變成 console 錯誤。
        var reason = (data && (data.error || data.message)) || ('HTTP ' + resp.status);
        setTip(tr('load_failed', '读取播放数据失败：' + String(reason), { reason: String(reason) }));
        return null;
      }
      if (!data) {
        setTip(tr('load_failed_json', '读取播放数据失败：回传不是 JSON'));
        return null;
      }
      return data;
    } catch (err) {
      setTip(tr('load_failed', '读取播放数据失败：' + String((err && err.message) || '网络异常'),
      { reason: String((err && err.message) || tr('network_error', '网络异常')) }));
      return null;
    }
  }

  async function load(section, index) {
    var token = state.loadToken + 1;
    state.loadToken = token;
    var payload = await fetchPayload(section, index);
    if (token !== state.loadToken) return false;   // 連點／輪詢競態：只認最後一次請求
    if (!payload) return false;
    var clips = payload.clips || [];
    var current = num(payload.current, 0);
    var clip = clips[current];
    if (!clip) {
      setTip(tr('no_clips', '这份存档没有可播放的片段'));
      return false;
    }
    state.clips = clips;
    state.current = current;
    state.section = String(payload.selSection || section || 'main');
    state.index = num(payload.selIdx, num(index, 0));
    state.mode = 'clip';
    applyClip(clip, false);
    return true;
  }

  // 只刷新同一段的文字／貼圖／底板／still 四層：src 與播放位置都不碰。
  async function refresh(section, index) {
    var clipNow = state.clip;
    if (!clipNow && (section === undefined || section === null)) return false;   // 尚未載入：安全返回
    var targetSection = section || (clipNow ? clipNow.section : state.section);
    var targetIndex = (index === undefined || index === null)
      ? (clipNow ? num(clipNow.idx, state.index) : state.index)
      : num(index, 0);
    var payload = await fetchPayload(targetSection, targetIndex);
    if (!payload) return false;
    var clips = payload.clips || [];
    var current = num(payload.current, 0);
    var clip = clips[current];
    if (!clip) return false;
    var sameClip = !!clipNow && clipNow.key === clip.key;
    var sameSrc = !!clipNow && String(clipNow.src || '') === String(clip.src || '');
    state.clips = clips;
    state.current = current;
    if (!sameClip || !sameSrc) {
      applyClip(clip, false);   // 換了段／換了源：只能完整重載
      return true;
    }
    state.clip = clip;
    state.kind = String(clip.kind || 'still');
    applyLayers(clip);          // 只換 text／overlays／board／still 四層
    syncControls();
    return true;
  }

  // ---------------------------------------------------------------- 鍵盤
  function isTyping(event) {
    // 焦點在輸入框／富文本編輯器（#rte-host 內）時一律不攔：空白與方向鍵要留給編輯器。
    var path = (event && event.composedPath) ? event.composedPath() : null;
    if (!path) path = [event && event.target, document.activeElement];
    for (var i = 0; i < path.length; i += 1) {
      var node = path[i];
      if (!node || node.nodeType !== 1) continue;
      var tag = String(node.tagName || '').toUpperCase();
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
      if (node.isContentEditable) return true;
      if (node.closest && node.closest('#rte-host')) return true;
    }
    return false;
  }

  function onKeyDown(event) {
    // NiceGUI 是 SPA：從 /edit 切到別頁不會觸發 pagehide，這支 window 監聽仍留著。
    // 舞台被卸掉後若還處理按鍵，會把別頁的空白鍵／方向鍵 preventDefault 吃掉，
    // 所以先確認舞台還在；片段狀態也必須在攔鍵前就檢查，不能留到 preventDefault 之後。
    if (!byId('pl-stage')) return;
    if (!event || isTyping(event)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (!state.clip) return;
    var code = String(event.code || '');
    var handled = false;
    if (code === 'Space') {
      if (event.repeat) return;
      if (state.playing) pauseHere();
      else beginPlayback('sequence');
      handled = true;
    } else if (code === 'ArrowRight') {
      step(1);
      handled = true;
    } else if (code === 'ArrowLeft') {
      step(-1);
      handled = true;
    } else if (code === 'KeyI') {
      setTrim('in');
      handled = true;
    } else if (code === 'KeyO') {
      setTrim('out');
      handled = true;
    } else if (code === 'KeyM') {
      toggleMute();
      handled = true;
    }
    if (!handled) return;
    event.preventDefault();
    event.stopPropagation();
  }

  // ---------------------------------------------------------------- 頁面生命週期
  function cleanup() {
    stopClock();
    state.playing = false;
    var video = byId('pl-video');
    if (video && !video.paused) {
      try { video.pause(); } catch (err) { /* 卸載中，忽略 */ }
    }
    window.removeEventListener('keydown', onKeyDown, true);
    window.removeEventListener('pagehide', cleanup);
    window.removeEventListener('beforeunload', cleanup);
  }

  // 同一窗口再次注入時不重建狀態機，只把「正在播的舊狀態」收乾淨，等頁面重新呼叫 load。
  function rebind() {
    stopClock();
    state.playing = false;
    var video = byId('pl-video');
    if (video && !video.paused) {
      try { video.pause(); } catch (err) { /* 忽略 */ }
    }
    state.clip = null;
    state.clips = [];
    state.current = 0;
    state.zone = '';
    state.scrubbing = false;
    state.dragging = false;
    state.selectedOverlay = '';
  }

  window.addEventListener('keydown', onKeyDown, true);
  window.addEventListener('pagehide', cleanup);
  window.addEventListener('beforeunload', cleanup);

  window.chugenPlayer = {
    load: load,
    refresh: refresh,
    current: function () {
      var clip = state.clip;
      if (!clip) return null;
      return { section: String(clip.section || state.section), idx: num(clip.idx, state.index) };
    },
    state: function () {
      return {
        section: state.section, index: state.index, mode: state.mode,
        playing: state.playing, kind: state.kind, zone: state.zone,
        clock: num(state.clock, 0), in: clipIn(state.clip), out: clipOut(state.clip),
        dur: clipDurValue(state.clip), total: rangeMax(),
        current: state.current, clips: state.clips.length
      };
    },
    toggle: toggle,
    playSequence: function () { beginPlayback('sequence'); },
    setTrim: setTrim,
    stop: pauseHere,        // 別名：舊呼叫點若叫 stop 也只是純暫停，不 seek
    __installed: true,
    __rebind: rebind
  };
  window.__nlePlayer = window.chugenPlayer;
  // 舊呼叫點名稱不變，實作換成這支。
  window.chugenLoadPlayer = function (section, index) { return load(section, index); };
  window.chugenRefreshPreview = function (section, index) { return refresh(section, index); };
}());
