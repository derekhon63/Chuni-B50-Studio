"""
NleTimelineComponent.py - Step 4-1 仿剪輯軟體水平多軌時間軸（基於 Streamlit v2 雙向元件）
支援：V2 評論軌 / V1 畫面軌 / A1 音訊軌、縮放、時間標尺點選跳轉、片段拖放重排、右側邊緣拖曳伸縮時長。
"""

import time
from typing import Optional
import streamlit as st
import streamlit.components.v2 as st_v2

from utils.PathUtils import is_artifact_valid
from utils.Variables import REVERSE_LEVEL_LABELS

_NLE_HTML = """
<div class="nle-shell" id="nle-shell">
  <div class="nle-toolbar">
    <div class="nle-tb-group">
      <button type="button" class="nle-btn" data-act="add_intro" title="在尾端新增片頭頁">⏮️ +片頭</button>
      <button type="button" class="nle-btn" data-act="add_ending" title="在尾端新增片尾頁">⏭️ +片尾</button>
      <span class="nle-sep"></span>
      <button type="button" class="nle-btn" data-act="move_left" title="將選中片段左移一位">⬅️ 前移</button>
      <button type="button" class="nle-btn" data-act="move_right" title="將選中片段右移一位">➡️ 後移</button>
      <button type="button" class="nle-btn" data-act="split_text" title="剃刀工具：將目前片段的評論文字剪開成兩段">✂️ 剪開文字</button>
      <button type="button" class="nle-btn nle-btn-danger" data-act="delete" title="從時間軸移除選中片段">🗑️ 移除</button>
    </div>
    <div class="nle-tb-group">
      <label class="nle-zoom-label">🔍 縮放 <input type="range" id="nle-zoom" min="10" max="32" value="16" /></label>
      <span class="nle-tc" id="nle-tc">00:00 / 00:00</span>
      <span class="nle-sel-pill" id="nle-sel-pill">未選擇</span>
    </div>
  </div>
  <div class="nle-viewport" id="nle-viewport">
    <div class="nle-stage" id="nle-stage"></div>
  </div>
</div>
"""

