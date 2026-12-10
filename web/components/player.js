/* ③ 剪輯 Program 監視器：單一 16:9 叠加舞台 ＋ 序列連播 ＋ 原片進度條定出入點。
 *
 * 資料唯一來源是 GET /api/player/payload（core/nle_payload.py 建構），這裡不造欄位、
 * 不猜座標，只把既有欄位畫成圖層：
 *   still      → clip.still（contain，已含文字底板合成）＋ clip.overlays
 *   transition → 全畫幅 <video>（inset:0，object-fit:cover）
 *   video      → bgStill（底）→ board（依 clip.boardAbove 在 video 上／下）
 *                → video（videoRect 定位）→ text（1920×1080 透明 PNG）→ overlays（最上層）
 *
 * 三條硬規則（對應 DSH_PLAYER_SOP 第二、四節；違反任一條即回退）：
 * 1. 暫停只停住（Bug A）：任何手動暫停／點畫面／拖曳／set_trim 都不准改寫
 *    `video.currentTime`，播放頭與滑桿停在當下位置。回跳入點只能由明確的「重播本段」觸發。
 * 2. 播放頭只有一個出口（Bug B）：影片用 media time、靜態段用段內時鐘，兩支都走
 *    `pushPlayhead()` 派發 `chugen-nle-playhead`；靜態段不再有「游標不動」的分支。
 * 3. 正片三區間狀態機（EPS＝0.05）：區間只在起播（play）與拖曳結束（seeked）時鎖定；
 *    PRE_IN 播到入點自動停在入點，IN_RANGE 播到出點/片尾自動切段，POST_OUT 自由預覽
 *    到物理片尾且絕不切段。
 *
 * 播放模式：`clip`＝只播本次（到出點停住）；`sequence`＝整條 clips[] 連播（到段尾自動接
 * 下一段並 POST select 同步右側檢查器）。切段不重建舞台，0.6 秒輪詢也不會重載影片。
 */
