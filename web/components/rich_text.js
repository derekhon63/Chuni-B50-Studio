(function () {
  'use strict';

  /* 富文本編輯器本體：以下自 utils/RichTextEditorComponent.py 的 _RTE_JS 抽出
     第 292–1990 行，逐字保留（僅 928/1655 的 Streamlit 觸發改為 emitAction）。 */

const STYLE_KEYS = ['b', 'i', 'u', 's', 'code', 'color', 'bg', 'size', 'font', 'stroke'];
const TOGGLE_KEYS = ['b', 'i', 'u', 's', 'code'];
// 段落前綴拆成兩組，才能讓「引用／列表」與「標題」同時存在：
// 序列化順序固定為 [對齊] → 類型（> 或 -）→ 標題（#）→ 內文，例：`[center] > ## 文字`
const TYPE_PREFIX = { quote: '> ', bullet: '- ', p: '' };
const HEADING_PREFIX = { h1: '# ', h2: '## ', h3: '### ' };
const LINE_MARKDOWN = Object.assign({}, TYPE_PREFIX, HEADING_PREFIX);
const FG_COLORS = ['#FFFFFF', '#111827', '#FF6699', '#FF80BF', '#FDE047', '#7DD3FC',
                   '#86EFAC', '#F87171', '#C4B5FD', '#FB923C'];
const BG_COLORS = ['#1E293B', '#2E1065', '#451A03', '#0F172A', '#14532D', '#7F1D1D',
                   '#FDE047', '#FFE4E6', '#FFFFFF', '#334155'];
const DEMO_TEXT = {
  b: '粗体文字', i: '斜体文字', u: '下划线', s: '删除线', code: '高亮',
  color: '彩色文字', bg: '底色文字', size: '字号', stroke: '描边',
};

/* ---------- 樣式 run 基礎工具 ---------- */

function mkRun(text, style) {
  const run = { t: String(text == null ? '' : text) };
  if (!run.t) return null;
  STYLE_KEYS.forEach(function (k) {
    if (style && style[k]) run[k] = style[k];
  });
  return run;
}

function copyStyle(style) {
  const out = {};
  STYLE_KEYS.forEach(function (k) {
    if (style && style[k]) out[k] = style[k];
  });
  return out;
}

function sameStyle(a, b) {
  for (let n = 0; n < STYLE_KEYS.length; n += 1) {
    const k = STYLE_KEYS[n];
    const av = a[k] || null;
    const bv = b[k] || null;
    if (av !== bv) return false;
  }
  return true;
}

function mergeRuns(runs) {
  const out = [];
  (runs || []).forEach(function (r) {
    if (!r || !r.t) return;
    const last = out[out.length - 1];
    if (last && sameStyle(last, r)) last.t += r.t;
    else out.push(r);
  });
  return out;
}

function concatRuns(a, b) {
  return mergeRuns((a || []).concat(b || []));
}

function runLength(runs) {
  let n = 0;
  (runs || []).forEach(function (r) { n += r.t.length; });
  return n;
}

function sliceRuns(runs, from, to) {
  const out = [];
  let pos = 0;
  (runs || []).forEach(function (r) {
    const start = pos;
    const end = pos + r.t.length;
    pos = end;
    const s = Math.max(start, from);
    const e = Math.min(end, to);
    if (e > s) {
      const piece = Object.assign({}, r);
      piece.t = r.t.slice(s - start, e - start);
      out.push(piece);
    }
  });
  return mergeRuns(out);
}

/* ---------- 行內語法：TextRenderer 語法 -> run ---------- */

function parseSizeSpecJS(raw) {
  const val = String(raw || '').trim().toLowerCase();
  if (!val) return null;
  if (val.endsWith('x')) {
    const scale = parseFloat(val.slice(0, -1));
    return isFinite(scale) ? { scale: scale } : null;
  }
  let body = val;
  if (body.endsWith('px')) body = body.slice(0, -2).trim();
  const px = parseFloat(body);
  return isFinite(px) ? { px: px } : null;
}

function parseInline(text, base) {
  const runs = [];
  const baseStyle = base || {};
  let buf = '';
  const flush = function () {
    if (!buf) return;
    const r = mkRun(buf, baseStyle);
    if (r) runs.push(r);
    buf = '';
  };
  const recurse = function (sub, overrides) {
    return parseInline(sub, Object.assign({}, baseStyle, overrides || {}));
  };

  const src = String(text == null ? '' : text);
  const n = src.length;
  let i = 0;
  while (i < n) {
    const ch = src.charAt(i);

    if (ch === '\\' && i + 1 < n && '*~`<\\'.indexOf(src.charAt(i + 1)) >= 0) {
      buf += src.charAt(i + 1);
      i += 2;
      continue;
    }

    if (src.startsWith('**', i)) {
      const end = src.indexOf('**', i + 2);
      if (end !== -1 && end > i + 2) {
        flush();
        runs.push.apply(runs, recurse(src.slice(i + 2, end), { b: true }));
        i = end + 2;
        continue;
      }
    }

    if (src.startsWith('~~', i)) {
      const end = src.indexOf('~~', i + 2);
      if (end !== -1 && end > i + 2) {
        flush();
        runs.push.apply(runs, recurse(src.slice(i + 2, end), { s: true }));
        i = end + 2;
        continue;
      }
    }

    if (ch === '`') {
      const end = src.indexOf('`', i + 1);
      if (end !== -1 && end > i + 1) {
        flush();
        const r = mkRun(src.slice(i + 1, end), Object.assign({}, baseStyle, { code: true }));
        if (r) runs.push(r);
        i = end + 1;
        continue;
      }
    }

    if (ch === '*') {
      const end = src.indexOf('*', i + 1);
      if (end !== -1 && end > i + 1) {
        flush();
        runs.push.apply(runs, recurse(src.slice(i + 1, end), { i: true }));
        i = end + 1;
        continue;
      }
    }

    const lowerRest = src.slice(i).toLowerCase();
    if (lowerRest.startsWith('<u>')) {
      const close = src.toLowerCase().indexOf('</u>', i + 3);
      if (close !== -1) {
        flush();
        runs.push.apply(runs, recurse(src.slice(i + 3, close), { u: true }));
        i = close + 4;
        continue;
      }
    }

    let matched = null;
    const tagNames = ['color', 'bg', 'size', 'stroke', 'font'];
    for (let t = 0; t < tagNames.length; t += 1) {
      const tagName = tagNames[t];
      const prefix = '<' + tagName + ':';
      if (lowerRest.startsWith(prefix)) {
        const gt = src.indexOf('>', i + prefix.length);
        if (gt !== -1) {
          const closeTag = '</' + tagName + '>';
          const close = src.toLowerCase().indexOf(closeTag, gt + 1);
          if (close !== -1) {
            matched = {
              tag: tagName,
              val: src.slice(i + prefix.length, gt).trim(),
              bodyStart: gt + 1,
              bodyEnd: close,
              closeLen: closeTag.length,
            };
          }
        }
        break;
      }
    }

    if (matched) {
      flush();
      const overrides = {};
      const val = matched.val || '';
      if (matched.tag === 'color') overrides.color = val || baseStyle.color;
      else if (matched.tag === 'bg') overrides.bg = val || baseStyle.bg;
      else if (matched.tag === 'stroke') overrides.stroke = val || baseStyle.stroke;
      else if (matched.tag === 'font') overrides.font = val || baseStyle.font;
      else if (matched.tag === 'size') overrides.size = matched.val || baseStyle.size;
      runs.push.apply(runs, recurse(src.slice(matched.bodyStart, matched.bodyEnd), overrides));
      i = matched.bodyEnd + matched.closeLen;
      continue;
    }

    buf += ch;
    i += 1;
  }
  flush();
  return runs;
}

/* ---------- 區塊語法：TextRenderer 語法 -> blocks ---------- */

function parseMarkdown(text) {
  const blocks = [];
  const lines = String(text == null ? '' : text).split('\n');
  if (!lines.length) lines.push('');
  lines.forEach(function (raw) {
    let line = raw;
    let align = 'left';
    let alignExplicit = false;
    let type = 'p';
    let heading = '';
    // 前綴可任意順序疊加（對齊 / 引用 / 列表 / 標題），逐個剝離直到沒有為止
    for (let guard = 0; guard < 8; guard += 1) {
      let m = line.match(/^\[(left|center|right)\]\s*/i);
      if (m) {
        align = m[1].toLowerCase();
        alignExplicit = true;
        line = line.slice(m[0].length);
        continue;
      }
      m = line.match(/^(#{1,3})\s+/);
      if (m) {
        heading = 'h' + m[1].length;
        line = line.slice(m[0].length);
        continue;
      }
      m = line.match(/^>\s*/);
      if (m) {
        type = 'quote';
        line = line.slice(m[0].length);
        continue;
      }
      m = line.match(/^[-*]\s+/);
      if (m) {
        type = 'bullet';
        line = line.slice(m[0].length);
        continue;
      }
      break;
    }
    blocks.push({
      type: type,
      heading: heading,
      align: align,
      alignExplicit: alignExplicit,
      runs: parseInline(line, {}),
    });
  });
  return blocks;
}

/* ---------- run -> TextRenderer 語法 ---------- */

function escapeInlineText(text) {
  return String(text).replace(/[\\*~`<]/g, function (ch) { return '\\' + ch; });
}

function serializeRun(run, doEscape) {
  const text = run.t || '';
  if (!text) return '';
  const opens = [];
  const closes = [];
  const push = function (open, close) {
    opens.push(open);
    closes.unshift(close);
  };

  // TextRenderer 的 `**` 解析器會把緊接在 `**` 之後的 `*` 一併吃掉（`***x***` 解析
  // 失敗），而 `*` 內部的 find('*') 又不會跳過轉義字元。因此：
  // - 斜體遇到含 `*` 的文字時放棄斜體，避免產出被解析壞的字串；
  // - 粗體+斜體同一段時，用空值標籤（解析器視為 no-op）隔開 `**` 與 `*`；
  //   空值標籤挑選這一段沒用到的 tag，避免同名巢狀導致 find 找錯結尾。
  const hasItalic = !!run.i && text.indexOf('*') < 0;
  const hasCode = !!run.code && text.indexOf('`') < 0;
  let separatorTag = '';
  if (run.b && hasItalic) {
    const candidates = ['color', 'bg', 'size', 'stroke', 'font'];
    for (let i = 0; i < candidates.length; i += 1) {
      if (!run[candidates[i]]) { separatorTag = candidates[i]; break; }
    }
    if (!separatorTag) {
      // 五種 tag 都用上了，找不到安全的隔離標籤：捨棄斜體避免壞字串。
      return serializeRun(Object.assign({}, run, { i: false }), doEscape);
    }
  }

  if (run.b) push('**', '**');
  if (separatorTag) push('<' + separatorTag + ':>', '</' + separatorTag + '>');
  if (hasItalic) push('*', '*');
  if (run.s) push('~~', '~~');
  if (run.u) push('<u>', '</u>');
  if (run.stroke) push('<stroke:' + run.stroke + '>', '</stroke>');
  if (run.size) push('<size:' + run.size + '>', '</size>');
  if (run.font) push('<font:' + run.font + '>', '</font>');
  if (run.color) push('<color:' + run.color + '>', '</color>');
  if (run.bg) push('<bg:' + run.bg + '>', '</bg>');
  if (hasCode) push('`', '`');

  const body = hasCode ? text : (doEscape ? escapeInlineText(text) : text);
  return opens.join('') + body + closes.join('');
}

function serializeBlocks(blocks, doEscape) {
  const lines = [];
  (blocks || []).forEach(function (block) {
    let prefix = '';
    if (block.alignExplicit || block.align === 'center' || block.align === 'right') {
      prefix += '[' + (block.align || 'left') + '] ';
    }
    const hasText = runLength(block.runs) > 0;
    if (hasText) prefix += (TYPE_PREFIX[block.type] || '') + (HEADING_PREFIX[block.heading] || '');
    const body = (block.runs || []).map(function (r) { return serializeRun(r, doEscape); }).join('');
    lines.push(prefix + body);
  });
  return lines.join('\n');
}

const MD_LINE_PREFIX_RE = /^(?:\[(?:left|center|right)\]\s*|#{1,3}\s+|[-*]\s+|>\s*)/mi;
const MD_INLINE_TRIGGER_RE = new RegExp(
  '(?:\\*\\*[^*\\n]+?\\*\\*|\\*[^*\\n]+?\\*|~~[^~\\n]+?~~|`[^`\\n]+?`'
  + '|<u>[\\s\\S]*?<\\/u>'
  + '|<color:[^>]+?>[\\s\\S]*?<\\/color>|<bg:[^>]+?>[\\s\\S]*?<\\/bg>'
  + '|<size:[^>]+?>[\\s\\S]*?<\\/size>|<stroke:[^>]+?>[\\s\\S]*?<\\/stroke>'
  + '|<font:[^>]+?>[\\s\\S]*?<\\/font>)',
  'i'
);

function hasMarkdownSyntax(text) {
  if (!text) return false;
  return MD_LINE_PREFIX_RE.test(text) || MD_INLINE_TRIGGER_RE.test(text);
}

function plainTextOfMarkdown(text) {
  // 給 placeholder 用：把呼叫端字串裡的富文本語法拿掉，只顯示人看的文字，
  // 不要讓使用者在提示文字裡看到 <color:#ff6699> 這種原始語法。
  return parseMarkdown(text).map(function (block) {
    return (block.runs || []).map(function (run) { return run.t; }).join('');
  }).join('\n');
}

function serializeModel(blocks) {
  // 先帶轉義序列化；若結果完全沒有任何 Markdown 語法，TextRenderer 會走純文字
  // 渲染（不解析反斜線），此時必須把轉義還原成原字元，否則使用者會看到反斜線。
  const escaped = serializeBlocks(blocks, true);
  if (!hasMarkdownSyntax(escaped)) return serializeBlocks(blocks, false);
  return escaped;
}

/* ---------- 建立編輯器 ---------- */

function createEditor(host, setTriggerValue, memKey, memory) {
  const S = {
    host: host,
    memKey: memKey,
    memory: memory,
    data: null,
    composing: false,
    emitTimer: 0,
    lastEmitted: '',
    lastSeen: null,
    savedAbs: null,
    scale: 0.55,
    fresh: true,
  };

  const root = host.getRootNode();
  const isFocused = function () {
    try {
      return root && root.activeElement === S.editor;
    } catch (err) {
      return false;
    }
  };

  /* ---- 骨架 ---- */
  const head = document.createElement('div');
  head.className = 'rte-head';
  const labelEl = document.createElement('span');
  labelEl.className = 'rte-label';
  const helpEl = document.createElement('span');
  helpEl.className = 'rte-help';
  helpEl.textContent = '?';
  helpEl.style.display = 'none';
  head.appendChild(labelEl);
  head.appendChild(helpEl);

  const bar = document.createElement('div');
  bar.className = 'rte-bar';
  bar.innerHTML = [
    '<select class="rte-style-select font" data-style="font_name" title="字体"></select>',
    '<span class="rte-menu-wrap">',
    '  <button type="button" class="rte-btn" data-cmd="menu" data-val="weight" title="字重 / 标题 / 字号">字重<span class="rte-caret">▾</span></button>',
    '  <div class="rte-menu" data-menu="weight"></div>',
    '</span>',
    '<span class="rte-menu-wrap">',
    '  <button type="button" class="rte-btn" data-cmd="menu" data-val="color" title="主文字色 / 描边 / 预设样式">颜色<span class="rte-caret">▾</span></button>',
    '  <div class="rte-menu" data-menu="color"></div>',
    '</span>',
    '<span class="rte-sep"></span>',
    '<button type="button" class="rte-btn b" data-cmd="toggle" data-key="b" title="粗体 (Ctrl+B)">B</button>',
    '<button type="button" class="rte-btn i" data-cmd="toggle" data-key="i" title="斜体 (Ctrl+I)">I</button>',
    '<button type="button" class="rte-btn u" data-cmd="toggle" data-key="u" title="下划线 (Ctrl+U)">U</button>',
    '<button type="button" class="rte-btn s" data-cmd="toggle" data-key="s" title="删除线">S</button>',
    '<span class="rte-sep"></span>',
    '<button type="button" class="rte-btn" data-cmd="block" data-val="quote" title="引用">引用</button>',
    '<button type="button" class="rte-btn" data-cmd="block" data-val="bullet" title="列表">列表</button>',
    '<span class="rte-sep"></span>',
    '<button type="button" class="rte-btn" data-cmd="align" data-val="left" title="整段靠左（寫入行首標記，可與引用/標題並存）">左</button>',
    '<button type="button" class="rte-btn" data-cmd="align" data-val="center" title="整段居中（寫入行首標記，可與引用/標題並存）">中</button>',
    '<button type="button" class="rte-btn" data-cmd="align" data-val="right" title="整段靠右（寫入行首標記，可與引用/標題並存）">右</button>',
  ].join('');

  const wrap = document.createElement('div');
  wrap.className = 'rte-edit-wrap empty';
  const ph = document.createElement('div');
  ph.className = 'rte-ph';
  const editor = document.createElement('div');
  editor.className = 'rte-editor';
  editor.contentEditable = 'true';
  editor.spellcheck = false;
  editor.setAttribute('role', 'textbox');
  editor.setAttribute('aria-multiline', 'true');
  wrap.appendChild(ph);
  wrap.appendChild(editor);

  host.appendChild(head);
  host.appendChild(bar);
  host.appendChild(wrap);
  S.editor = editor;

  /* ---- 工具列：字體 / 字重(含字號) / 顏色(主色+描邊) ---- */
  const weightMenuEl = bar.querySelector('.rte-menu[data-menu="weight"]');
  weightMenuEl.innerHTML = [
    '<div class="rte-menu-title">字重 / 标题</div>',
    '<div class="rte-weight-row">',
    '  <button type="button" class="rte-btn" data-cmd="weight-choice" data-val="p">正文</button>',
    '  <button type="button" class="rte-btn" data-cmd="weight-choice" data-val="b">粗体</button>',
    '  <button type="button" class="rte-btn" data-cmd="weight-choice" data-val="h1">标题1</button>',
    '  <button type="button" class="rte-btn" data-cmd="weight-choice" data-val="h2">标题2</button>',
    '  <button type="button" class="rte-btn" data-cmd="weight-choice" data-val="h3">标题3</button>',
    '</div>',
    '<div class="rte-menu-title">字号 (px)</div>',
    '<select class="rte-style-select size" data-style="font_size" style="width:100%"></select>',
  ].join('');
  const weightBtns = weightMenuEl.querySelectorAll('[data-cmd="weight-choice"]');
  const sizeSel = weightMenuEl.querySelector('[data-style="font_size"]');

  const colorMenuEl = bar.querySelector('.rte-menu[data-menu="color"]');
  colorMenuEl.innerHTML = [
    '<div class="rte-menu-title">主文字色</div>',
    '<label class="rte-field"><input type="color" data-style="color"><span data-color-hex="1"></span></label>',
    '<div class="rte-menu-title">最近用过</div>',
    '<div class="rte-swatches" data-recent="color"></div>',
    '<div class="rte-menu-title">框线（行内文字描边）</div>',
    '<div class="rte-swatches" data-recent="stroke"></div>',
    '<label class="rte-field">自定义框线 <input type="color" data-inline-stroke="color"></label>',
    '<label class="rte-field"><input type="checkbox" data-inline-stroke="off"> 取消框线</label>',
    '<div class="rte-menu-title">描边（片段默认，默认无颜色）</div>',
    '<label class="rte-field"><input type="checkbox" data-stroke="enable"> 启用描边</label>',
    '<label class="rte-field">描边色 <input type="color" data-stroke="color"></label>',
    '<label class="rte-field">宽度 <input type="range" min="0" max="6" step="1" data-stroke="width"></label>',
    '<div class="rte-menu-title">行距</div>',
    '<label class="rte-field"><input type="range" min="0" max="24" step="1" data-stroke="lspace"></label>',
  ].join('');
  const fontSel = bar.querySelector('[data-style="font_name"]');
  const colorInp = colorMenuEl.querySelector('input[data-style="color"]');
  const colorHexEl = colorMenuEl.querySelector('[data-color-hex="1"]');
  const recentColorEl = colorMenuEl.querySelector('[data-recent="color"]');
  const recentStrokeEl = colorMenuEl.querySelector('[data-recent="stroke"]');
  const inlineStrokeInp = colorMenuEl.querySelector('input[data-inline-stroke="color"]');
  const inlineStrokeOff = colorMenuEl.querySelector('input[data-inline-stroke="off"]');
  const strokeEnable = colorMenuEl.querySelector('[data-stroke="enable"]');
  const strokeColor = colorMenuEl.querySelector('[data-stroke="color"]');
  const strokeWidth = colorMenuEl.querySelector('[data-stroke="width"]');
  const strokeLspace = colorMenuEl.querySelector('[data-stroke="lspace"]');
  const alignStyleBtns = bar.querySelectorAll('[data-cmd="align"]');
  const SIZE_CHOICES = [18, 20, 22, 24, 26, 28, 30, 32, 34, 36, 40, 44, 48, 52, 56];

  S.style = {
    font_name: '',
    font_size: Number((S.data && S.data.baseFontSize) || 26),
    color: '#FFFFFF',
    stroke_enable: true,
    stroke_color: '#111827',
    stroke_width: 2,
    line_spacing: 8,
    horizontal_align: 'left',
  };
  S.fonts = [];
  S.recentColors = loadRecentColors();
  S.styleEmitAt = 0;
  let styleEmitTimer = 0;

  function normHex(v) {
    const s = String(v || '').trim();
    if (/^#[0-9a-fA-F]{6}$/.test(s)) return s.toLowerCase();
    if (/^#[0-9a-fA-F]{3}$/.test(s)) {
      return ('#' + s[1] + s[1] + s[2] + s[2] + s[3] + s[3]).toLowerCase();
    }
    return '#ffffff';
  }

  /* ---- 最近用过的颜色（存在 localStorage，最多 6 个） ---- */
  const RECENT_COLORS_KEY = 'chugen_rte_recent_colors';
  function loadRecentColors() {
    try {
      const raw = (typeof window !== 'undefined' && window.localStorage)
        ? window.localStorage.getItem(RECENT_COLORS_KEY) : '';
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr)
        ? arr.filter(function (x) { return /^#[0-9a-f]{6}$/i.test(String(x)); }).slice(0, 6)
        : [];
    } catch (e) {
      return [];
    }
  }
  function saveRecentColors(arr) {
    try {
      if (typeof window !== 'undefined' && window.localStorage) {
        window.localStorage.setItem(RECENT_COLORS_KEY, JSON.stringify(arr));
      }
    } catch (e) { /* 隱私模式可能禁用 localStorage，忽略 */ }
  }
  function renderSwatchesRow(el, colors, cmd) {
    if (!el) return;
    el.innerHTML = '';
    if (!colors || !colors.length) {
      const empty = document.createElement('span');
      empty.className = 'rte-swatch-empty';
      empty.textContent = '（还没有用过）';
      el.appendChild(empty);
      return;
    }
    colors.forEach(function (hex) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'rte-swatch';
      b.style.background = hex;
      b.setAttribute('data-hex', hex);
      b.setAttribute('data-swatch-cmd', cmd);
      b.title = hex;
      el.appendChild(b);
    });
  }
  function renderRecentSwatches() {
    renderSwatchesRow(recentColorEl, S.recentColors, 'color');
    renderSwatchesRow(recentStrokeEl, S.recentColors, 'stroke');
  }
  function rememberColor(hex) {
    const h = normHex(hex);
    const rest = (S.recentColors || []).filter(function (x) { return x !== h; });
    S.recentColors = [h].concat(rest).slice(0, 6);
    saveRecentColors(S.recentColors);
    renderRecentSwatches();
  }

  function populateStyleOptions() {
    const fonts = Array.isArray(S.fonts) ? S.fonts : [];
    const curFont = String(S.style.font_name || '');
    const want = fonts.slice();
    if (curFont && want.indexOf(curFont) < 0) want.unshift(curFont);
    fontSel.innerHTML = want.map(function (f) {
      return '<option value="' + String(f).replace(/"/g, '&quot;') + '">' +
        String(f).replace(/</g, '&lt;') + '</option>';
    }).join('');
    fontSel.value = curFont && want.indexOf(curFont) >= 0 ? curFont : (want[0] || '');

    const curSize = Number(S.style.font_size) || 26;
    const sizes = SIZE_CHOICES.slice();
    if (sizes.indexOf(curSize) < 0) {
      sizes.push(curSize);
      sizes.sort(function (a, b) { return a - b; });
    }
    sizeSel.innerHTML = sizes.map(function (n) {
      return '<option value="' + n + '">' + n + '</option>';
    }).join('');
    sizeSel.value = String(curSize);
  }

  function refreshStyleControls() {
    S.style.font_size = Math.max(16, Math.min(56, Number(S.style.font_size) || 26));
    if (S.fonts && S.fonts.length) {
      if (!S.style.font_name || S.fonts.indexOf(S.style.font_name) < 0) {
        S.style.font_name = S.fonts[0];
      }
    }
    if (fontSel.options.length) fontSel.value = S.style.font_name;
    if (!sizeSel.querySelector('option[value="' + String(S.style.font_size) + '"]')) {
      populateStyleOptions();
    }
    sizeSel.value = String(S.style.font_size);
    colorInp.value = normHex(S.style.color);
    if (colorHexEl) colorHexEl.textContent = normHex(S.style.color);
    strokeEnable.checked = !!S.style.stroke_enable;
    strokeColor.value = normHex(S.style.stroke_color);
    strokeWidth.value = String(Math.max(0, Math.min(6, Number(S.style.stroke_width) || 0)));
    strokeLspace.value = String(Math.max(0, Math.min(24, Number(S.style.line_spacing) || 0)));
    alignStyleBtns.forEach(function (b) {
      b.classList.toggle('on', String(S.style.horizontal_align || 'left') === b.getAttribute('data-val'));
    });
    // 讓編輯區預覽也貼近實際字體大小（換算成編輯器 15px 基準）
    const base = Number((S.data && S.data.baseFontSize) || 26);
    const ratio = Math.max(0.5, Math.min(2.4, S.style.font_size / Math.max(1, base)));
    host.style.setProperty('--rte-style-scale', String(ratio));
  }

  function emitStyleNow() {
    if (styleEmitTimer) {
      clearTimeout(styleEmitTimer);
      styleEmitTimer = 0;
    }
    S.styleEmitAt = Date.now();
    try {
      emitAction(host, {
        type: 'style',
        style: Object.assign({}, S.style),
        nonce: String(Date.now()) + '_' + Math.random().toString(36).slice(2, 8),
      });
    } catch (err) {
      /* 表單內不允許 trigger，忽略即可 */
    }
  }

  function scheduleStyleEmit() {
    if (styleEmitTimer) clearTimeout(styleEmitTimer);
    styleEmitTimer = setTimeout(function () {
      styleEmitTimer = 0;
      emitStyleNow();
    }, 220);
  }

  fontSel.addEventListener('change', function () {
    S.style.font_name = fontSel.value;
    scheduleStyleEmit();
  });
  sizeSel.addEventListener('change', function () {
    S.style.font_size = Number(sizeSel.value) || 26;
    scheduleStyleEmit();
  });
  colorInp.addEventListener('input', function () {
    S.style.color = colorInp.value;
    scheduleStyleEmit();
  });
  colorInp.addEventListener('change', function () {
    rememberColor(colorInp.value);
  });

  // 最近用過色塊：點一下套到選取範圍（主文字色或行內框線）
  colorMenuEl.addEventListener('click', function (ev) {
    const sw = (ev.target && ev.target.closest) ? ev.target.closest('[data-swatch-cmd]') : null;
    if (!sw) return;
    ev.preventDefault();
    const hex = sw.getAttribute('data-hex');
    const cmd = sw.getAttribute('data-swatch-cmd');
    if (!hex || !cmd) return;
    doColor(cmd, hex);
    rememberColor(hex);
  });
  if (inlineStrokeInp) {
    inlineStrokeInp.addEventListener('input', function () {
      const hex = normHex(inlineStrokeInp.value);
      doColor('stroke', hex);
      rememberColor(hex);
    });
  }
  if (inlineStrokeOff) {
    inlineStrokeOff.addEventListener('change', function () {
      if (!inlineStrokeOff.checked) return;
      doClear('stroke');
      inlineStrokeOff.checked = false;
      syncToolbar();
    });
  }
  strokeEnable.addEventListener('change', function () {
    S.style.stroke_enable = !!strokeEnable.checked;
    scheduleStyleEmit();
  });
  strokeColor.addEventListener('input', function () {
    S.style.stroke_color = strokeColor.value;
    scheduleStyleEmit();
  });
  strokeWidth.addEventListener('input', function () {
    S.style.stroke_width = Number(strokeWidth.value) || 0;
    scheduleStyleEmit();
  });
  strokeLspace.addEventListener('input', function () {
    S.style.line_spacing = Number(strokeLspace.value) || 0;
    scheduleStyleEmit();
  });

  /* ---- DOM -> model ---- */
  function blockTypeOf(el) {
    const dt = el.getAttribute('data-type');
    if (dt === 'quote' || dt === 'bullet' || dt === 'p') return dt;
    const tag = el.tagName.toLowerCase();
    if (tag === 'blockquote') return 'quote';
    if (tag === 'li') return 'bullet';
    return 'p';
  }
  function blockHeadingOf(el) {
    const dh = (el.getAttribute('data-heading') || '').toLowerCase();
    if (dh === 'h1' || dh === 'h2' || dh === 'h3') return dh;
    // 舊資料把標題放在 data-type 或標籤上
    const dt = (el.getAttribute('data-type') || '').toLowerCase();
    if (dt === 'h1' || dt === 'h2' || dt === 'h3') return dt;
    const tag = el.tagName.toLowerCase();
    if (tag === 'h1' || tag === 'h2' || tag === 'h3') return tag;
    return '';
  }
  function blockAlignOf(el) {
    const da = (el.getAttribute('data-align') || '').toLowerCase();
    if (da === 'center' || da === 'right' || da === 'left') return da;
    const st = (el.style && el.style.textAlign) || '';
    if (st === 'center' || st === 'right') return st;
    return 'left';
  }
  function styleFromInlineEl(el, inherited) {
    const st = copyStyle(inherited);
    const saved = el.__rteStyle;
    if (saved) {
      STYLE_KEYS.forEach(function (k) { if (saved[k]) st[k] = saved[k]; else delete st[k]; });
      return st;
    }
    const raw = (el.getAttribute('style') || '').toLowerCase();
    if (raw.indexOf('font-weight: bold') >= 0 || raw.indexOf('font-weight:bold') >= 0 || raw.indexOf('font-weight: 700') >= 0) st.b = true;
    if (raw.indexOf('font-style: italic') >= 0 || raw.indexOf('font-style:italic') >= 0) st.i = true;
    if (raw.indexOf('line-through') >= 0) st.s = true;
    if (raw.indexOf('underline') >= 0) st.u = true;
    return st;
  }

  function readBlocks() {
    const blocks = [];
    let cur = null;
    const ensure = function (type, heading, align, alignExplicit) {
      if (!cur) {
        cur = {
          type: type || 'p',
          heading: heading || '',
          align: align || 'left',
          alignExplicit: !!alignExplicit,
          runs: [],
        };
        blocks.push(cur);
      }
      return cur;
    };
    const addText = function (style, text) {
      if (!text) return;
      const block = ensure('p', '', 'left', false);
      const last = block.runs[block.runs.length - 1];
      const run = mkRun(text, style);
      if (!run) return;
      if (last && sameStyle(last, run)) last.t += run.t;
      else block.runs.push(run);
    };
    const endLine = function () { cur = null; };

    const walk = function (node, style) {
      const kids = Array.prototype.slice.call(node.childNodes);
      for (let i = 0; i < kids.length; i += 1) {
        const child = kids[i];
        if (child.nodeType === 3) {
          addText(style, child.nodeValue);
          continue;
        }
        if (child.nodeType !== 1) continue;
        const tag = child.tagName.toLowerCase();
        if (tag === 'br') {
          endLine();
          continue;
        }
        const isBlock = tag === 'div' || tag === 'p' || tag === 'ul' || tag === 'ol'
          || tag === 'li' || tag === 'blockquote' || /^h[1-6]$/.test(tag)
          || (child.classList && child.classList.contains('rte-line'));
        if (isBlock) {
          endLine();
          ensure(blockTypeOf(child), blockHeadingOf(child), blockAlignOf(child),
                 child.getAttribute('data-align') !== null);
          walk(child, style);
          endLine();
        } else {
          walk(child, styleFromInlineEl(child, style));
        }
      }
    };

    walk(editor, {});
    if (!blocks.length) blocks.push({ type: 'p', heading: '', align: 'left', alignExplicit: false, runs: [] });
    blocks.forEach(function (b) { b.runs = mergeRuns(b.runs); });
    return blocks;
  }

  /* ---- model -> DOM ---- */
  function runStyleToCss(run) {
    const css = {};
    const baseFs = S.editor ? parseFloat(getComputedStyle(S.editor).fontSize) || 15 : 15;
    if (run.b) css.fontWeight = '700';
    if (run.i) css.fontStyle = 'italic';
    if (run.u && run.s) css.textDecoration = 'underline line-through';
    else if (run.u) css.textDecoration = 'underline';
    else if (run.s) css.textDecoration = 'line-through';
    if (run.code) {
      if (run.color) css.color = run.color;
    } else if (run.color) {
      css.color = run.color;
    }
    if (!run.code && run.bg) css.background = run.bg;
    if (run.size) {
      const spec = parseSizeSpecJS(run.size);
      if (spec && spec.px) {
        css.fontSize = Math.max(7, Math.min(64, spec.px * S.scale)).toFixed(1) + 'px';
      } else if (spec && spec.scale) {
        css.fontSize = (baseFs * Math.max(0.5, Math.min(3, spec.scale))).toFixed(1) + 'px';
      }
    }
    if (run.font) css.fontFamily = '"' + String(run.font).replace(/"/g, '') + '", inherit';
    if (run.stroke) {
      const col = run.stroke;
      const sh = [];
      for (let a = 0; a < 360; a += 45) {
        const rad = (a * Math.PI) / 180;
        sh.push((Math.cos(rad)).toFixed(2) + 'px ' + (Math.sin(rad)).toFixed(2) + 'px 0 ' + col);
      }
      css.textShadow = sh.join(', ');
    }
    return css;
  }

  function renderRun(run) {
    const el = document.createElement('span');
    if (run.code) el.className = 'rte-code';
    const css = runStyleToCss(run);
    Object.keys(css).forEach(function (k) { el.style[k] = css[k]; });
    el.__rteStyle = copyStyle(run);
    el.textContent = run.t;
    return el;
  }

  function renderBlocks(blocks) {
    editor.textContent = '';
    (blocks.length ? blocks : [{ type: 'p', heading: '', align: 'left', alignExplicit: false, runs: [] }])
      .forEach(function (block) {
        const line = document.createElement('div');
        line.className = 'rte-line';
        line.setAttribute('data-type', block.type || 'p');
        if (block.heading) line.setAttribute('data-heading', block.heading);
        if (block.alignExplicit || block.align === 'center' || block.align === 'right') {
          line.setAttribute('data-align', block.align || 'left');
        }
        if (block.align === 'center' || block.align === 'right') line.style.textAlign = block.align;
        if (!block.runs.length) {
          line.appendChild(document.createElement('br'));
        } else {
          block.runs.forEach(function (run) { line.appendChild(renderRun(run)); });
        }
        editor.appendChild(line);
      });
    updatePlaceholder();
  }

  /* ---- 選取範圍：絕對字元座標（行間以 \n 計） ---- */
  function totalLength(blocks) {
    let n = 0;
    blocks.forEach(function (b, idx) {
      n += runLength(b.runs);
      if (idx < blocks.length - 1) n += 1;
    });
    return n;
  }

  function lineTextLengths(blocks) {
    return blocks.map(function (b) { return runLength(b.runs); });
  }

  function offsetInLine(lineEl, pointNode, pointOffset) {
    try {
      const r = document.createRange();
      r.selectNodeContents(lineEl);
      r.setEnd(pointNode, pointOffset);
      return r.toString().length;
    } catch (err) {
      return 0;
    }
  }

  function absIndex(node, offset) {
    if (!node) return null;
    if (node === editor) {
      let acc = 0;
      for (let i = 0; i < Math.min(offset, editor.children.length); i += 1) {
        acc += (editor.children[i].textContent || '').length + 1;
      }
      return offset > 0 ? acc - 1 : 0;
    }
    let lineEl = node.nodeType === 1 ? node : node.parentNode;
    while (lineEl && lineEl.parentNode !== editor) lineEl = lineEl.parentNode;
    if (!lineEl || lineEl.nodeType !== 1 || lineEl.parentNode !== editor) return null;
    let idx = 0;
    const kids = editor.children;
    for (let i = 0; i < kids.length; i += 1) {
      if (kids[i] === lineEl) break;
      const len = (kids[i].textContent || '').length;
      idx += len + 1;
    }
    return idx + offsetInLine(lineEl, node, offset);
  }

  function inLinePoint(lineEl, off) {
    if (!lineEl) return { node: editor, offset: 0 };
    const walker = document.createTreeWalker(lineEl, NodeFilter.SHOW_TEXT, null);
    let acc = 0;
    let node = walker.nextNode();
    while (node) {
      const len = node.nodeValue.length;
      if (off <= acc + len) {
        return { node: node, offset: Math.max(0, Math.min(len, off - acc)) };
      }
      acc += len;
      node = walker.nextNode();
    }
    return { node: lineEl, offset: lineEl.childNodes.length };
  }

  function pointFromAbs(abs) {
    const target = Math.max(0, abs);
    const lines = Array.prototype.slice.call(editor.children);
    let pos = 0;
    for (let i = 0; i < lines.length; i += 1) {
      const len = (lines[i].textContent || '').length;
      if (target <= pos + len) return inLinePoint(lines[i], target - pos);
      pos += len + 1;
      if (i === lines.length - 1) return inLinePoint(lines[i], len);
    }
    return { node: editor, offset: 0 };
  }

  // Chrome 的 window.getSelection() 在 shadow DOM 內常被 retarget 到 host（拿不到編輯區
  // 內的實際節點），ShadowRoot.getSelection() 才拿得到真正的編輯選取範圍。
  function activeSelection() {
    try {
      const r = editor.getRootNode();
      if (r && typeof r.getSelection === 'function') {
        const s = r.getSelection();
        if (s && s.rangeCount) {
          const range = s.getRangeAt(0);
          if (editor.contains(range.startContainer) || range.startContainer === editor) return s;
        }
      }
    } catch (err) {
      /* 忽略，退回 window.getSelection() */
    }
    return window.getSelection ? window.getSelection() : null;
  }

  function getSelInfo() {
    const sel = activeSelection();
    if (!sel || !sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    if (!editor.contains(range.startContainer) && range.startContainer !== editor) return null;
    if (!editor.contains(range.endContainer) && range.endContainer !== editor) return null;
    const a = absIndex(range.startContainer, range.startOffset);
    const b = absIndex(range.endContainer, range.endOffset);
    if (a === null || b === null) return null;
    return { a: Math.min(a, b), b: Math.max(a, b), collapsed: a === b };
  }

  function setSelAbs(a, b) {
    const p1 = pointFromAbs(a);
    const p2 = pointFromAbs(b);
    try {
      const range = document.createRange();
      range.setStart(p1.node, p1.offset);
      range.setEnd(p2.node, p2.offset);
      let sel = null;
      try {
        const r = editor.getRootNode();
        if (r && typeof r.getSelection === 'function') sel = r.getSelection();
      } catch (err) {
        sel = null;
      }
      if (!sel) sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      S.editor.focus({ preventScroll: true });
    } catch (err) {
      /* 忽略：極端 DOM 狀況下不讓整個組件掛掉 */
    }
  }

  function rememberSelection() {
    const info = getSelInfo();
    if (!info) return;
    S.savedAbs = { a: info.a, b: info.b };
    if (memory) {
      memory[S.memKey] = Object.assign({}, memory[S.memKey] || {}, { a: info.a, b: info.b, focused: true });
    }
  }

  function actionSelection(blocks) {
    const info = getSelInfo();
    if (info) S.savedAbs = { a: info.a, b: info.b };
    if (!S.savedAbs) return null;
    const total = totalLength(blocks);
    const a = Math.max(0, Math.min(total, S.savedAbs.a));
    const b = Math.max(0, Math.min(total, S.savedAbs.b));
    return { a: Math.min(a, b), b: Math.max(a, b), collapsed: a === b };
  }

  /* ---- 選取範圍 -> 區塊座標 ---- */
  function rangeToBlocks(blocks, a, b) {
    const lens = lineTextLengths(blocks);
    let ia = 0;
    let oa = 0;
    let acc = 0;
    for (let i = 0; i < lens.length; i += 1) {
      if (a <= acc + lens[i]) { ia = i; oa = a - acc; break; }
      acc += lens[i] + 1;
      if (i === lens.length - 1) { ia = i; oa = lens[i]; }
    }
    let ib = ia;
    let ob = oa;
    acc = 0;
    for (let i = 0; i < lens.length; i += 1) {
      if (b <= acc + lens[i]) { ib = i; ob = b - acc; break; }
      acc += lens[i] + 1;
      if (i === lens.length - 1) { ib = i; ob = lens[i]; }
    }
    return { ia: ia, oa: oa, ib: ib, ob: ob };
  }

  function blocksForLines(blocks, a, b) {
    const lens = lineTextLengths(blocks);
    const pick = function (pos, isEnd) {
      let acc = 0;
      for (let i = 0; i < lens.length; i += 1) {
        if (pos <= acc + lens[i]) {
          if (isEnd && pos === acc && pos > 0) return Math.max(0, i - 1);
          return i;
        }
        acc += lens[i] + 1;
      }
      return Math.max(0, lens.length - 1);
    };
    const ia = pick(a, false);
    const ib = pick(Math.max(a, b - 1), false);
    return { ia: ia, ib: Math.max(ia, ib) };
  }

  /* ---- model 文字編輯 ---- */
  function inheritLineType(block) {
    return block.type === 'h1' || block.type === 'h2' || block.type === 'h3' ? 'p' : block.type;
  }

  function replaceRange(blocks, a, b, text, opts) {
    const options = opts || {};
    const rc = rangeToBlocks(blocks, a, b);
    const head = Object.assign({}, blocks[rc.ia]);
    const tail = Object.assign({}, blocks[rc.ib]);
    head.runs = sliceRuns(blocks[rc.ia].runs, 0, rc.oa);
    tail.runs = sliceRuns(blocks[rc.ib].runs, rc.ob, Infinity);

    const parts = String(text == null ? '' : text).split('\n');
    const insertStyle = options.insertStyle || {};
    const makePartRuns = function (part) {
      const r = mkRun(part, insertStyle);
      return r ? [r] : [];
    };

    const newBlocks = blocks.slice(0, rc.ia);
    if (parts.length === 1) {
      head.runs = concatRuns(head.runs, makePartRuns(parts[0]));
      head.runs = concatRuns(head.runs, tail.runs);
      newBlocks.push(head);
      return { blocks: newBlocks, caret: caretAfterInsert(blocks, rc, parts) };
    }

    const lineType = options.newLineType || inheritLineType(blocks[rc.ia]);
    head.runs = concatRuns(head.runs, makePartRuns(parts[0]));
    newBlocks.push(head);
    const middle = [];
    for (let k = 1; k < parts.length; k += 1) {
      const ln = {
        type: lineType,
        align: head.align,
        alignExplicit: head.alignExplicit,
        runs: makePartRuns(parts[k]),
      };
      middle.push(ln);
    }
    const last = middle[middle.length - 1];
    last.runs = concatRuns(last.runs, tail.runs);
    newBlocks.push.apply(newBlocks, middle);
    return { blocks: newBlocks, caret: caretAfterInsert(blocks, rc, parts) };
  }

  function caretAfterInsert(blocks, rc, parts) {
    const lens = lineTextLengths(blocks);
    let base = 0;
    for (let i = 0; i < rc.ia; i += 1) base += lens[i] + 1;
    let caret = base + rc.oa;
    parts.forEach(function (p, idx) {
      caret += p.length;
      if (idx < parts.length - 1) caret += 1;
    });
    return caret;
  }

  /* ---- 行內樣式套用 ---- */
  function applyStyleToRange(blocks, a, b, key, value) {
    const rc = rangeToBlocks(blocks, a, b);
    const out = [];
    blocks.forEach(function (block, bi) {
      if (bi < rc.ia || bi > rc.ib) {
        out.push(block);
        return;
      }
      const from = bi === rc.ia ? rc.oa : 0;
      const to = bi === rc.ib ? rc.ob : runLength(block.runs);
      const pieces = [];
      let pos = 0;
      block.runs.forEach(function (run) {
        const start = pos;
        const end = pos + run.t.length;
        pos = end;
        const s = Math.max(start, from);
        const e = Math.min(end, to);
        if (e <= s) {
          pieces.push(run);
          return;
        }
        if (s > start) {
          const pre = Object.assign({}, run);
          pre.t = run.t.slice(0, s - start);
          pieces.push(pre);
        }
        const hit = Object.assign({}, run);
        hit.t = run.t.slice(s - start, e - start);
        if (value === null || value === undefined || value === '' || value === false) delete hit[key];
        else hit[key] = value;
        pieces.push(hit);
        if (e < end) {
          const post = Object.assign({}, run);
          post.t = run.t.slice(e - start);
          pieces.push(post);
        }
      });
      out.push(Object.assign({}, block, { runs: mergeRuns(pieces) }));
    });
    return out;
  }

  function rangeAllHas(blocks, a, b, key) {
    const rc = rangeToBlocks(blocks, a, b);
    let any = false;
    for (let bi = rc.ia; bi <= rc.ib; bi += 1) {
      const block = blocks[bi];
      const from = bi === rc.ia ? rc.oa : 0;
      const to = bi === rc.ib ? rc.ob : runLength(block.runs);
      let pos = 0;
      for (let ri = 0; ri < block.runs.length; ri += 1) {
        const run = block.runs[ri];
        const start = pos;
        const end = pos + run.t.length;
        pos = end;
        const s = Math.max(start, from);
        const e = Math.min(end, to);
        if (e <= s) continue;
        any = true;
        if (!run[key]) return false;
      }
    }
    return any;
  }

  function styleAtOffset(blocks, offset, key) {
    const rc = rangeToBlocks(blocks, offset, offset);
    const block = blocks[rc.ia];
    if (!block) return null;
    let pos = 0;
    for (let i = 0; i < block.runs.length; i += 1) {
      const run = block.runs[i];
      if (rc.oa < pos + run.t.length) return run[key] || null;
      pos += run.t.length;
    }
    return null;
  }

  /* ---- 工具列 / 鍵盤動作 ---- */
  function afterModelEdit(blocks, caretA, caretB, delay) {
    renderBlocks(blocks);
    S.savedAbs = { a: caretA, b: caretB };
    setSelAbs(caretA, caretB);
    if (memory) {
      memory[S.memKey] = Object.assign({}, memory[S.memKey] || {}, { a: caretA, b: caretB, focused: true });
    }
    updatePlaceholder();
    syncToolbar();
    scheduleEmit(delay === undefined ? 60 : delay);
  }

  function doToggle(key) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    if (sel.collapsed) {
      const styleAtCaret = {};
      STYLE_KEYS.forEach(function (k) {
        const v = styleAtOffset(blocks, sel.a, k);
        if (v) styleAtCaret[k] = v;
      });
      styleAtCaret[key] = true;
      const res = replaceRange(blocks, sel.a, sel.a, DEMO_TEXT[key] || '文字', { insertStyle: styleAtCaret });
      afterModelEdit(res.blocks, res.caret, res.caret, 80);
      return;
    }
    const allHas = rangeAllHas(blocks, sel.a, sel.b, key);
    const next = applyStyleToRange(blocks, sel.a, sel.b, key, allHas ? null : true);
    afterModelEdit(next, sel.a, sel.b, 80);
  }

  function doColor(kind, value) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const key = (kind === 'size' || kind === 'bg' || kind === 'stroke') ? kind : 'color';
    if (sel.collapsed) {
      const styleAtCaret = {};
      STYLE_KEYS.forEach(function (k) {
        const v = styleAtOffset(blocks, sel.a, k);
        if (v) styleAtCaret[k] = v;
      });
      styleAtCaret[key] = value;
      const res = replaceRange(blocks, sel.a, sel.a, DEMO_TEXT[key] || '文字', { insertStyle: styleAtCaret });
      afterModelEdit(res.blocks, res.caret, res.caret, 80);
      return;
    }
    const next = applyStyleToRange(blocks, sel.a, sel.b, key, value);
    afterModelEdit(next, sel.a, sel.b, 80);
  }

  function doClear(kind) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const key = (kind === 'size' || kind === 'bg' || kind === 'stroke') ? kind : 'color';
    const next = applyStyleToRange(blocks, sel.a, sel.b, key, null);
    afterModelEdit(next, sel.a, sel.b, 80);
  }

  function doBlock(type) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const lines = blocksForLines(blocks, sel.a, sel.b);
    let allSame = true;
    for (let i = lines.ia; i <= lines.ib; i += 1) {
      if (blocks[i].type !== type) { allSame = false; break; }
    }
    const target = allSame ? 'p' : type;
    for (let i = lines.ia; i <= lines.ib; i += 1) blocks[i].type = target;
    afterModelEdit(blocks, sel.a, sel.b, 80);
  }

  function doAlign(align) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const lines = blocksForLines(blocks, sel.a, sel.b);
    for (let i = lines.ia; i <= lines.ib; i += 1) {
      blocks[i].align = align;
      blocks[i].alignExplicit = align !== 'left';
    }
    afterModelEdit(blocks, sel.a, sel.b, 80);
  }

  function doEnter() {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const rc = rangeToBlocks(blocks, sel.a, sel.b);
    const newType = inheritLineType(blocks[rc.ia]);
    const head = Object.assign({}, blocks[rc.ia]);
    head.runs = sliceRuns(blocks[rc.ia].runs, 0, rc.oa);
    const tail = Object.assign({}, blocks[rc.ib]);
    tail.runs = sliceRuns(blocks[rc.ib].runs, rc.ob, Infinity);
    const newLine = {
      type: newType,
      heading: blocks[rc.ia].heading || '',
      align: blocks[rc.ia].align,
      alignExplicit: blocks[rc.ia].alignExplicit,
      runs: tail.runs,
    };
    const next = blocks.slice(0, rc.ia).concat([head, newLine], blocks.slice(rc.ib + 1));
    let caret = 0;
    for (let i = 0; i <= rc.ia; i += 1) caret += runLength(next[i].runs) + 1;
    afterModelEdit(next, caret, caret, 200);
  }

  function doPaste(text) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const styleAtCaret = {};
    STYLE_KEYS.forEach(function (k) {
      const v = styleAtOffset(blocks, sel.a, k);
      if (v) styleAtCaret[k] = v;
    });
    const res = replaceRange(blocks, sel.a, sel.b, String(text).replace(/\r\n?/g, '\n'), {
      insertStyle: styleAtCaret,
    });
    afterModelEdit(res.blocks, res.caret, res.caret, 200);
  }

  /* ---- data 同步 / 回寫 ---- */
  function updatePlaceholder() {
    const txt = editor.textContent || '';
    wrap.classList.toggle('empty', txt.replace(/\u200b/g, '').trim() === '');
  }

  function emitNow() {
    if (S.composing) return;
    if (S.emitTimer) {
      clearTimeout(S.emitTimer);
      S.emitTimer = 0;
    }
    const text = serializeModel(readBlocks());
    if (text === S.lastEmitted) return;
    S.lastEmitted = text;
    // 存一份草稿到記憶體：Streamlit 重跑時送到元件的 data 會慢一輪（觸發值要等
    // 元件掛載後才讀得到），若重跑把元件 DOM 重建掉，靠這份草稿還原最新內容。
    if (memory) memory[S.memKey] = Object.assign({}, memory[S.memKey] || {}, { lastText: text });
    try {
      emitAction(host, {
        type: 'change',
        text: text,
        nonce: String(Date.now()) + '_' + Math.random().toString(36).slice(2, 8),
      });
    } catch (err) {
      /* 表單內不允許 trigger，忽略即可 */
    }
  }

  function scheduleEmit(delay) {
    if (S.composing) return;
    if (S.emitTimer) clearTimeout(S.emitTimer);
    S.emitTimer = setTimeout(function () {
      S.emitTimer = 0;
      emitNow();
    }, delay === undefined ? 280 : delay);
  }

  function syncWeightSelect() {
    if (!weightBtns || !weightBtns.length) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    let active = 'p';
    if (sel) {
      const rc = rangeToBlocks(blocks, sel.a, sel.b);
      const block = blocks[rc.ia];
      if (block && (block.heading === 'h1' || block.heading === 'h2' || block.heading === 'h3')) {
        active = block.heading;
      } else {
        const bold = sel.collapsed
          ? !!styleAtOffset(blocks, sel.a, 'b')
          : rangeAllHas(blocks, sel.a, sel.b, 'b');
        active = bold ? 'b' : 'p';
      }
    }
    weightBtns.forEach(function (b) {
      b.classList.toggle('on', b.getAttribute('data-val') === active);
    });
  }

  function applyWeightChoice(v) {
    if (S.composing) return;
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    if (!sel) return;
    const lines = blocksForLines(blocks, sel.a, sel.b);
    // 標題只動 heading 欄位，不碰 type：這樣「引用／列表」可以跟標題同時存在
    const setHeading = function (h) {
      for (let i = lines.ia; i <= lines.ib; i += 1) blocks[i].heading = h;
    };
    let next = blocks;
    if (v === 'b') {
      if (sel.collapsed) {
        doToggle('b');
        syncWeightSelect();
        return;
      }
      setHeading('');
      next = applyStyleToRange(blocks, sel.a, sel.b, 'b', true);
    } else if (v === 'p') {
      setHeading('');
      if (!sel.collapsed) next = applyStyleToRange(blocks, sel.a, sel.b, 'b', null);
    } else {
      setHeading(v);
    }
    afterModelEdit(next, sel.a, sel.b, 80);
  }

  function syncToolbar() {
    const blocks = readBlocks();
    const sel = actionSelection(blocks);
    const btns = bar.querySelectorAll('[data-cmd="toggle"]');
    const blockBtns = bar.querySelectorAll('[data-cmd="block"]');
    if (!sel) {
      btns.forEach(function (b) { b.classList.remove('on'); });
      blockBtns.forEach(function (b) { b.classList.remove('on'); });
      alignStyleBtns.forEach(function (b) { b.classList.remove('on'); });
      syncWeightSelect();
      return;
    }
    const rc = rangeToBlocks(blocks, sel.a, sel.b);
    const block = blocks[rc.ia];
    btns.forEach(function (b) {
      const key = b.getAttribute('data-key');
      const on = sel.collapsed
        ? !!styleAtOffset(blocks, sel.a, key)
        : rangeAllHas(blocks, sel.a, sel.b, key);
      b.classList.toggle('on', !!on);
    });
    blockBtns.forEach(function (b) {
      b.classList.toggle('on', block.type === b.getAttribute('data-val'));
    });
    // 對齊是行首標記（段落級），按鈕 on 狀態看目前所在段落的 align
    alignStyleBtns.forEach(function (b) {
      b.classList.toggle('on', String(block.align || 'left') === b.getAttribute('data-val'));
    });
    syncWeightSelect();
  }

  /* ---- 事件 ---- */
  const guardMouseDown = function (ev) {
    const target = ev.target;
    if (!target || !target.closest) return;
    // 下拉選單 / 顏色輸入 / 滑桿要讓瀏覽器自己開，不要 preventDefault
    if (target.closest('select, input, .rte-field')) return;
    const interactive = target.closest('button, .rte-swatch');
    if (interactive) {
      ev.preventDefault();
      rememberSelection();
    }
  };
  bar.addEventListener('mousedown', guardMouseDown);

  const closeMenus = function () {
    bar.querySelectorAll('.rte-menu.open').forEach(function (m) { m.classList.remove('open'); });
  };

  bar.addEventListener('click', function (ev) {
    const btn = ev.target && ev.target.closest ? ev.target.closest('[data-cmd]') : null;
    if (!btn) return;
    const cmd = btn.getAttribute('data-cmd');
    try {
      if (cmd === 'menu') {
        const menu = bar.querySelector('.rte-menu[data-menu="' + btn.getAttribute('data-val') + '"]');
        const willOpen = menu && !menu.classList.contains('open');
        closeMenus();
        if (menu && willOpen) menu.classList.add('open');
        return;
      }
      closeMenus();
      if (cmd === 'toggle') doToggle(btn.getAttribute('data-key'));
      else if (cmd === 'weight-choice') {
        applyWeightChoice(btn.getAttribute('data-val') || 'p');
      }
      else if (cmd === 'block') doBlock(btn.getAttribute('data-val'));
      else if (cmd === 'align') doAlign(btn.getAttribute('data-val') || 'left');
    } finally {
      syncToolbar();
    }
  });

  const onDocumentMouseDown = function (ev) {
    if (!host.isConnected) {
      document.removeEventListener('mousedown', onDocumentMouseDown);
      return;
    }
    // shadow DOM 外的 document 事件 target 會被 retarget 成 host，必須看 composedPath
    // 才知道是不是點在工具列 / 選單裡（否則點選單色塊會先把選單關掉，點擊落空）。
    const path = typeof ev.composedPath === 'function' ? ev.composedPath() : [];
    for (let i = 0; i < path.length; i += 1) {
      if (path[i] === bar) return;
    }
    closeMenus();
  };
  document.addEventListener('mousedown', onDocumentMouseDown);

  const onSelectionChange = function () {
    if (!host.isConnected) {
      document.removeEventListener('selectionchange', onSelectionChange);
      return;
    }
    const info = getSelInfo();
    if (info) {
      S.savedAbs = { a: info.a, b: info.b };
      if (memory) {
        memory[S.memKey] = Object.assign({}, memory[S.memKey] || {}, { a: info.a, b: info.b, focused: true });
      }
      syncToolbar();
    }
  };
  document.addEventListener('selectionchange', onSelectionChange);

  editor.addEventListener('compositionstart', function () {
    S.composing = true;
  });
  editor.addEventListener('compositionend', function () {
    S.composing = false;
    updatePlaceholder();
    scheduleEmit(280);
  });

  editor.addEventListener('input', function (ev) {
    if (S.composing || (ev && ev.isComposing)) return;
    updatePlaceholder();
    scheduleEmit(280);
  });

  editor.addEventListener('keydown', function (ev) {
    if (ev.isComposing || ev.keyCode === 229) return;
    const mod = ev.ctrlKey || ev.metaKey;
    if (mod && !ev.altKey) {
      const key = (ev.key || '').toLowerCase();
      if (key === 'b' || key === 'i' || key === 'u') {
        ev.preventDefault();
        doToggle(key);
        return;
      }
    }
    if (ev.key === 'Enter') {
      ev.preventDefault();
      doEnter();
      return;
    }
    if (ev.key === 'Escape') {
      closeMenus();
    }
  });

  editor.addEventListener('paste', function (ev) {
    ev.preventDefault();
    let text = '';
    try {
      text = (ev.clipboardData || window.clipboardData || {}).getData('text/plain') || '';
    } catch (err) {
      text = '';
    }
    if (text) doPaste(text);
  });

  editor.addEventListener('drop', function (ev) {
    ev.preventDefault();
  });

  editor.addEventListener('focus', function () {
    if (memory) {
      memory[S.memKey] = Object.assign({}, memory[S.memKey] || {}, S.savedAbs || {}, { focused: true });
    }
    syncToolbar();
  });
  editor.addEventListener('blur', function () {
    if (memory && memory[S.memKey]) memory[S.memKey].focused = false;
    emitNow();
  });
  editor.addEventListener('mouseup', rememberSelection);
  editor.addEventListener('keyup', function () { rememberSelection(); syncToolbar(); });
  editor.addEventListener('click', rememberSelection);

  /* ---- 初始內容 ---- */
  renderBlocks([]);

  /* ---- 對外 data 更新 ---- */
  function applyData(d) {
    S.data = d || {};
    const minH = Math.max(48, Number(S.data.minHeight) || 96);
    const maxVh = Math.max(20, Number(S.data.maxHeightVh) || 60);
    const fs = 15;
    host.style.setProperty('--rte-min-h', minH + 'px');
    host.style.setProperty('--rte-max-h', maxVh + 'vh');
    host.style.setProperty('--rte-fs', fs + 'px');
    const baseFont = Number(S.data.baseFontSize) || 26;
    S.scale = fs / baseFont;

    const label = String(S.data.label || '');
    labelEl.textContent = label;
    labelEl.style.display = label ? '' : 'none';
    head.style.display = label || S.data.help ? '' : 'none';
    const help = String(S.data.help || '');
    helpEl.style.display = help ? '' : 'none';
    helpEl.title = help;
    ph.textContent = plainTextOfMarkdown(String(S.data.placeholder || ''));

    const incoming = String(S.data.text == null ? '' : S.data.text);
    const sync = !!S.data.sync;
    const memo = memory ? memory[S.memKey] : null;

    if (S.fresh) {
      S.fresh = false;
      // 首次掛載以 data 為準；但 Streamlit 重跑時送到元件的 data 會慢一輪（觸發值
      // 要等元件掛載後才讀得到），若記憶體裡有較新的草稿就優先用草稿，
      // 避免元件 DOM 被重建時把剛打的字覆蓋成舊值。
      let buildText = incoming;
      if (!sync && memo && typeof memo.lastText === 'string' && memo.lastText !== incoming) {
        buildText = memo.lastText;
      }
      S.lastSeen = incoming;
      S.lastEmitted = buildText;
      renderBlocks(parseMarkdown(buildText));
      if (memo && memo.focused) {
        try {
          const total = totalLength(readBlocks());
          const a = Math.max(0, Math.min(total, memo.a || 0));
          const b = Math.max(0, Math.min(total, memo.b || 0));
          S.savedAbs = { a: a, b: b };
          setSelAbs(a, b);
        } catch (err) {
          /* 還原焦點失敗不影響使用 */
        }
      }
    } else if (S.lastSeen !== incoming) {
      S.lastSeen = incoming;
      // 只有呼叫端明確告知「外部改過文字」（data.sync）才重建 DOM；
      // 觸發回寫後 Python 端會晚一輪才拿到新字，那一輪的 data 是舊值，不能拿來重建。
      if (sync && incoming !== S.lastEmitted) {
        S.lastEmitted = incoming;
        if (memory) memory[S.memKey] = Object.assign({}, memo || {}, { lastText: incoming });
        renderBlocks(parseMarkdown(incoming));
      }
    }
    updatePlaceholder();
    syncToolbar();

    // 片段樣式（字體/字號/主色/描邊/對齊）：Python 端資料為準，但剛改完的一小段
    // 時間內保留本地值，避免觸發回寫晚一輪把使用者的選擇蓋回舊值。
    S.fonts = Array.isArray(S.data.fonts) ? S.data.fonts.slice() : [];
    const st = S.data.style;
    if (st && typeof st === 'object' && Date.now() - (S.styleEmitAt || 0) > 1500) {
      S.style = {
        font_name: String(st.font_name || ''),
        font_size: Number(st.font_size) || baseFont,
        color: String(st.color || '#FFFFFF'),
        stroke_enable: st.stroke_enable !== false,
        stroke_color: String(st.stroke_color || '#111827'),
        stroke_width: st.stroke_width == null ? 2 : Number(st.stroke_width),
        line_spacing: st.line_spacing == null ? 8 : Number(st.line_spacing),
        horizontal_align: String(st.horizontal_align || 'left'),
      };
    }
    populateStyleOptions();
    refreshStyleControls();
    renderRecentSwatches();
  }

  return {
    applyData: applyData,
    editor: editor,
    state: S,
    // 供外部檢查 / 測試用的純函式介面（不影響畫面）
    api: {
      parse: parseMarkdown,
      serialize: serializeModel,
      read: readBlocks,
      parseInline: parseInline,
    },
  };
}

  /* ---------- 宿主橋接：非 Streamlit 環境 ---------- */
  var lastHost = null;
  var autoMemSeq = 0;

  // 回寫動作：優先交給宿主回呼，其次派發 CustomEvent。
  function emitAction(host, payload) {
    if (!host) return;
    if (typeof host.__rteOnAction === 'function') {
      try {
        host.__rteOnAction(payload);
      } catch (err) {
        /* 宿主回呼出錯只吞掉，編輯器照常運作 */
      }
      return;
    }
    host.dispatchEvent(new CustomEvent('chugen-rte-action', {
      detail: payload,
      bubbles: true,
    }));
  }

  function mount(host, options) {
    if (!host) throw new Error('chugenRichText.mount: host required');
    var opts = options || {};
    var memory = (window.__chugenRteMemory = window.__chugenRteMemory || {});
    if (host.__rteState) {
      // 可重入：已掛過就只更新內容，不重建編輯器（游標不會被吃掉）。
      host.__rteState.applyData(opts.data || {});
      lastHost = host;
      return host.__rteState;
    }
    host.classList.add('rte-shell');
    if (typeof opts.onAction === 'function') host.__rteOnAction = opts.onAction;
    var memKey = opts.memKey || ('k_auto_' + (autoMemSeq += 1));
    host.__rteState = createEditor(host, null, memKey, memory);
    host.__rteState.applyData(opts.data || {});
    lastHost = host;
    return host.__rteState;
  }

  function update(host, data) {
    if (!host || !host.__rteState) return false;
    host.__rteState.applyData(data || {});
    return true;
  }

  function getValue(host) {
    var target = host || lastHost;
    if (!target || !target.__rteState || !target.__rteState.api) return '';
    return serializeModel(target.__rteState.api.read());
  }

  window.chugenRichText = { mount: mount, update: update, getValue: getValue };
})();