_NLE_CSS = """
* { box-sizing: border-box; user-select: none; }
.nle-shell {
  background: #12151f;
  color: #e6e9f2;
  border: 1px solid #2b3145;
  border-radius: 10px;
  font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
  font-size: 12px;
  overflow: hidden;
  box-shadow: 0 6px 22px rgba(0, 0, 0, 0.35);
}
.nle-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 7px 10px;
  background: #181c29;
  border-bottom: 1px solid #2b3145;
}
.nle-tb-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.nle-sep {
  width: 1px;
  height: 18px;
  background: #2b3145;
  margin: 0 2px;
}
.nle-btn {
  background: #23283a;
  color: #e6e9f2;
  border: 1px solid #343b54;
  border-radius: 5px;
  padding: 4px 9px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.12s, border-color 0.12s;
}
.nle-btn:hover { background: #2d344b; border-color: #4f7cff; }
.nle-btn-danger:hover { background: rgba(239, 68, 68, 0.22); border-color: #ef4444; color: #fca5a5; }
.nle-zoom-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #9aa4bf;
  font-size: 11px;
}
.nle-zoom-label input { width: 84px; accent-color: #38bdf8; cursor: pointer; }
.nle-tc {
  font-family: Consolas, "Courier New", monospace;
  font-size: 12px;
  font-weight: 700;
  color: #38bdf8;
  background: #0e111a;
  border: 1px solid #2b3145;
  border-radius: 5px;
  padding: 3px 8px;
}
.nle-sel-pill {
  font-size: 11px;
  color: #cbd5e1;
  background: #23283a;
  border-radius: 5px;
  padding: 3px 8px;
  max-width: 240px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.nle-viewport {
  position: relative;
  overflow-x: auto;
  overflow-y: hidden;
  background: #10131d;
  scrollbar-color: #3a425c #10131d;
  scrollbar-width: thin;
}
.nle-stage {
  position: relative;
  min-width: 100%;
}
.nle-row {
  display: flex;
  align-items: stretch;
  border-bottom: 1px solid #23283a;
}
.nle-row:last-child { border-bottom: 0; }
.nle-hdr {
  position: sticky;
  left: 0;
  z-index: 6;
  width: 82px;
  min-width: 82px;
  background: #171b27;
  border-right: 1px solid #2b3145;
  padding: 4px 8px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
  color: #9aa4bf;
}
.nle-hdr small { font-size: 9px; font-weight: 400; color: #64748b; }
.nle-lane {
  position: relative;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 4px 6px;
}
.nle-ruler-lane {
  position: relative;
  height: 26px;
  background: #151926;
  cursor: pointer;
}
.nle-tick {
  position: absolute;
  bottom: 0;
  width: 1px;
  background: #333b54;
}
.nle-tick.major { height: 12px; background: #5a6585; }
.nle-tick.minor { height: 6px; }
.nle-tick-lbl {
  position: absolute;
  top: 2px;
  left: 3px;
  font-family: Consolas, monospace;
  font-size: 10px;
  color: #8a94b0;
  white-space: nowrap;
}
.nle-playhead {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: #ff4d6d;
  z-index: 8;
  pointer-events: none;
  box-shadow: 0 0 8px rgba(255, 77, 109, 0.7);
}
.nle-playhead::before {
  content: "";
  position: absolute;
  top: 0;
  left: -5px;
  width: 12px;
  height: 10px;
  background: #ff4d6d;
  clip-path: polygon(0 0, 100% 0, 50% 100%);
}
/* V2 評論軌 */
.nle-v2-block {
  height: 28px;
  border-radius: 5px;
  padding: 3px 6px;
  font-size: 10px;
  display: flex;
  align-items: center;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  cursor: pointer;
  flex-shrink: 0;
}
.nle-v2-block.has-txt {
  background: rgba(16, 185, 129, 0.16);
  border: 1px solid rgba(16, 185, 129, 0.45);
  color: #a7f3d0;
}
.nle-v2-block.empty-txt {
  background: rgba(30, 35, 51, 0.45);
  border: 1px dashed #2b3145;
  color: #64748b;
}
.nle-v2-block.selected { border-color: #38bdf8; box-shadow: 0 0 0 1px #38bdf8; }
.nle-v2-group {
  height: 28px;
  display: flex;
  gap: 2px;
  flex-shrink: 0;
}
.nle-v2-sub {
  height: 28px;
  border-radius: 4px;
  padding: 3px 5px;
  font-size: 10px;
  display: flex;
  align-items: center;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  cursor: pointer;
  min-width: 18px;
}
.nle-v2-sub.has-txt {
  background: rgba(16, 185, 129, 0.2);
  border: 1px solid rgba(16, 185, 129, 0.5);
  color: #a7f3d0;
}
.nle-v2-sub.empty-txt {
  background: rgba(30, 35, 51, 0.55);
  border: 1px dashed #3a425a;
  color: #94a3b8;
}
.nle-v2-sub.selected {
  border-color: #38bdf8;
  box-shadow: 0 0 0 1px #38bdf8;
}
/* V1 畫面軌 */
.nle-v1-block {
  position: relative;
  height: 62px;
  border-radius: 6px;
  padding: 6px 10px 5px 8px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  cursor: pointer;
  flex-shrink: 0;
  overflow: hidden;
  border: 1px solid #30374f;
  transition: border-color 0.12s, box-shadow 0.12s;
}
.nle-v1-block.sec-intro {
  background: linear-gradient(135deg, #3730a3, #1e1b4b);
  border-color: #4f46e5;
}
.nle-v1-block.sec-ending {
  background: linear-gradient(135deg, #92400e, #451a03);
  border-color: #d97706;
}
.nle-v1-block.sec-main {
  background: #1c2233;
}
.nle-v1-block .diff-stripe {
  position: absolute;
  top: 0; left: 0; right: 0;
  height: 3px;
}
.nle-v1-block.selected {
  border-color: #38bdf8;
  box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.45), 0 4px 12px rgba(0, 0, 0, 0.45);
}
.nle-v1-block.drag-over {
  outline: 2px dashed #facc15;
  outline-offset: -2px;
}
.nle-v1-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 4px;
  font-size: 10px;
  color: #94a3b8;
}
.nle-v1-title {
  font-size: 11px;
  font-weight: 700;
  color: #f1f5f9;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.nle-v1-bot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 10px;
  color: #94a3b8;
}
.nle-dur-tag {
  background: rgba(15, 23, 42, 0.72);
  color: #38bdf8;
  padding: 1px 5px;
  border-radius: 4px;
  font-family: Consolas, monospace;
  font-weight: 700;
}
.trim-handle {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 8px;
  cursor: ew-resize;
  background: linear-gradient(90deg, transparent, rgba(148, 163, 184, 0.25));
  z-index: 3;
}
.trim-handle:hover, .trim-handle.active {
  background: rgba(56, 189, 248, 0.7);
}
/* A1 音訊軌 */
.nle-a1-block {
  height: 26px;
  border-radius: 5px;
  padding: 2px 6px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 10px;
  flex-shrink: 0;
  cursor: pointer;
  overflow: hidden;
  background: linear-gradient(180deg, rgba(14, 116, 144, 0.38), rgba(15, 23, 42, 0.65));
  border: 1px solid rgba(34, 211, 238, 0.35);
  color: #67e8f9;
}
.nle-a1-block.muted-audio {
  background: repeating-linear-gradient(-45deg, #1e2230, #1e2230 5px, #2a2f42 5px, #2a2f42 10px);
  border-color: #475569;
  color: #94a3b8;
}
.nle-a1-block.selected { border-color: #38bdf8; }
.nle-wave {
  flex: 1;
  height: 12px;
  margin-right: 4px;
  background-image: repeating-linear-gradient(
    90deg,
    rgba(103, 232, 249, 0.65) 0px,
    rgba(103, 232, 249, 0.65) 2px,
    transparent 2px,
    transparent 5px
  );
  opacity: 0.75;
}
"""