(function () {
  'use strict';

  var DEFAULT_RECT = { l: 0.0, t: 0.0, h: 1080 };
  var EPS = 0.05;       // 三區間容差（秒）
  var EDGE = 0.02;      // 「物理片尾」容差
  var RAIL_MAX = 1000;  // 進度條刻度數（整數，避免浮點字串比較）
  var PH_THROTTLE = 80; // 播放頭節流（毫秒，SOP 指定 60–90ms）

  var state = {
    section: 'main', index: 0, key: '',
    clip: null, kind: 'still',
    clips: [], current: 0, mode: 'clip',
    playing: false, clock: 0, raf: 0, last: 0, src: '',
    zone: '', dragging: false, scrubbing: false, pendingSeek: null, pendingPlay: false,
    wired: false, muted: false, phAt: 0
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

  function notify(message) {
    var text = String(message || '播放器操作失敗');
    if (typeof window.__chugenToast === 'function') { window.__chugenToast(text); return; }
    if (window.Quasar && window.Quasar.Notify && window.Quasar.Notify.create) {
      window.Quasar.Notify.create({ message: text, color: 'negative', timeout: 2600 });
      return;
    }
    console.warn('[chugen-player] ' + text);
  }

  function els() {
    return {
      stage: byId('wb-stage'), bg: byId('wb-stage-bg'), board: byId('wb-stage-board'),
      video: byId('wb-player'), still: byId('wb-stage-still'), text: byId('wb-stage-text'),
      overlays: byId('wb-stage-overlays'), empty: byId('wb-stage-empty'),
      play: byId('wb-play'), seq: byId('wb-seq'), seek: byId('wb-seek'),
      band: byId('wb-band'), time: byId('wb-time'), range: byId('wb-range'),
      setIn: byId('wb-set-in'), setOut: byId('wb-set-out')
    };
  }

  function show(el, visible) { if (el) el.style.display = visible ? 'block' : 'none'; }

  function setImage(img, url) {
    if (!img) return;
    var target = String(url || '');
    if (!target) { img.removeAttribute('src'); show(img, false); return; }
    if (img.getAttribute('src') !== target) img.setAttribute('src', target);
    show(img, true);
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
    var video = byId('wb-player');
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

  // 三區間：PRE_IN（入點前）／IN_RANGE（正片區間）／POST_OUT（出點外，出點不在片尾才算）。
  function zoneAt(t) {
    var clip = state.clip;
    if (!clip) return 'IN_RANGE';
    var cin = clipIn(clip);
    var cout = clipOut(clip);
    var total = fullDuration();
    if (t < cin - EPS) return 'PRE_IN';
    if (t >= cout - EPS) return (cout >= endMark()) ? 'IN_RANGE' : 'POST_OUT';
    return 'IN_RANGE';
  }

  // ---------------------------------------------------------------- 播放頭（唯一出口）
  function localTime() {
    var clip = state.clip;
    if (!clip) return 0;
    if (state.kind === 'still') return clamp(num(state.clock, 0), 0, clipDurValue(clip));
    var video = byId('wb-player');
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

  // ---------------------------------------------------------------- 圖層
  function renderOverlays(clip) {
    var host = byId('wb-stage-overlays');
    if (!host) return;
    host.innerHTML = '';
    var list = (clip && clip.overlays) || [];
    for (var i = 0; i < list.length; i += 1) {
      var ov = list[i] || {};
      var src = String(ov.src || '');
      if (!src) continue;
      var img = document.createElement('img');
      img.className = 'wb-overlay';
      img.alt = '';
      img.src = src;
      img.style.left = (num(ov.x, 0.5) * 100) + '%';      // 0–1 中心比例
      img.style.top = (num(ov.y, 0.5) * 100) + '%';
      img.style.width = (num(ov.scale, 0.25) * 100) + '%'; // 占畫布寬度比例
      img.style.opacity = String(clamp(num(ov.opacity, 1), 0, 1));
      host.appendChild(img);                               // 垂直位置由 CSS translate(-50%) 對中
    }
  }

  function placeVideo(clip) {
    var video = byId('wb-player');
    if (!video) return;
    if (String(clip.kind || '') === 'transition') {
      video.style.left = '0';
      video.style.top = '0';
      video.style.width = '100%';
      video.style.height = '100%';
      video.style.objectFit = 'cover';
      return;
    }
    var rect = clip.videoRect || DEFAULT_RECT;
    video.style.left = (num(rect.l, DEFAULT_RECT.l) * 100) + '%';
    video.style.top = (num(rect.t, DEFAULT_RECT.t) * 100) + '%';
    video.style.height = (num(rect.h, DEFAULT_RECT.h) / 1080 * 100) + '%';
    video.style.width = 'auto';
    video.style.objectFit = 'contain';
  }

  function resetLayers() {
    var e = els();
    var keys = ['bg', 'board', 'still', 'text'];
    for (var i = 0; i < keys.length; i += 1) {
      if (!e[keys[i]]) continue;
      e[keys[i]].removeAttribute('src');
      show(e[keys[i]], false);
    }
    if (e.overlays) e.overlays.innerHTML = '';
    if (e.empty) e.empty.style.display = 'none';
  }

  function applyLayers(clip) {
    var e = els();
    var kind = String(clip.kind || 'still');
    resetLayers();
    if (kind === 'still') {
      // still 是 compose_program_frame 合成好的整幀（文字已在裡面），再加一層文字會重複。
      setImage(e.still, clip.still);
      if (e.empty) e.empty.style.display = clip.still ? 'none' : 'flex';
    } else if (kind === 'transition') {
      if (e.board) e.board.style.zIndex = '2';
    } else {
      setImage(e.bg, clip.bgStill);
      if (e.board) e.board.style.zIndex = clip.boardAbove ? '4' : '2';
      setImage(e.board, clip.board);
      setImage(e.text, clip.text);
    }
    renderOverlays(clip);
  }

  // ---------------------------------------------------------------- 控制條
  function refreshBand() {
    var band = byId('wb-band');
    if (!band) return;
    var clip = state.clip;
    if (!clip || state.kind === 'still') { band.style.display = 'none'; return; }
    var total = Math.max(0.001, fullDuration());
    var start = clamp(clipIn(clip) / total, 0, 1);
    var end = clamp(clipOut(clip) / total, 0, 1);
    band.style.display = 'block';
    band.style.left = (start * 100) + '%';
    band.style.width = Math.max(0.4, (end - start) * 100) + '%';
  }

  function syncControls() {
    var e = els();
    var clip = state.clip;
    if (!clip) return;
    var total = rangeMax();
    var position = localTime();
    var ratio = clamp(position / total, 0, 1);
    if (e.seek && document.activeElement !== e.seek) {
      e.seek.value = String(Math.round(ratio * RAIL_MAX));
    }
    if (e.time) e.time.textContent = position.toFixed(1) + ' / ' + total.toFixed(1) + 's';
    if (e.range) {
      e.range.textContent = (state.kind === 'still')
        ? ('本段 ' + clipDurValue(clip).toFixed(1) + 's')
        : ('入 ' + clipIn(clip).toFixed(1) + 's ｜ 出 ' + clipOut(clip).toFixed(1) + 's');
    }
    if (e.play) {
      e.play.textContent = state.playing ? '❚❚' : '▶';
      e.play.title = state.playing ? '暫停' : '播放本段';
      e.play.setAttribute('aria-label', e.play.title);
    }
    if (e.seq) {
      e.seq.textContent = (state.mode === 'sequence' && state.playing) ? '❚❚ 連播' : '▶▶ 連播';
      e.seq.title = '從本段開始連播整條序列（空白鍵）';
      e.seq.setAttribute('aria-label', e.seq.title);
    }
    var trimable = state.kind !== 'still' && String(clip.section || '') === 'main';
    if (e.setIn) e.setIn.disabled = !trimable;
    if (e.setOut) e.setOut.disabled = !trimable;
    refreshBand();
  }

  // ---------------------------------------------------------------- 播放時鐘
  function stopClock() {
    if (state.raf) { cancelAnimationFrame(state.raf); state.raf = 0; }
    state.last = 0;
  }

  function seekVideo(seconds) {
    var video = byId('wb-player');
    if (!video || !isFinite(seconds)) return;
    try {
      video.currentTime = Math.max(0, seconds);
    } catch (err) {
      // 尚不可 seek（metadata 未到）：由 onMetadata 的 pendingSeek 補上。
    }
  }

  // 停住不動（Bug A）：不寫 currentTime，除非呼叫端明確指定要對齊到某個位置。
  function pauseHere(seekTo) {
    var video = byId('wb-player');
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
    var video = byId('wb-player');
    if (video) state.clock = num(video.currentTime, state.clock);
    syncControls();
    pushPlayhead(true);
  }

  function advance() {
    var next = state.current + 1;
    if (next >= state.clips.length) { pauseHere(); return; }
    var clip = state.clips[next];
    if (!clip) { pauseHere(); return; }
    state.current = next;
    applyClip(clip, false);
    state.mode = 'sequence';
    postSelect(clip);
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
      var video = byId('wb-player');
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
      state.muted = true;
      video.muted = true;
      var retry = video.play();
      if (retry && retry.then) {
        retry.then(function () {
          notify('瀏覽器阻止了自動播放，已靜音播放');
        }).catch(function () {
          pauseHere();
          notify('此片段無法播放（文件缺失或被佔用）');
        });
        return;
      }
    }
    pauseHere();
    notify('此片段無法播放（文件缺失或被佔用）：' + String(reason || ''));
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
    var video = byId('wb-player');
    if (!video) return;
    var total = fullDuration();
    var t = num(video.currentTime, 0);
    if (video.ended || t >= total - EDGE) {
      if (state.mode === 'sequence') { advance(); return; }
      seekVideo(clipIn(clip));
    } else if (zoneAt(t) !== 'POST_OUT' && t >= clipOut(clip) - EPS) {
      // clip 模式停在出點：再按播放＝重播本段；POST_OUT 則照常往後預覽，不回跳。
      if (state.mode === 'sequence') { advance(); return; }
      seekVideo(clipIn(clip));
    }
    if (video.readyState < 1) {     // metadata 未到：等 onMetadata 再開播，避免播出入點前畫面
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
    if (state.playing) {
      if (state.mode === want) { pauseHere(); return; }
      // 播放中切換模式：不暫停、不重載、不動 currentTime，只改模式並更新按鈕狀態。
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
    var total = fullDuration();
    if (state.zone === 'POST_OUT') { settleAtEnd(); return; }   // 出點外預覽：停在片尾
    if (state.zone === 'IN_RANGE' && clipOut(clip) >= endMark()) {
      if (state.mode === 'sequence') { advance(); return; }     // 出點即片尾：正確切下一段
    }
    settleAtEnd();
  }

  function wireVideo() {
    var video = byId('wb-player');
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
      // 使用者按了原生控制或系統暫停：停住不動，不寫 currentTime（Bug A）。
      pauseHere();
    };
    video.onended = function () { onEnded(); };
  }

  function wireControls() {
    var e = els();
    if (e.play) e.play.onclick = function () { toggle('clip'); };
    if (e.seq) e.seq.onclick = function () { toggle('sequence'); };
    if (e.seek) {
      e.seek.oninput = function () { seekToRatio(num(e.seek.value, 0) / RAIL_MAX); };
      e.seek.onpointerdown = function () { state.scrubbing = true; };
      e.seek.onchange = function () { onScrubEnd(); };
    }
    if (e.setIn) e.setIn.onclick = function () { setTrim('in'); };
    if (e.setOut) e.setOut.onclick = function () { setTrim('out'); };
    var stage = byId('wb-stage');
    if (stage) {
      stage.onclick = function (event) {
        var tag = String((event.target && event.target.tagName) || '').toLowerCase();
        if (tag === 'button' || tag === 'input') return;
        if (state.kind === 'still' || !state.playing) return;
        pauseHere();      // 點畫面暫停：停在原位
      };
    }
    if (!state.wired) { wireVideo(); state.wired = true; }
  }

  // 拖曳進度條結束（放開滑桿）：解除 scrubbing 並重鎖區間。刻意不寫 video.currentTime。
  function onScrubEnd() {
    if (!state.scrubbing) return;
    state.scrubbing = false;
    state.zone = zoneAt(localTime());
    syncControls();
  }

  function seekToRatio(ratio) {
    var clip = state.clip;
    if (!clip) return;
    var total = rangeMax();
    var target = clamp(num(ratio, 0), 0, 1) * total;
    if (state.kind === 'still') {
      state.clock = clamp(target, 0, clipDurValue(clip));
    } else {
      state.clock = target;
      seekVideo(target);
    }
    syncControls();
    pushPlayhead(true);    // 拖曳中也要讓時間軸游標跟上
  }

  // ---------------------------------------------------------------- 定出入點
  function postEvent(body) {
    return fetch('/api/edit/event', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then(function (resp) {
      return resp.json().catch(function () { return null; });
    }).catch(function (err) {
      notify('請求失敗：' + String((err && err.message) || err));
      return null;
    });
  }

  function postSelect(clip) {
    postEvent({ type: 'select', section: clip.section, idx: clip.idx }).then(function (data) {
      if (!data || data.ok !== true) return;
      if (window.chugenTimeline && data.payload) window.chugenTimeline.update(data.payload);
    });
  }

  function applyTrimPayload(payload, clip) {
    var items = (payload && payload[String(clip.section)]) || [];
    var item = items[num(clip.idx, 0)] || {};
    if (isFinite(Number(item.start))) clip.in = Number(item.start);
    if (isFinite(Number(item.end))) clip.out = Number(item.end);
    if (isFinite(Number(item.duration))) clip.dur = Math.max(1, Number(item.duration));
    if (state.clips[state.current]) state.clips[state.current] = clip;
    state.zone = zoneAt(localTime());             // 出入點變了就地重算區間，不重載影片、不動 currentTime
    refreshBand();
    syncControls();
    pushPlayhead(true);                          // 影片與 currentTime 一個都不動
    if (window.chugenTimeline && payload) window.chugenTimeline.update(payload);
  }

  function setTrim(which) {
    var clip = state.clip;
    if (!clip) return Promise.resolve(false);
    if (state.kind === 'still' || String(clip.section) !== 'main') {
      notify('只有有原片的正片段落能設出入點');
      return Promise.resolve(false);
    }
    var video = byId('wb-player');
    var time = video ? num(video.currentTime, 0) : num(state.clock, 0);
    var body = { type: 'set_trim', which: which, time: time,
                 section: clip.section, idx: clip.idx };
    var duration = video && isFinite(video.duration) ? video.duration : 0;
    if (duration > 0) body.video_duration = duration;
    return postEvent(body).then(function (data) {
      if (!data || data.ok !== true) {
        notify((data && data.message) || '設定出入點失敗');
        return false;
      }
      applyTrimPayload(data.payload, clip);
      notify(which === 'in' ? '已設為入點' : '已設為出點');
      return true;
    });
  }

  // ---------------------------------------------------------------- 換段
  function bindVideo(clip, keep) {
    var video = byId('wb-player');
    if (!video) return;
    var kind = String(clip.kind || 'still');
    var src = String(clip.src || '');
    var playable = (kind === 'video' || kind === 'transition') && !!src;
    if (!playable) {
      pauseHere();
      video.removeAttribute('src');
      video.dataset.src = '';
      state.src = '';
      state.clock = clipIn(clip);
      show(video, false);
      refreshBand();
      return;
    }
    placeVideo(clip);
    show(video, true);
    // 同一支片只是刷新文案／貼圖：什麼都不動，保留播放進度與已緩衝的流。
    if (keep && video.dataset.src === src) { refreshBand(); return; }
    if (video.dataset.src === src) {
      // 同一支原片換段（切分片段／連播同素材）：只 seek 到新入點，不重載影片。
      state.src = src;
      state.clock = clipIn(clip);
      state.pendingSeek = null;
      seekVideo(clipIn(clip));
      state.zone = zoneAt(clipIn(clip));
      refreshBand();
      syncControls();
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
    video.src = src;
    refreshBand();
    syncControls();
  }

  function applyClip(clip, keepVideo) {
    state.clip = clip;
    state.kind = String(clip.kind || 'still');
    state.key = String(clip.key || (String(clip.section) + ':' + num(clip.idx, 0)));
    state.section = String(clip.section || state.section);
    state.index = num(clip.idx, state.index);
    applyLayers(clip);
    bindVideo(clip, keepVideo);
    wireControls();
    if (!keepVideo) {
      state.playing = false;
      stopClock();
    }
    syncControls();
    pushPlayhead(true);
  }

  async function fetchPayload(section, index) {
    try {
      var resp = await fetch('/api/player/payload?section=' + encodeURIComponent(section)
        + '&index=' + encodeURIComponent(index), { cache: 'no-store' });
      if (!resp.ok) { console.warn('[player] payload HTTP ' + resp.status); return null; }
      return await resp.json();
    } catch (err) {
      console.warn('[player] payload 失敗', err);
      return null;
    }
  }

  async function load(section, index) {
    var payload = await fetchPayload(section, index);
    if (!payload) return false;
    var clips = payload.clips || [];
    var current = num(payload.current, 0);
    var clip = clips[current];
    if (!clip) return false;
    state.clips = clips;
    state.current = current;
    state.section = String(payload.selSection || section || 'main');
    state.index = num(payload.selIdx, num(index, 0));
    state.mode = 'clip';
    applyClip(clip, false);
    return true;
  }

  // 只刷新同一段的文字／貼圖／底板／still 四層：src 與 currentTime 都不碰。
  async function refresh(section, index) {
    var clipNow = state.clip;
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

  // ---------------------------------------------------------------- 頁面生命週期
  function onKeyDown(event) {
    if (!event || event.code !== 'Space' || event.repeat) return;
    var target = event.target || {};
    var tag = String(target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable) return;
    event.preventDefault();
    toggle('sequence');
  }

  function cleanup() {
    stopClock();
    state.playing = false;
    var video = byId('wb-player');
    if (video && !video.paused) {
      try { video.pause(); } catch (err) { /* 卸載中，忽略 */ }
    }
    window.removeEventListener('keydown', onKeyDown);
    window.removeEventListener('pointerup', onScrubEnd);
    window.removeEventListener('pointercancel', onScrubEnd);
    window.removeEventListener('pagehide', cleanup);
    window.removeEventListener('beforeunload', cleanup);
  }

  window.addEventListener('keydown', onKeyDown);
  window.addEventListener('pointerup', onScrubEnd);
  window.addEventListener('pointercancel', onScrubEnd);
  window.addEventListener('pagehide', cleanup);
  window.addEventListener('beforeunload', cleanup);

  window.chugenPlayer = {
    load: load,
    refresh: refresh,
    toggle: toggle,
    stop: pauseHere,
    playSequence: function () { beginPlayback('sequence'); },
    setTrim: setTrim,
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
    }
  };
  // 舊呼叫點（edit_panels 的監視器、edit_inspector 的預覽刷新）名稱不變，實作換成這支。
  window.chugenLoadPlayer = function (section, index) { return load(section, index); };
  window.chugenRefreshPreview = function (section, index) { return refresh(section, index); };
}());
