/* ③ 剪輯 Program 監視器：單一 16:9 叠加舞台。
 *
 * 資料唯一來源是 GET /api/player/payload（core/nle_payload.py 建構），這裡不造欄位、
 * 不猜座標，只把既有欄位畫成圖層：
 *   still      → clip.still（contain，已含文字底板合成）＋ clip.overlays
 *   transition → 全畫幅 <video>（inset:0，object-fit:cover）
 *   video      → bgStill（底）→ board（依 clip.boardAbove 在 video 上／下）
 *                → video（videoRect 定位）→ text（1920×1080 透明 PNG）→ overlays（最上層）
 *
 * 入出點：載入時 currentTime = clip.in；播到 clip.out 就暫停，絕不播到原片尾；
 * 切換片段不自動播放（不搶聲），播放與否一律由使用者點播放鍵決定。
 * 刷新：chugenRefreshPreview() 只重拉同一段 payload，換 text／overlays／board／still
 * 四層，<video> 的 src 與 currentTime 一個都不碰（不重載視頻流）。
 */
(function () {
  'use strict';

  var DEFAULT_RECT = { l: 0.0, t: 0.0, h: 1080 };
  var OUT_EPS = 0.02;   // 到出點的容差（秒）：誤差內就停，不會多播一格
  var RAIL_MAX = 1000;  // 進度條刻度數（整數，避免浮點字串互相比較）

  var state = {
    section: 'main', index: 0, clip: null, kind: 'still',
    playing: false, clock: 0, raf: 0, last: 0, src: ''
  };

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

  function els() {
    return {
      stage: byId('wb-stage'), bg: byId('wb-stage-bg'), board: byId('wb-stage-board'),
      video: byId('wb-player'), still: byId('wb-stage-still'), text: byId('wb-stage-text'),
      overlays: byId('wb-stage-overlays'), empty: byId('wb-stage-empty'),
      play: byId('wb-play'), seek: byId('wb-seek'),
      time: byId('wb-time'), range: byId('wb-range')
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

  function clipBounds(clip) {
    var lo = num(clip && clip.in, 0);
    var hi = num(clip && clip.out, num(clip && clip.dur, lo));
    return { lo: lo, hi: Math.max(lo + 0.001, hi) };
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
      img.style.left = (num(ov.x, 0.5) * 100) + '%';     // 0–1 中心比例
      img.style.top = (num(ov.y, 0.5) * 100) + '%';
      img.style.width = (num(ov.scale, 0.25) * 100) + '%'; // 占畫布寬度比例
      img.style.opacity = String(clamp(num(ov.opacity, 1), 0, 1));
      host.appendChild(img);                              // 垂直位置由 CSS translate(-50%) 對中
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

  // ---------------------------------------------------------------- 影片層
  function onVideoMetadata() {
    var video = byId('wb-player');
    var clip = state.clip;
    if (!video || !clip) return;
    var bounds = clipBounds(clip);
    try {
      video.currentTime = clamp(num(clip.in, 0), bounds.lo, bounds.hi);
    } catch (err) {
      // 少數容器在 metadata 之後才可 seek：維持 0 秒，下一趟 play 會再夾一次。
    }
    state.clock = num(clip.in, 0);
    syncControls();
  }

  function wireVideo() {
    var video = byId('wb-player');
    if (!video) return;
    video.onloadedmetadata = onVideoMetadata;
    video.ontimeupdate = function () {
      if (state.playing) return;
      state.clock = video.currentTime;
      syncControls();
    };
    video.onplay = function () {
      if (state.kind === 'still') return;
      state.playing = true;
      state.last = 0;
      if (!state.raf) state.raf = requestAnimationFrame(loop);
      syncControls();
    };
    video.onpause = function () {
      if (!state.playing) return;
      state.playing = false;
      if (state.raf) { cancelAnimationFrame(state.raf); state.raf = 0; }
      syncControls();
    };
    video.onended = function () { stop(); };
  }

  function bindVideo(clip, keep) {
    var video = byId('wb-player');
    if (!video) return;
    var kind = String(clip.kind || 'still');
    var src = String(clip.src || '');
    var playable = (kind === 'video' || kind === 'transition') && !!src;
    if (!playable) {
      stop();
      video.removeAttribute('src');
      video.dataset.src = '';
      state.src = '';
      state.clock = num(clip.in, 0);
      show(video, false);
      return;
    }
    placeVideo(clip);
    show(video, true);
    // 同一支片又只是刷新文案／貼圖：什麼都不動，保留播放進度與已緩衝的流。
    if (keep && video.dataset.src === src) return;
    state.src = src;
    state.clock = num(clip.in, 0);
    stop();
    video.dataset.src = src;
    wireVideo();          // 先掛好 onloadedmetadata 再換源，否則入點那一次 seek 會漏掉
    video.src = src;
    syncControls();
  }

  // ---------------------------------------------------------------- 播放控制
  function syncControls() {
    var e = els();
    var clip = state.clip;
    if (!clip) return;
    var bounds = clipBounds(clip);
    var span = Math.max(0.001, bounds.hi - bounds.lo);
    var ratio = clamp((state.clock - bounds.lo) / span, 0, 1);
    if (e.seek && document.activeElement !== e.seek) {
      e.seek.value = String(Math.round(ratio * RAIL_MAX));
    }
    if (e.time) e.time.textContent = state.clock.toFixed(1) + ' / ' + bounds.hi.toFixed(1) + 's';
    if (e.range) {
      e.range.textContent = '入 ' + bounds.lo.toFixed(1) + 's ｜ 出 ' + bounds.hi.toFixed(1) + 's';
    }
    if (e.play) {
      e.play.textContent = state.playing ? '❚❚' : '▶';
      e.play.title = state.playing ? '暫停' : '播放';
      e.play.setAttribute('aria-label', e.play.title);
    }
  }

  function seekToRatio(ratio) {
    var clip = state.clip;
    if (!clip) return;
    var bounds = clipBounds(clip);
    var target = bounds.lo + clamp(num(ratio, 0), 0, 1) * (bounds.hi - bounds.lo);
    state.clock = target;
    var video = byId('wb-player');
    if (state.kind !== 'still' && video) {
      try {
        video.currentTime = target;
      } catch (err) {
        // 尚未可 seek：進度條照樣更新，影片位置等 play 再夾。
      }
    }
    syncControls();
  }

  function stop() {
    state.playing = false;
    state.last = 0;
    if (state.raf) { cancelAnimationFrame(state.raf); state.raf = 0; }
    var video = byId('wb-player');
    if (video && !video.paused) {
      try {
        video.pause();
      } catch (err) {
        // 已經卸載的 <video> 會丟在這裡，忽略即可。
      }
    }
    syncControls();
  }

  function loop() {
    state.raf = 0;
    if (!state.playing || !state.clip) return;
    var video = byId('wb-player');
    var bounds = clipBounds(state.clip);
    if (state.kind === 'still') {
      var stamp = now();
      var previous = state.last || stamp;
      state.clock += Math.max(0, (stamp - previous) / 1000);
      state.last = stamp;
      if (state.clock >= bounds.hi - OUT_EPS) { state.clock = bounds.hi; stop(); }
    } else if (video) {
      if (video.currentTime >= bounds.hi - OUT_EPS) {
        state.clock = bounds.hi;
        stop();          // 到出點就停：不會繼續播到原視頻末尾
      } else {
        state.clock = video.currentTime;
      }
    }
    syncControls();
    if (state.playing) state.raf = requestAnimationFrame(loop);
  }

  function play() {
    var clip = state.clip;
    if (!clip) return;
    var bounds = clipBounds(clip);
    if (state.clock >= bounds.hi - OUT_EPS) seekToRatio(0);   // 停在出點：回到入點重播
    state.playing = true;
    state.last = 0;
    var video = byId('wb-player');
    if (state.kind !== 'still' && video) {
      if (video.currentTime < bounds.lo - 0.05 || video.currentTime >= bounds.hi) {
        try {
          video.currentTime = bounds.lo;
        } catch (err) {
          // 同上：不可 seek 時就從現位置播，出點照樣由 loop 夾。
        }
      }
      var started = video.play();
      if (started && started.catch) started.catch(function () { stop(); });
    }
    if (!state.raf) state.raf = requestAnimationFrame(loop);
    syncControls();
  }

  function toggle() { if (state.playing) stop(); else play(); }

  function wireControls() {
    var e = els();
    if (e.play) e.play.onclick = toggle;
    if (e.seek) {
      e.seek.oninput = function () { seekToRatio(num(e.seek.value, 0) / RAIL_MAX); };
    }
    wireVideo();
  }

  // ---------------------------------------------------------------- 對外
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

  function applyClip(clip, keepVideo) {
    state.clip = clip;
    state.kind = String(clip.kind || 'still');
    applyLayers(clip);
    bindVideo(clip, keepVideo);
    wireControls();
    if (!keepVideo) state.playing = false;
    syncControls();
  }

  async function load(section, index) {
    var payload = await fetchPayload(section, index);
    if (!payload) return false;
    var clip = (payload.clips || [])[payload.current];
    if (!clip) return false;
    state.section = String(payload.selSection || section || 'main');
    state.index = num(payload.selIdx, num(index, 0));
    applyClip(clip, false);
    return true;
  }

  async function refresh(section, index) {
    var targetSection = section || state.section;
    var targetIndex = (index === undefined || index === null) ? state.index : num(index, 0);
    var payload = await fetchPayload(targetSection, targetIndex);
    if (!payload) return false;
    var clip = (payload.clips || [])[payload.current];
    if (!clip) return false;
    var sameClip = !!state.clip && state.clip.key === clip.key;
    var sameSrc = !!state.clip && String(state.clip.src || '') === String(clip.src || '');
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

  window.chugenPlayer = { load: load, refresh: refresh, toggle: toggle, stop: stop };
  // 舊呼叫點（edit_panels 的監視器、edit_inspector 的預覽刷新）名稱不變，實作換成這支。
  window.chugenLoadPlayer = function (section, index) { return load(section, index); };
  window.chugenRefreshPreview = function (section, index) { return refresh(section, index); };
}());