_NLE_JS = """
export default function(component) {
  const { data, setTriggerValue, parentElement } = component;
  if (!data) return;

  const root = parentElement.querySelector('#nle-shell');
  const viewport = parentElement.querySelector('#nle-viewport');
  const stage = parentElement.querySelector('#nle-stage');
  const zoomInput = parentElement.querySelector('#nle-zoom');
  const tcEl = parentElement.querySelector('#nle-tc');
  const selPillEl = parentElement.querySelector('#nle-sel-pill');
  if (!root || !viewport || !stage) return;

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

  function emitAction(payload) {
    prefs.scrollLeft = viewport.scrollLeft;
    setTriggerValue('action', { ...payload, nonce: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}` });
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

  function renderTimeline() {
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
      : '未選擇片段';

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
          const txt = hasTxt ? esc(sg.text_preview) : `段${sIdx + 1}`;
          return `<div class="nle-v2-sub ${cls}" data-sec="${it.section}" data-idx="${it.idx}" data-seg="${sIdx}" style="flex:${Math.max(1, sg.dur)}" title="文字段 ${sIdx + 1} (${sg.start}s~${sg.end}s): ${esc(sg.text_preview || '空白')}">${txt}</div>`;
        }).join('');
        return `<div class="nle-v2-group" data-sec="${it.section}" data-idx="${it.idx}" style="width:${it.w}px">${subHtml}</div>`;
      }
      const hasTxt = Boolean((it.text_preview || '').trim());
      const cls = `${hasTxt ? 'has-txt' : 'empty-txt'} ${it.isSel ? 'selected' : ''}`;
      const txt = hasTxt ? esc(it.text_preview) : '（無評論）';
      return `<div class="nle-v2-block ${cls}" data-sec="${it.section}" data-idx="${it.idx}" style="width:${it.w}px" title="${esc(it.text_preview || '點擊編輯評論')}">${txt}</div>`;
    }).join('');

    const v1Html = positioned.map((it) => {
      const secCls = `sec-${it.section}`;
      const selCls = it.isSel ? 'selected' : '';
      const stripe = it.section === 'main'
        ? `<div class="diff-stripe" style="background:${DIFF_COLORS[it.diff] || '#a855f7'}"></div>`
        : '';
      const statusDots = it.section === 'main'
        ? `${it.has_image ? '🖼️' : '⚠️'}${it.has_video ? '🎬' : '⏳'}`
        : (it.no_overlay ? '無底圖' : '介紹頁');
      return `
        <div class="nle-v1-block ${secCls} ${selCls}" draggable="true" data-sec="${it.section}" data-idx="${it.idx}" data-dur="${it.dur}" style="width:${it.w}px" title="${esc(it.label)} (${it.dur}s) — 點擊選取 / 拖曳換位 / 拖拉右緣調時長">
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
          <div class="trim-handle" data-sec="${it.section}" data-idx="${it.idx}" title="拖拉調整時長"></div>
        </div>
      `;
    }).join('');

    const a1Html = positioned.map((it) => {
      const muted = Boolean(it.no_sound);
      const selCls = it.isSel ? 'selected' : '';
      return `
        <div class="nle-a1-block ${muted ? 'muted-audio' : ''} ${selCls}" data-sec="${it.section}" data-idx="${it.idx}" style="width:${it.w}px">
          ${muted ? '<span>🔇 靜音</span>' : '<span class="nle-wave"></span><span>BGM</span>'}
        </div>
      `;
    }).join('');

    stage.style.width = `${totalStageWidth}px`;
    stage.innerHTML = `
      <div class="nle-playhead" id="nle-playhead" style="left:${playheadX}px"></div>
      <div class="nle-row">
        <div class="nle-hdr">⏱️ 時間軸<small>${fmtTime(totalSec)}</small></div>
        <div class="nle-lane nle-ruler-lane" id="nle-ruler" style="width:${contentWidth}px">${ticksHtml}</div>
      </div>
      <div class="nle-row">
        <div class="nle-hdr">💬 評論<small>V2 文字</small></div>
        <div class="nle-lane" style="width:${contentWidth}px">${v2Html}</div>
      </div>
      <div class="nle-row">
        <div class="nle-hdr">🎬 畫面<small>V1 軌道</small></div>
        <div class="nle-lane" style="width:${contentWidth}px">${v1Html}</div>
      </div>
      <div class="nle-row">
        <div class="nle-hdr">🔊 音訊<small>A1 軌</small></div>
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

    // 1. 點擊時間標尺跳轉
    const ruler = stage.querySelector('#nle-ruler');
    if (ruler) {
      ruler.onclick = (e) => {
        const rect = ruler.getBoundingClientRect();
        const clickX = Math.max(0, e.clientX - rect.left);
        const targetSec = clickX / pxPerSec;
        let hit = positioned[positioned.length - 1];
        for (const it of positioned) {
          if (targetSec >= it.startSec && targetSec <= it.startSec + it.dur) {
            hit = it;
            break;
          }
        }
        if (hit) emitAction({ type: 'select', section: hit.section, idx: hit.idx });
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

      block.ondragover = (e) => {
        if (dragState && dragState.section === block.dataset.sec) {
          e.preventDefault();
          block.classList.add('drag-over');
        }
      };

      block.ondragleave = () => block.classList.remove('drag-over');

      block.ondrop = (e) => {
        e.preventDefault();
        block.classList.remove('drag-over');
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
        const v2Block = stage.querySelector(`.nle-v2-block[data-sec="${sec}"][data-idx="${idx}"]`);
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

  zoomInput.oninput = () => renderTimeline();
  viewport.onscroll = () => { prefs.scrollLeft = viewport.scrollLeft; };

  root.querySelectorAll('.nle-btn[data-act]').forEach((btn) => {
    btn.onclick = () => emitAction({ type: btn.dataset.act });
  });

  renderTimeline();
}
"""

