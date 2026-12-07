// ==UserScript==
// @name         CHUNITHM-NET 国际服 / 日服 → chu-gen (v5)
// @namespace    local.chugen
// @version      5.3
// @description  仅导出原始成绩 records 与游玩次数（修复 ULTIMA 解析，默认抓取全曲目游玩次数；B30/N20 分组由 chu-gen 按所选区服判定）
// @match        https://chunithm-net-eng.com/*
// @match        https://new.chunithm-net.com/*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  const ORIGIN = location.origin;
  const SUBS = [
    ['sendBasic', 'BASIC'], ['sendAdvanced', 'ADVANCED'], ['sendExpert', 'EXPERT'],
    ['sendMaster', 'MASTER'], ['sendUltima', 'ULTIMA'],
  ];
  // 站上的隐藏曲，导出时要排除（照抄参考实现的口径）
  const SKIP_TITLES = ['Floor Killer', 'Dig Delight!'];
  const DETAIL_DELAY_MS = 250;
  const RETRY_DELAY_MS = 1500;
  const FALLBACK_DETAIL_LIMIT = 60;

  const panel = document.createElement('div');
  panel.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;background:#1e1e24;color:#fff;padding:10px 12px;border-radius:10px;font:13px/1.5 system-ui,sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.35);max-width:340px';
  panel.innerHTML = `
    <div style="font-weight:600;margin-bottom:6px">chu-gen 导出 v5.3</div>
    <div id="cg-msg" style="opacity:.85;margin-bottom:8px">在 CHUNITHM-NET 已登录页面点开始</div>
    <select id="cg-pc-mode" style="width:100%;margin-bottom:8px;padding:5px 6px;border-radius:6px;border:1px solid #3a3a44;background:#2a2a32;color:#fff;font-size:12px">
      <option value="all" selected>游玩次数：全部曲目（完整）</option>
      <option value="rating">游玩次数：仅 B30+CURRENT（快）</option>
      <option value="none">游玩次数：不抓</option>
    </select>
    <div style="display:flex;gap:6px">
      <button id="cg-go" style="flex:1;padding:7px;border:0;border-radius:6px;background:#d94f74;color:#fff;font-weight:700;cursor:pointer">抓全部成绩</button>
      <button id="cg-stop" style="display:none;padding:7px 10px;border:0;border-radius:6px;background:#4a4a55;color:#fff;font-weight:600;cursor:pointer">停止并下载</button>
    </div>
  `;
  document.body.appendChild(panel);
  const msg = (t) => { panel.querySelector('#cg-msg').textContent = t; };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // 参考实现就是从 cookie 拿 token，不是从表单 input
  function cookie(name) {
    const hit = document.cookie.split(';')
      .map((c) => c.trim())
      .find((c) => c.startsWith(name + '='));
    return hit ? decodeURIComponent(hit.slice(name.length + 1)) : '';
  }

  function download(name, obj) {
    const blob = new Blob([JSON.stringify(obj, null, 1)], { type: 'application/json;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
  }

  async function getDoc(path) {
    const res = await fetch(ORIGIN + path, {
      method: 'GET',
      headers: { 'Cache-Control': 'no-cache' },
    });
    if (!res.ok || res.url.includes('/error')) {
      throw new Error('HTTP ' + res.status);
    }
    const html = await res.text();
    return new DOMParser().parseFromString(html, 'text/html');
  }

  async function post(path, body) {
    const res = await fetch(ORIGIN + path, {
      method: 'POST',
      body,
      headers: { 'Cache-Control': 'no-cache' },
    });
    if (res.status === 503 || res.status === 405) throw new Error('Service temporarily unavailable (' + res.status + ')');
    if (res.url.includes('/error')) throw new Error('被站方拒绝，可能需要重新登录');
    const html = await res.text();
    return { doc: new DOMParser().parseFromString(html, 'text/html'), html };
  }

  function parseRecords(doc, difficulty) {
    const boxes = doc.querySelectorAll('.box01.w420');
    const box = boxes.length > 1 ? boxes[1] : boxes[0];
    if (!box) return { rows: [], why: 'found .box01.w420 x' + boxes.length };
    const rows = [];
    for (const form of box.querySelectorAll('form')) {
      const title = (form.querySelector('.music_title')?.textContent || '').trim();
      const scoreText = form.querySelector('.text_b')?.textContent || '';
      const score = Number([...scoreText].filter((c) => c !== ',').join('').replace(/[^\d]/g, ''));
      if (!title || !(score >= 1000000 && score <= 1010000)) continue;
      if (SKIP_TITLES.some((t) => title.includes(t))) continue;
      const iconHtml = form.querySelector('.play_musicdata_icon')?.innerHTML || '';
      const idxEl = form.querySelector('input[name="idx"]');
      rows.push({
        idx: idxEl ? parseInt(idxEl.value, 10) : null,
        title,
        difficulty,
        score,
        isAllJustice: /alljustice/i.test(iconHtml),
        isFullCombo: /fullcombo|alljustice/i.test(iconHtml),
      });
    }
    return { rows, why: 'forms=' + box.querySelectorAll('form').length };
  }

  // 解析单曲详情页各难度 Play Count：
  // 普通难度标题是 .musicdata_detail_difficulty，ULTIMA 则是 .musicdata_detail_difficulty_ultima（外框 .bg_ultima）
  function parsePlayCounts(doc) {
    const counts = {};
    const classDiffMap = [
      ['bg_basic', 'BASIC'],
      ['bg_advanced', 'ADVANCED'],
      ['bg_expert', 'EXPERT'],
      ['bg_master', 'MASTER'],
      ['bg_ultima', 'ULTIMA'],
    ];
    for (const box of doc.querySelectorAll('.music_box')) {
      const diffEl = box.querySelector('.musicdata_detail_difficulty, .musicdata_detail_difficulty_ultima');
      let diffText = (diffEl?.textContent || '').trim().toUpperCase();
      if (!diffText) {
        const cls = box.className || '';
        const hit = classDiffMap.find(([c]) => cls.includes(c));
        diffText = hit ? hit[1] : '';
      }
      if (!diffText) continue;
      for (const row of box.querySelectorAll('.block_underline')) {
        const label = (row.querySelector('.musicdata_score_title')?.textContent || '').trim();
        if (!/play\s*count|プレイ回数/i.test(label)) continue;
        const raw = (row.querySelector('.musicdata_score_num .text_b')?.textContent || '').trim();
        const digits = raw.replace(/[^\d]/g, '');
        if (digits) {
          counts[diffText] = parseInt(digits, 10);
        }
        break;
      }
    }
    return counts;
  }

  // 仅用于定位 B30 / CURRENT 曲目进单曲详情抓游玩次数，不往导出的 JSON 里写入 best/new 分组
  async function fetchRatingIdxSet() {
    const idxSet = new Set();
    for (const path of ['/mobile/home/playerData/ratingDetailBest/', '/mobile/home/playerData/ratingDetailRecent/']) {
      try {
        const doc = await getDoc(path);
        for (const el of doc.querySelectorAll('input[name="idx"]')) {
          const val = parseInt(el.value, 10);
          if (!Number.isNaN(val)) idxSet.add(val);
        }
      } catch (_) {}
    }
    return idxSet;
  }

  function pickAllUniqueIdxs(records) {
    const seen = new Set();
    const list = [];
    for (const r of records) {
      if (r.idx != null && !seen.has(r.idx)) {
        seen.add(r.idx);
        list.push(r.idx);
      }
    }
    return list;
  }

  function pickRatingIdxList(records, ratingIdxSet) {
    const validIdxSet = new Set(records.map((r) => r.idx).filter((v) => v != null));
    const fromRating = [...ratingIdxSet].filter((id) => validIdxSet.has(id));
    if (fromRating.length > 0) return fromRating;

    const diffWeight = { ULTIMA: 5, MASTER: 4, EXPERT: 3, ADVANCED: 2, BASIC: 1 };
    const sorted = [...records]
      .filter((r) => r.idx != null)
      .sort((a, b) => (b.score - a.score) || ((diffWeight[b.difficulty] || 0) - (diffWeight[a.difficulty] || 0)));
    const picked = [];
    const seen = new Set();
    for (const r of sorted) {
      if (!seen.has(r.idx)) {
        seen.add(r.idx);
        picked.push(r.idx);
        if (picked.length >= FALLBACK_DETAIL_LIMIT) break;
      }
    }
    return picked;
  }

  async function fetchSongPlayCounts(idx, token) {
    const body = new URLSearchParams();
    body.append('diff', '3');
    body.append('genre', '99');
    body.append('idx', String(idx));
    body.append('token', token);
    try {
      const { doc } = await post('/mobile/record/musicGenre/sendMusicDetail/', body);
      return parsePlayCounts(doc);
    } catch (firstErr) {
      await sleep(RETRY_DELAY_MS);
      const { doc } = await post('/mobile/record/musicGenre/sendMusicDetail/', body);
      return parsePlayCounts(doc);
    }
  }

  const goBtn = panel.querySelector('#cg-go');
  const stopBtn = panel.querySelector('#cg-stop');
  const modeSel = panel.querySelector('#cg-pc-mode');
  let aborted = false;

  stopBtn.addEventListener('click', () => {
    aborted = true;
    stopBtn.disabled = true;
    msg('正在停止并导出已抓到的成绩…');
  });

  goBtn.addEventListener('click', async () => {
    const token = cookie('_t');
    if (!token) { msg('cookie 里没有 _t：先登录 CHUNITHM-NET 并刷新一次。'); return; }
    aborted = false;
    goBtn.disabled = true;
    modeSel.disabled = true;
    stopBtn.style.display = 'block';
    stopBtn.disabled = false;

    try {
      const records = [];
      const diag = [];
      for (const [sub, diff] of SUBS) {
        if (aborted) break;
        const body = new URLSearchParams();
        body.append('genre', '99');
        body.append('token', token);
        msg('抓取 ' + diff + ' …');
        try {
          const { doc } = await post('/mobile/record/musicGenre/' + sub, body);
          const { rows, why } = parseRecords(doc, diff);
          diag.push({ diff, status: 'ok', rows: rows.length, why });
          records.push(...rows);
          msg(diff + ': ' + rows.length + ' 条（累计 ' + records.length + '）');
        } catch (e) {
          diag.push({ diff, error: String(e) });
          msg(diff + ' 失败：' + e.message);
        }
      }

      const mode = modeSel.value;
      let playCountFilled = 0;
      if (!aborted && mode !== 'none' && records.length > 0) {
        let targetIdxs;
        if (mode === 'all') {
          targetIdxs = pickAllUniqueIdxs(records);
        } else {
          msg('定位 B30 / CURRENT 曲目…');
          const ratingIdxSet = await fetchRatingIdxSet();
          targetIdxs = pickRatingIdxList(records, ratingIdxSet);
        }

        const byIdx = new Map();
        for (const r of records) {
          if (r.idx == null) continue;
          if (!byIdx.has(r.idx)) byIdx.set(r.idx, []);
          byIdx.get(r.idx).push(r);
        }

        const startAt = Date.now();
        for (let i = 0; i < targetIdxs.length; i++) {
          if (aborted) break;
          const idx = targetIdxs[i];
          let etaText = '';
          if (i >= 5) {
            const avgMs = (Date.now() - startAt) / i;
            const remSec = Math.max(1, Math.round(((targetIdxs.length - i) * avgMs) / 1000));
            etaText = '（约剩 ' + remSec + '秒）';
          }
          msg('游玩次数 ' + (i + 1) + ' / ' + targetIdxs.length + etaText);
          try {
            const counts = await fetchSongPlayCounts(idx, token);
            for (const rec of (byIdx.get(idx) || [])) {
              if (counts[rec.difficulty] != null) {
                rec.play_count = counts[rec.difficulty];
                playCountFilled++;
              }
            }
          } catch (e) {
            diag.push({ detailIdx: idx, error: String(e) });
          }
          if (!aborted && i + 1 < targetIdxs.length) await sleep(DETAIL_DELAY_MS);
        }
        diag.push({ mode, aborted, playCountTargets: targetIdxs.length, playCountFilled });
      }

      download('chu-raw-' + Date.now() + '.json', { count: records.length, diag, records });
      msg((aborted ? '已中断导出：' : '完成：') + records.length + ' 条（游玩次数 ' + playCountFilled + ' 条），已下载');
    } finally {
      goBtn.disabled = false;
      modeSel.disabled = false;
      stopBtn.style.display = 'none';
      stopBtn.disabled = false;
    }
  });
})();
