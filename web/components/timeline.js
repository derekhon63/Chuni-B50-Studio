/*
 * timeline.js - 水平多軌時間軸（NiceGUI 版掛載器）。
 *
 * 舊版 `_NLE_JS` 是 Streamlit v2 雙向元件：component.data 進、setTriggerValue('action') 出，
 * 每次事件都靠 rerun 重掛。v2 改成三層後，這個檔案只換橋接層，JS 主體（renderTimeline /
 * 拖放 / 伸縮 / 播放頭）逐行保留，不改寫、不優化：
 *
 *   mount(el, payloadJson)  頁面 div + 伺服器 payload → 注入 TEMPLATE_HTML 後跑主體
 *   emit(action)            POST /api/edit/event；{ok,payload} → update(payload)
 *   update(payloadJson)     重掛（window.__chugenNlePrefs 的 zoom / scrollLeft 會保留）
 *
 * 由 NiceGUI 頁面以 `window.chugenTimeline.mount(el, payload)` 呼叫；
 * 樣式在 web/components/timeline.css（所有選擇器都包在 #nle-shell 下），頁面需一併載入。
 * TEMPLATE_HTML 與 web/components/timeline.html 內容必須一致（tests/test_edit_api.py 會比對）。
 */
(function () {
  'use strict';

  // 與 web/components/timeline.html 完全一致（舊 _NLE_HTML 原樣轉成模板字串）。
  const TEMPLATE_HTML = `<div class="nle-shell" id="nle-shell">
  <div class="nle-toolbar">
    <div class="nle-tb-group">
      <button type="button" class="nle-btn" data-act="add_intro" title="在尾端新增片頭頁">+片頭</button>
      <button type="button" class="nle-btn" data-act="add_ending" title="在尾端新增片尾頁">+片尾</button>
      <span class="nle-sep"></span>
      <button type="button" class="nle-btn" data-act="move_left" title="將選中片段左移一位">◀</button>
      <button type="button" class="nle-btn" data-act="move_right" title="將選中片段右移一位">▶</button>
      <button type="button" class="nle-btn" data-act="split_clip" title="剃刀工具：在目前播放頭位置將片段的影片與評論剪開成兩段（可拖動播放進度或點擊時間標尺定位切點）">✂ 剪開</button>
      <button type="button" class="nle-btn" data-act="sort_countdown" title="一鍵按 N20 → N1 → B30 → B1 倒序重排曲目">↕ 倒序</button>
      <button type="button" class="nle-btn nle-btn-danger" data-act="delete" title="從時間軸移除選中片段">✕ 移除</button>
    </div>
    <div class="nle-tb-group">
      <label class="nle-zoom-label">⇔ 縮放 <input type="range" id="nle-zoom" min="4" max="32" value="16" /></label>
      <span class="nle-tc" id="nle-tc">00:00 / 00:00</span>
      <span class="nle-sel-pill" id="nle-sel-pill">未選擇</span>
    </div>
  </div>
  <div class="nle-viewport" id="nle-viewport">
    <div class="nle-stage" id="nle-stage"></div>
  </div>
</div>
`;

  // 目前掛載的 { el, data }：update() 用同一個 el 重掛；emit 失敗時拿 data 回滾。
  let active = null;
  // 舊主體會在 window 上註冊播放頭事件；換掛載時先拆掉舊的，避免 listener 累積。
  let liveHandler = null;
  // 事件請求序號：只採信最後一次請求的回應，避免連點時舊回應蓋掉新狀態。
  let requestSeq = 0;
  // A1 波形快取：整條時間軸只抓一次；縮放／捲動／選取只重畫 canvas，不重抓。
  // `waveformSig` 是「目前這份 peaks 對應的片段簽章」，只有片段或入出點變了才換。
  let waveformPeaks = {};
  let waveformSig = '';
  let waveformSeq = 0;

  function toPayload(value) {
    if (typeof value === 'string') {
      try {
        return JSON.parse(value);
      } catch (err) {
        return null;
      }
    }
    return (value && typeof value === 'object') ? value : null;
  }

  function notify(message) {
    const text = String(message || tr('error', '时间轴操作失败'));
    if (typeof window.__chugenToast === 'function') {
      window.__chugenToast(text);
    } else {
      console.warn('[chugen-timeline] ' + text);
    }
  }

  function tr(key, fallback, vars) {
    const dict = window.__chugenI18n || {};
    let text = dict['js.timeline.' + key];
    if (typeof text !== 'string' || !text) text = fallback;
    if (vars) {
      Object.keys(vars).forEach(function (name) {
        text = text.split('{' + name + '}').join(String(vars[name]));
      });
    }
    return text;
  }

  // TEMPLATE_HTML 必須與 timeline.html 逐字一致，所以雙語替換只在掛載後做。
  function applyStaticI18n(root) {
    const buttons = {
      add_intro: ['add_intro', '+片头', 'add_intro_title', '在末尾新增片头页'],
      add_ending: ['add_ending', '+片尾', 'add_ending_title', '在末尾新增片尾页'],
      move_left: [null, null, 'move_left_title', '将选中片段左移一位'],
      move_right: [null, null, 'move_right_title', '将选中片段右移一位'],
      split_clip: ['split', '✂ 剪开', 'split_title', '剃刀工具：在当前播放头位置将片段的视频与评论剪开成两段（可拖动播放进度或点击时间标尺定位切点）'],
      sort_countdown: ['sort', '↕ 倒序', 'sort_title', '一键按 N20 → N1 → B30 → B1 倒序重排曲目'],
      delete: ['delete', '✕ 移除', 'delete_title', '从时间轴移除选中片段'],
    };
    Object.keys(buttons).forEach(function (act) {
      const el = root.querySelector('[data-act="' + act + '"]');
      if (!el) return;
      const spec = buttons[act];
      if (spec[0]) el.textContent = tr(spec[0], spec[1]);
      el.title = tr(spec[2], spec[3]);
    });
    const zoomLabel = root.querySelector('.nle-zoom-label');
    if (zoomLabel && zoomLabel.firstChild) {
      zoomLabel.firstChild.nodeValue = tr('zoom', '⇔ 缩放') + ' ';
    }
    const pill = root.querySelector('#nle-sel-pill');
    if (pill) pill.textContent = tr('no_selection', '未选择');
  }

  function mountNle(component) {
  const { data, emit, parentElement } = component;
  if (!data) return;

  const root = parentElement.querySelector('#nle-shell');
  const viewport = parentElement.querySelector('#nle-viewport');
  const stage = parentElement.querySelector('#nle-stage');
  const zoomInput = parentElement.querySelector('#nle-zoom');
  const tcEl = parentElement.querySelector('#nle-tc');
  const selPillEl = parentElement.querySelector('#nle-sel-pill');
  if (!root || !viewport || !stage) return;
  applyStaticI18n(parentElement);

  if (!window.__chugenNlePrefs) {
    window.__chugenNlePrefs = { zoom: 16, scrollLeft: 0 };
  }
  const prefs = window.__chugenNlePrefs;
  zoomInput.value = String(prefs.zoom);

  const DIFF_COLORS = {
    BASIC: '#22c55e',
    ADVANCED: '#f59e0b',
    EXPERT: '#ef4444',
    MASTER: '#a855f7',
    ULTIMA: '#e11d48',
  };

  function esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtTime(sec) {
    const s = Math.max(0, Math.round(Number(sec || 0)));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }

  // A1 波形的簽章：只含「波形會變」的欄位（片段身分＋入出點＋靜音），
  // 選取／縮放／捲動都不在內，所以點一下不會重抓。
  function waveformSignature(items) {
    return JSON.stringify(items.map((it) => [
      it.section,
      it.idx,
      it.label || '',
      it.sub || '',
      Math.round(Number(it.dur || 0) * 1000),
      Math.round(Number(it.start || 0) * 1000),
      Math.round(Number(it.end || 0) * 1000),
      Boolean(it.no_sound),
    ]));
  }

  // A1 軌真實 dB 折線圖（由底往上繪製，帶淡色填底，不標紅）。
  // 沒有波形資料（未載入／缺片／無音軌）畫一條貼底細線。
  function drawWaveforms() {
    const dark = document.body.classList.contains('body--dark');
    const waveColor = dark ? '#67e8f9' : '#0e7490';
    const fillColor = dark ? 'rgba(103, 232, 249, 0.16)' : 'rgba(14, 116, 144, 0.14)';
    const baseColor = dark ? 'rgba(163, 163, 163, 0.45)' : 'rgba(14, 116, 144, 0.35)';
    const dpr = Math.max(1, Number(window.devicePixelRatio) || 1);
    stage.querySelectorAll('canvas.nle-wave-canvas').forEach((canvas) => {
      const rawW = canvas.clientWidth || 0;
      const rawH = canvas.clientHeight || 0;
      if (!rawW || !rawH) return; // 尚未佈局（例如頁面被隱藏）就先不畫
      const cssW = Math.round(rawW);
      const cssH = Math.round(rawH);
      const pxW = Math.max(1, Math.round(cssW * dpr));
      const pxH = Math.max(1, Math.round(cssH * dpr));
      if (canvas.width !== pxW || canvas.height !== pxH) {
        canvas.width = pxW;
        canvas.height = pxH;
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, pxW, pxH);
      const padY = Math.max(1, dpr * 1.5);
      const baseY = pxH - padY;
      const usableH = Math.max(1, baseY - padY);
      const wf = waveformPeaks[canvas.dataset.wfKey || ''];
      const peaks = (wf && wf.status === 'ok' && Array.isArray(wf.peaks)) ? wf.peaks : [];
      if (!peaks.length) {
        ctx.strokeStyle = baseColor;
        ctx.lineWidth = dpr;
        ctx.beginPath();
        ctx.moveTo(0, baseY);
        ctx.lineTo(pxW, baseY);
        ctx.stroke();
        return;
      }
      // 音遊曲多數落在 -18 dB ~ 0 dB（原 -60~0 dB 的 0.70~1.00），把底線拉高到 -18 dB 放大起伏。
      const FLOOR_NORM = 0.70;
      const n = peaks.length;
      const xOf = (i) => (n > 1 ? (i / (n - 1)) * pxW : pxW / 2);
      const yOf = (v) => {
        const raw = Math.max(0, Math.min(1, Number(v) || 0));
        const scaled = Math.max(0, Math.min(1, (raw - FLOOR_NORM) / (1 - FLOOR_NORM)));
        return baseY - scaled * usableH;
      };

      ctx.beginPath();
      ctx.moveTo(xOf(0), baseY);
      for (let i = 0; i < n; i += 1) {
        ctx.lineTo(xOf(i), yOf(peaks[i]));
      }
      ctx.lineTo(xOf(n - 1), baseY);
      ctx.closePath();
      ctx.fillStyle = fillColor;
      ctx.fill();

      ctx.beginPath();
      for (let i = 0; i < n; i += 1) {
        const x = xOf(i);
        const y = yOf(peaks[i]);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = waveColor;
      ctx.lineWidth = Math.max(1, dpr * 1.25);
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.stroke();
    });
  }

  // 簽章沒變就直接重畫（用快取）；變了才背景抓一次。抓取不擋時間軸首屏，
  // 回應回來前先畫中線；舊回應（簽章已換）直接丟掉。
  function ensureWaveforms(sig) {
    if (sig === waveformSig) {
      drawWaveforms();
      return;
    }
    waveformSig = sig;
    waveformPeaks = {};
    if (!allItems.length) return;
    const seq = ++waveformSeq;
    fetch('/api/edit/waveforms', { headers: { Accept: 'application/json' } })
      .then((res) => res.json().catch(() => null).then((body) => ({ res, body })))
      .then((result) => {
        if (seq !== waveformSeq) return;
        const { res, body } = result;
        if (!res.ok || !body || body.ok !== true) {
          console.warn('[chugen-timeline] 波形載入失敗：',
            (body && body.message) || ('HTTP ' + res.status));
          return;
        }
        waveformPeaks = (body.waveforms && typeof body.waveforms === 'object')
          ? body.waveforms
          : {};
        drawWaveforms();
      })
      .catch(() => null);
  }

  function emitAction(payload) {
    prefs.scrollLeft = viewport.scrollLeft;
    // NiceGUI 橋接：nonce / rerun 去重整段刪掉；改成把事件送到 FastAPI，回應的 payload 再重掛。
    emit(payload);
  }

  const allItems = [];
  let cursorSec = 0;
  for (const sec of ['intro', 'main', 'ending']) {
    const arr = data[sec] || [];
    arr.forEach((it, idx) => {
      const dur = Math.max(1, Number(it.duration || 10));
      allItems.push({ ...it, section: sec, idx, startSec: cursorSec, dur });
      cursorSec += dur;
    });
  }
  const totalSec = Math.max(1, cursorSec);
  let cutOffsetSec = null;

  function renderTimeline() {
    cutOffsetSec = null;
    const pxPerSec = Number(zoomInput.value || 16);
    prefs.zoom = pxPerSec;

    const HDR_W = 82;
    const LANE_PAD = 6;
    const GAP = 2;

    let accX = 0;
    let playheadX = HDR_W + LANE_PAD;
    let playheadSec = 0;
    let activeMeta = null;

    const positioned = allItems.map((it) => {
      const w = Math.max(76, Math.round(it.dur * pxPerSec));
      const isSel = it.section === data.sel_section && it.idx === data.sel_idx;
      const startX = accX;
      if (isSel) {
        playheadX = HDR_W + LANE_PAD + startX;
        playheadSec = it.startSec;
        activeMeta = it;
      }
      accX += w + GAP;
      return { ...it, w, startX, isSel };
    });

    const contentWidth = Math.max(680, accX + 80);
    const totalStageWidth = HDR_W + LANE_PAD + contentWidth;

    tcEl.textContent = `${fmtTime(playheadSec)} / ${fmtTime(totalSec)}`;
    selPillEl.textContent = activeMeta
      ? `${activeMeta.label} (${activeMeta.dur}s)`
      : tr('no_clip', '未选择片段');

    // 標尺刻度
    const tickStep = pxPerSec >= 22 ? 5 : 10;
    let ticksHtml = '';
    for (let t = 0; t <= totalSec + tickStep; t += tickStep) {
      const x = Math.round(t * pxPerSec);
      const isMajor = t % (tickStep * 2) === 0 || t === 0;
      ticksHtml += `<div class="nle-tick ${isMajor ? 'major' : 'minor'}" style="left:${x}px">${isMajor ? `<span class="nle-tick-lbl">${fmtTime(t)}</span>` : ''}</div>`;
    }

    const v2Html = positioned.map((it) => {
      const segs = it.text_segments || [];
      if (segs.length > 1) {
        const subHtml = segs.map((sg, sIdx) => {
          const hasTxt = Boolean((sg.text_preview || '').trim());
          const isSubSel = it.isSel && Number(data.sel_text_seg_idx || 0) === sIdx;
          const cls = `${hasTxt ? 'has-txt' : 'empty-txt'} ${isSubSel ? 'selected' : ''}`;
          const txt = hasTxt ? esc(sg.text_preview) : tr('segment', `段${sIdx + 1}`, { index: sIdx + 1 });
          const segTitle = tr('segment_title', `文字段 ${sIdx + 1} (${sg.start}s~${sg.end}s): ${sg.text_preview || '空白'}`,
            { index: sIdx + 1, start: sg.start, end: sg.end, text: sg.text_preview || tr('blank', '空白') });          return `<div class="nle-v2-sub ${cls}" data-sec="${it.section}" data-idx="${it.idx}" data-seg="${sIdx}" style="flex:${Math.max(1, sg.dur)}" title="${esc(segTitle)}">${txt}</div>`;
        }).join('');
        return `<div class="nle-v2-group" data-sec="${it.section}" data-idx="${it.idx}" style="width:${it.w}px">${subHtml}</div>`;
      }
      const hasTxt = Boolean((it.text_preview || '').trim());
      const cls = `${hasTxt ? 'has-txt' : 'empty-txt'} ${it.isSel ? 'selected' : ''}`;
      const txt = hasTxt ? esc(it.text_preview) : tr('no_comment', '（无评论）');
      return `<div class="nle-v2-block ${cls}" data-sec="${it.section}" data-idx="${it.idx}" style="width:${it.w}px" title="${esc(it.text_preview || tr('click_edit_comment', '点击编辑评论'))}">${txt}</div>`;
    }).join('');

    const v1Html = positioned.map((it) => {
      const secCls = it.is_transition ? 'sec-trans' : `sec-${it.section}`;
      const selCls = it.isSel ? 'selected' : '';
      const stripe = (it.section === 'main' && !it.is_transition)
        ? `<div class="diff-stripe" style="background:${DIFF_COLORS[it.diff] || '#a855f7'}"></div>`
        : '';
      const statusDots = it.is_transition
        ? tr('transition', '▧过渡')
        : (it.section === 'main'
            ? `${it.has_image ? '◫' : '⚠'}${it.has_video ? '▣' : '…'}`
            : (it.no_overlay ? tr('no_overlay', '无底图') : tr('intro_page', '介绍页')));
      const dragTitle = tr('drag_title', `${it.label} (${it.dur}s) — 点击选取 / 拖曳换位 / 拖拉右缘调时长`,
        { label: it.label, duration: it.dur });
      return `
        <div class="nle-v1-block ${secCls} ${selCls}" draggable="true" data-sec="${it.section}" data-idx="${it.idx}" data-dur="${it.dur}" style="width:${it.w}px" title="${esc(dragTitle)}">
          ${stripe}
          <div class="nle-v1-top">
            <span>${esc(it.sub || it.diff || '')}</span>
            <span>${statusDots}</span>
          </div>
          <div class="nle-v1-title">${esc(it.label)}</div>
          <div class="nle-v1-bot">
            <span class="nle-dur-tag">${it.dur}s</span>
            <span>${it.section === 'main' ? `${it.start}s~${it.end}s` : ''}</span>
          </div>
          <div class="trim-handle" data-sec="${it.section}" data-idx="${it.idx}" title="${tr('trim_title', '拖拉调整时长')}"></div>
        </div>
      `;
    }).join('');

    const a1Html = positioned.map((it) => {
      const muted = Boolean(it.no_sound);
      const selCls = it.isSel ? 'selected' : '';
      // 靜音段維持「⊘ 静音」；其餘先掛空 canvas，波形由背景抓取後就地補畫。
      const inner = muted
        ? `<span>${tr('muted', '⊘ 静音')}</span>`
        : `<canvas class="nle-wave-canvas" data-wf-key="${it.section}:${it.idx}"></canvas><span class="nle-a1-tag">BGM</span>`;
      return `
        <div class="nle-a1-block ${muted ? 'muted-audio' : ''} ${selCls}" data-sec="${it.section}" data-idx="${it.idx}" style="width:${it.w}px">
          ${inner}
        </div>
      `;
    }).join('');

    window.__chugenNleLayout = { items: positioned, hdr: HDR_W, pad: LANE_PAD, gap: GAP, totalSec: totalSec };
    stage.style.width = `${totalStageWidth}px`;
    stage.innerHTML = `
      <div class="nle-playhead" id="nle-playhead" style="left:${playheadX}px"></div>
      <div class="nle-row">
        <div class="nle-hdr">${tr('timeline_header', '↔ 时间轴')}<small>${fmtTime(totalSec)}</small></div>
        <div class="nle-lane nle-ruler-lane" id="nle-ruler" style="width:${contentWidth}px">${ticksHtml}</div>
      </div>
      <div class="nle-row">
        <div class="nle-hdr">${tr('comment_header', '▭ 评论')}<small>${tr('comment_sub', 'V2 文字')}</small></div>
        <div class="nle-lane" style="width:${contentWidth}px">${v2Html}</div>
      </div>
      <div class="nle-row">
        <div class="nle-hdr">${tr('video_header', '▣ 画面')}<small>${tr('video_sub', 'V1 轨道')}</small></div>
        <div class="nle-lane" style="width:${contentWidth}px">${v1Html}</div>
      </div>
      <div class="nle-row">
        <div class="nle-hdr">${tr('audio_header', '♪ 音频')}<small>${tr('audio_sub', 'A1 轨')}</small></div>
        <div class="nle-lane" style="width:${contentWidth}px">${a1Html}</div>
      </div>
    `;

    // 恢復捲動位置，若選中塊不在可視區才微調捲動
    if (prefs.scrollLeft > 0) {
      viewport.scrollLeft = prefs.scrollLeft;
    }
    const selEl = stage.querySelector('.nle-v1-block.selected');
    if (selEl) {
      const leftBound = viewport.scrollLeft + HDR_W;
      const rightBound = viewport.scrollLeft + viewport.clientWidth - 20;
      const elLeft = selEl.offsetLeft;
      const elRight = elLeft + selEl.offsetWidth;
      if (elLeft < leftBound || elRight > rightBound) {
        viewport.scrollLeft = Math.max(0, elLeft - HDR_W - 40);
        prefs.scrollLeft = viewport.scrollLeft;
      }
    }

    applyLivePlayhead();

    // 波形先畫中線（首屏立刻有回饋），再依簽章決定是否背景抓取；縮放／選取只會走到重畫。
    drawWaveforms();
    ensureWaveforms(waveformSignature(positioned));

    // 1. 點擊時間標尺跳轉或設定當前片段切點
    const ruler = stage.querySelector('#nle-ruler');    if (ruler) {
      ruler.onclick = (e) => {
        const rect = ruler.getBoundingClientRect();
        const clickX = Math.max(0, e.clientX - rect.left);
        const targetSec = clickX / pxPerSec;
        let hit = positioned.find(
          (it) => clickX >= LANE_PAD + it.startX && clickX <= LANE_PAD + it.startX + it.w
        );
        if (!hit) {
          hit = positioned[positioned.length - 1];
          for (const it of positioned) {
            if (targetSec >= it.startSec && targetSec <= it.startSec + it.dur) {
              hit = it;
              break;
            }
          }
        }
        if (!hit) return;
        if (hit.section === data.sel_section && hit.idx === data.sel_idx && hit.dur >= 2) {
          const frac = Math.max(0, Math.min(1, (clickX - LANE_PAD - hit.startX) / Math.max(1, hit.w)));
          const off = Math.max(1, Math.min(hit.dur - 1, Math.round(frac * hit.dur)));
          cutOffsetSec = off;
          const ph = stage.querySelector('#nle-playhead');
          if (ph) {
            ph.style.left = `${HDR_W + LANE_PAD + hit.startX + (off / hit.dur) * hit.w}px`;
          }
          tcEl.textContent = tr('cut_hint', `${fmtTime(hit.startSec + off)} / ${fmtTime(totalSec)} (切点 +${off}s)`,
            { current: fmtTime(hit.startSec + off), total: fmtTime(totalSec), offset: off });
          return;
        }
        emitAction({ type: 'select', section: hit.section, idx: hit.idx });
      };
    }

    // 2. 點擊 V2 / V1 / A1 選取片段（含文字分段）
    stage.querySelectorAll('.nle-v2-sub').forEach((el) => {
      el.onclick = (e) => {
        e.stopPropagation();
        emitAction({
          type: 'select_text_seg',
          section: el.dataset.sec,
          idx: Number(el.dataset.idx),
          seg_idx: Number(el.dataset.seg),
        });
      };
    });
    stage.querySelectorAll('.nle-v2-block, .nle-a1-block').forEach((el) => {
      el.onclick = () => emitAction({ type: 'select', section: el.dataset.sec, idx: Number(el.dataset.idx) });
    });

    let dragState = null;
    let isTrimming = false;
    let autoScrollVel = 0;
    let autoScrollRaf = 0;

    function stopAutoScroll() {
      autoScrollVel = 0;
      if (autoScrollRaf) {
        cancelAnimationFrame(autoScrollRaf);
        autoScrollRaf = 0;
      }
    }

    function updateAutoScroll(clientX) {
      if (!dragState) { stopAutoScroll(); return; }
      const rect = viewport.getBoundingClientRect();
      const EDGE = 84;
      const MAX_SPEED = 24;
      const leftBound = rect.left + HDR_W + EDGE;
      const rightBound = rect.right - EDGE;
      if (clientX < leftBound) {
        const ratio = Math.min(1, Math.max(0.15, (leftBound - clientX) / (EDGE + HDR_W)));
        autoScrollVel = -Math.round(MAX_SPEED * ratio);
      } else if (clientX > rightBound) {
        const ratio = Math.min(1, Math.max(0.15, (clientX - rightBound) / EDGE));
        autoScrollVel = Math.round(MAX_SPEED * ratio);
      } else {
        stopAutoScroll();
        return;
      }
      if (!autoScrollRaf) {
        const tick = () => {
          if (!dragState || !autoScrollVel) { autoScrollRaf = 0; return; }
          viewport.scrollLeft += autoScrollVel;
          prefs.scrollLeft = viewport.scrollLeft;
          autoScrollRaf = requestAnimationFrame(tick);
        };
        autoScrollRaf = requestAnimationFrame(tick);
      }
    }

    root.ondragover = (e) => {
      if (!dragState) return;
      e.preventDefault();
      updateAutoScroll(e.clientX);
    };
    root.ondrop = () => { stopAutoScroll(); };

    stage.querySelectorAll('.nle-v1-block').forEach((block) => {
      block.onclick = (e) => {
        if (isTrimming || e.target.classList.contains('trim-handle')) return;
        emitAction({ type: 'select', section: block.dataset.sec, idx: Number(block.dataset.idx) });
      };

      block.ondragstart = (e) => {
        if (isTrimming) { e.preventDefault(); return; }
        dragState = { section: block.dataset.sec, idx: Number(block.dataset.idx) };
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', `${dragState.section}:${dragState.idx}`);
      };

      block.ondragend = () => {
        stopAutoScroll();
        dragState = null;
        stage.querySelectorAll('.nle-v1-block.drag-over').forEach((el) => el.classList.remove('drag-over'));
      };

      block.ondragover = (e) => {
        if (dragState && dragState.section === block.dataset.sec) {
          e.preventDefault();
          block.classList.add('drag-over');
          updateAutoScroll(e.clientX);
        }
      };

      block.ondragleave = () => block.classList.remove('drag-over');

      block.ondrop = (e) => {
        e.preventDefault();
        block.classList.remove('drag-over');
        stopAutoScroll();
        if (!dragState) return;
        const toSec = block.dataset.sec;
        const toIdx = Number(block.dataset.idx);
        if (dragState.section === toSec && dragState.idx !== toIdx) {
          emitAction({ type: 'reorder', section: toSec, from_idx: dragState.idx, to_idx: toIdx });
        }
        dragState = null;
      };
    });

    // 3. 右側拖曳調整時長
    stage.querySelectorAll('.trim-handle').forEach((handle) => {
      handle.onpointerdown = (e) => {
        e.stopPropagation();
        e.preventDefault();
        isTrimming = true;
        handle.classList.add('active');
        handle.setPointerCapture(e.pointerId);

        const sec = handle.dataset.sec;
        const idx = Number(handle.dataset.idx);
        const v1Block = handle.closest('.nle-v1-block');
        const v2Block = stage.querySelector(
          `.nle-v2-block[data-sec="${sec}"][data-idx="${idx}"], `
          + `.nle-v2-group[data-sec="${sec}"][data-idx="${idx}"]`);
        const a1Block = stage.querySelector(`.nle-a1-block[data-sec="${sec}"][data-idx="${idx}"]`);
        const durTag = v1Block.querySelector('.nle-dur-tag');
        const origDur = Number(v1Block.dataset.dur || 10);
        const startX = e.clientX;
        const origW = v1Block.offsetWidth;
        const maxDur = sec === 'main' ? 180 : 60;
        let nextDur = origDur;

        handle.onpointermove = (mv) => {
          const dx = mv.clientX - startX;
          const nextW = Math.max(48, origW + dx);
          nextDur = Math.max(1, Math.min(maxDur, Math.round(origDur + dx / pxPerSec)));
          const pxW = `${Math.round(nextW)}px`;
          v1Block.style.width = pxW;
          if (v2Block) v2Block.style.width = pxW;
          if (a1Block) a1Block.style.width = pxW;
          if (durTag) durTag.textContent = `${origDur}s → ${nextDur}s`;
        };

        const finishTrim = () => {
          handle.onpointermove = null;
          handle.onpointerup = null;
          handle.onpointercancel = null;
          handle.classList.remove('active');
          setTimeout(() => { isTrimming = false; }, 50);
          // 拖曳期間塊寬已變，canvas 位圖要按新尺寸重畫（快取還在，不會重抓）。
          drawWaveforms();
          if (nextDur !== origDur) {
            emitAction({ type: 'resize', section: sec, idx, duration: nextDur });
          } else {
            renderTimeline();
          }
        };
        handle.onpointerup = finishTrim;
        handle.onpointercancel = finishTrim;
      };
    });
  }

  // 播放器（Program 監視器）會用 window 自訂事件把播放頭位置送過來；
  // 這裡只重畫 #nle-playhead 與時碼，不重繪整條時間軸。
  function applyLivePlayhead() {
    clearTimeout(window.__chugenNlePhTimer);
    window.__chugenNlePhTimer = setTimeout(() => {
      const layout = window.__chugenNleLayout;
      const ph = stage.querySelector('#nle-playhead');
      if (!layout || !ph) return;
      const live = window.__chugenNlePlayhead;
      let x = null;
      let sec = null;
      if (live) {
        const it = layout.items.find((i) => i.section === live.section && i.idx === live.idx);
        if (it) {
          let frac;
          if (it.section === 'main' && Number.isFinite(Number(it.start)) && Number.isFinite(Number(it.end))) {
            const inS = Number(it.start);
            const span = Math.max(0.1, Number(it.end) - inS);
            frac = (Number(live.t) - inS) / span;
          } else {
            frac = Number(live.t) / Math.max(0.1, it.dur);
          }
          const f = Math.max(0, Math.min(1, frac || 0));
          x = layout.hdr + layout.pad + it.startX + f * it.w;
          sec = it.startSec + f * it.dur;
        }
      }
      if (x === null) {
        const sel = layout.items.find((i) => i.isSel);
        if (!sel) return;
        x = layout.hdr + layout.pad + sel.startX;
        sec = sel.startSec;
      }
      ph.style.left = `${x}px`;
      if (tcEl) tcEl.textContent = `${fmtTime(sec)} / ${fmtTime(totalSec)}`;
    }, 16);
  }

  // NiceGUI 橋接：改成具名 handler，mount() 換掛載時先拆舊的，避免 listener 累積。
  liveHandler = (ev) => {
    const d = ev && ev.detail;
    if (!d) return;
    cutOffsetSec = null;
    window.__chugenNlePlayhead = { section: d.section || 'main', idx: Number(d.idx || 0), t: Number(d.t || 0) };
    applyLivePlayhead();
  };
  window.addEventListener('chugen-nle-playhead', liveHandler);

  zoomInput.oninput = () => renderTimeline();
  viewport.onscroll = () => { prefs.scrollLeft = viewport.scrollLeft; };

  function resolvePlayheadCut() {
    const layout = window.__chugenNleLayout;
    const items = (layout && Array.isArray(layout.items)) ? layout.items : [];
    const sel = items.find((i) => i.isSel);
    if (cutOffsetSec !== null && sel) {
      const dur = Math.round(Number(sel.dur || 0));
      const off = Math.round(Number(cutOffsetSec));
      if (dur < 2) {
        notify(tr('split_too_short', '片段时长不足 2 秒，无法剪开'));
        return null;
      }
      if (off >= 1 && off < dur) {
        return { section: sel.section, idx: sel.idx, offset_sec: off };
      }
    }
    const live = window.__chugenNlePlayhead;
    if (live) {
      const it = items.find((i) => i.section === live.section && i.idx === live.idx);
      if (it) {
        const dur = Math.round(Number(it.dur || 0));
        if (dur < 2) {
          notify(tr('split_too_short', '片段时长不足 2 秒，无法剪开'));
          return null;
        }
        let localSec;
        if (it.section === 'main' && Number.isFinite(Number(it.start)) && Number.isFinite(Number(it.end))) {
          localSec = Number(live.t) - Number(it.start);
        } else {
          localSec = Number(live.t);
        }
        const off = Math.round(localSec);
        if (off >= 1 && off < dur) {
          return { section: it.section, idx: it.idx, offset_sec: off };
        }
      }
    }
    if (sel && Math.round(Number(sel.dur || 0)) < 2) {
      notify(tr('split_too_short', '片段时长不足 2 秒，无法剪开'));
      return null;
    }
    notify(tr('split_need_playhead', '请先将播放头停在片段中间位置（或点击时间标尺指定切点），再点击剪开'));
    return null;
  }

  root.querySelectorAll('.nle-btn[data-act]').forEach((btn) => {
    btn.onclick = () => {
      if (btn.dataset.act === 'split_clip') {
        const cut = resolvePlayheadCut();
        if (!cut) return;
        cutOffsetSec = null;
        emitAction({
          type: 'split_clip',
          section: cut.section,
          idx: cut.idx,
          offset_sec: cut.offset_sec,
        });
      } else {
        emitAction({ type: btn.dataset.act });
      }
    };
  });

  renderTimeline();
  }

  function mount(el, payloadJson) {
    if (!el || el.nodeType !== 1) {
      notify(tr('container_missing', '时间轴容器不存在'));
      return false;
    }
    const data = toPayload(payloadJson);
    if (!data) {
      notify(tr('invalid_payload', '时间轴数据无效'));
      return false;
    }
    // 舊主體註冊在 window 上的播放頭監聽要先拆，否則每次重掛都會多一個。
    if (liveHandler) {
      window.removeEventListener('chugen-nle-playhead', liveHandler);
      liveHandler = null;
    }
    active = { el: el, data: data };
    el.innerHTML = TEMPLATE_HTML;
    mountNle({ data: data, emit: emit, parentElement: el });
    return true;
  }

  function update(payloadJson) {
    const data = toPayload(payloadJson);
    if (!data) return false;
    if (!active || !active.el) return false;
    return mount(active.el, data);
  }

  function emit(action) {
    if (!action || typeof action !== 'object') {
      notify(tr('invalid_event', '事件格式错误'));
      return Promise.resolve({ ok: false, message: tr('invalid_event', '事件格式错误') });
    }
    const seq = ++requestSeq;
    return fetch('/api/edit/event', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(action),
    }).then((res) => {
      return res.json().catch(() => null).then((body) => {
        // 連點時只認最後一次請求；舊回應整包丟掉，不重掛也不回滾。
        if (seq !== requestSeq) return { ok: false, message: 'stale', stale: true };
        if (!res.ok || !body || body.ok !== true) {
          const msg = (body && (body.message || body.detail)) || tr('error_http', `时间轴操作失败（HTTP ${res.status}）`, { status: res.status });
          notify(msg);
          // 失敗就把畫面掛回上一個可用的 payload，不要卡在錯的狀態。
          const previous = active && active.data;
          if (previous) update(previous);
          return { ok: false, message: String(msg) };
        }
        if (body.payload) update(body.payload);
        return { ok: true, payload: body.payload };
      });
    }).catch((err) => {
      if (seq === requestSeq) {
        notify(tr('request_failed', '时间轴请求失败：' + ((err && err.message) || err),
        { reason: (err && err.message) || err }));
        const previous = active && active.data;
        if (previous) update(previous);
      }
      return { ok: false, message: String((err && err.message) || err) };
    });
  }

  window.chugenTimeline = { mount: mount, emit: emit, update: update };
})();