_nle_timeline_component = st_v2.component(
    "chugen_nle_timeline",
    html=_NLE_HTML,
    css=_NLE_CSS,
    js=_NLE_JS,
    isolate_styles=True,
)


def _serialize_text_segments(item: dict) -> list:
    raw_segs = item.get("text_segments")
    if not isinstance(raw_segs, list) or not raw_segs:
        return []
    out = []
    for sg in raw_segs:
        s = max(0, int(sg.get("start") or 0))
        e = max(s + 1, int(sg.get("end") or (s + 1)))
        txt = str(sg.get("text") or "").replace("\n", " ").strip()
        out.append({
            "start": s,
            "end": e,
            "dur": max(1, e - s),
            "text_preview": txt[:16],
        })
    return out


def build_nle_timeline_payload(
    video_config: dict,
    sel_section: str,
    sel_idx: int,
    sel_text_seg_idx: int = 0,
) -> dict:
    """將 video_config 精簡序列化為水平多軌時間軸元件所需資料。"""
    def _oped_list(sec: str) -> list:
        out = []
        for i, pg in enumerate(video_config.get(sec) or []):
            raw_txt = str(pg.get("text") or "").replace("\n", " ").strip()
            out.append({
                "label": f"{'片頭' if sec == 'intro' else '片尾'} #{i + 1}",
                "sub": "Intro" if sec == "intro" else "Ending",
                "duration": max(1, int(pg.get("duration") or 10)),
                "text_preview": raw_txt[:22],
                "text_segments": _serialize_text_segments(pg),
                "no_sound": bool(pg.get("no_sound")),
                "no_overlay": bool(pg.get("no_overlay")),
            })
        return out

    main_list = []
    for i, mc in enumerate(video_config.get("main") or []):
        diff = REVERSE_LEVEL_LABELS.get(mc.get("level_index"), "MASTER")
        raw_txt = str(mc.get("text") or "").replace("\n", " ").strip()
        img_path = str(mc.get("main_image") or "")
        vid_path = str(mc.get("video") or "")
        main_list.append({
            "label": str(mc.get("song_name") or mc.get("clip_id") or f"Clip {i + 1}"),
            "sub": f"{i + 1:02d}·{mc.get('clip_id') or ''}",
            "diff": diff,
            "duration": max(1, int(mc.get("duration") or 10)),
            "start": int(mc.get("start") or 0),
            "end": int(mc.get("end") or 10),
            "text_preview": raw_txt[:22],
            "text_segments": _serialize_text_segments(mc),
            "has_image": bool(img_path and is_artifact_valid(img_path)),
            "has_video": bool(vid_path and is_artifact_valid(vid_path)),
            "no_sound": False,
        })

    return {
        "intro": _oped_list("intro"),
        "main": main_list,
        "ending": _oped_list("ending"),
        "sel_section": sel_section,
        "sel_idx": int(sel_idx),
        "sel_text_seg_idx": int(sel_text_seg_idx),
        "ts": time.time(),
    }


def render_nle_timeline(
    video_config: dict,
    sel_section: str,
    sel_idx: int,
    sel_text_seg_idx: int = 0,
    key: str = "nle_timeline",
) -> Optional[dict]:
    """掛載水平多軌時間軸元件並對單次觸發事件去重，回傳 action 字典或 None。"""
    payload = build_nle_timeline_payload(video_config, sel_section, sel_idx, sel_text_seg_idx=sel_text_seg_idx)
    result = _nle_timeline_component(
        data=payload,
        key=key,
        width="stretch",
        height="content",
        on_action_change=lambda: None,
    )
    action = getattr(result, "action", None)
    if not isinstance(action, dict):
        return None
    nonce = action.get("nonce")
    last_key = f"_nle_last_nonce_{key}"
    if nonce and st.session_state.get(last_key) == nonce:
        return None
    if nonce:
        st.session_state[last_key] = nonce
    return action
