/* AlphaForge GUI — dependency-free single-page app.
 * Pure vanilla JS. All charts are inline SVG built by hand. Same-origin /api only.
 */
'use strict';

/* ============================== API helper ============================== */
async function api(path, opts) {
  const res = await fetch(path, Object.assign({ headers: { 'Accept': 'application/json' } }, opts || {}));
  if (!res.ok) {
    let body = '';
    try { body = await res.text(); } catch (e) { /* ignore */ }
    const err = new Error('HTTP ' + res.status + ' for ' + path);
    err.status = res.status;
    err.body = body;
    throw err;
  }
  const ct = res.headers.get('content-type') || '';
  if (ct.indexOf('application/json') >= 0) return res.json();
  return res.text();
}
function apiPost(path, payload) {
  return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' }, body: JSON.stringify(payload || {}) });
}

/* ============================== Small utils ============================== */
const $ = (sel, root) => (root || document).querySelector(sel);
const el = (tag, attrs, children) => {
  const node = document.createElement(tag);
  if (attrs) {
    for (const k in attrs) {
      if (k === 'class') node.className = attrs[k];
      else if (k === 'html') node.innerHTML = attrs[k];
      else if (k === 'text') node.textContent = attrs[k];
      else if (k.slice(0, 2) === 'on' && typeof attrs[k] === 'function') node.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] != null) node.setAttribute(k, attrs[k]);
    }
  }
  if (children != null) {
    (Array.isArray(children) ? children : [children]).forEach(c => {
      if (c == null) return;
      node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
  }
  return node;
};
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function fmt(v, digits) {
  if (v == null || v === '' || (typeof v === 'number' && !isFinite(v))) return '—';
  if (typeof v === 'number') {
    const d = digits == null ? (Math.abs(v) >= 100 ? 1 : 4) : digits;
    return v.toFixed(d);
  }
  return String(v);
}
function fmtPct(v, digits) {
  if (v == null || (typeof v === 'number' && !isFinite(v))) return '—';
  return (v * 100).toFixed(digits == null ? 2 : digits) + '%';
}
function fmtMoney(v) {
  if (v == null || !isFinite(v)) return '—';
  const a = Math.abs(v);
  if (a >= 1e9) return (v / 1e9).toFixed(2) + 'B';
  if (a >= 1e6) return (v / 1e6).toFixed(1) + 'M';
  if (a >= 1e3) return (v / 1e3).toFixed(1) + 'K';
  return String(v);
}
function signClass(v) { return v == null || !isFinite(v) ? '' : (v > 0 ? 'pos' : v < 0 ? 'neg' : ''); }
const COLORWORDS = { good: 'good', warn: 'warn', bad: 'bad', info: 'info', pass: 'pass', fail: 'fail',
  green: 'green', yellow: 'yellow', red: 'red', gray: 'gray', computed: 'computed', DATA_GAP: 'data_gap' };
function pillClass(word) { return COLORWORDS[word] || 'gray'; }
function setHTML(node, html) { node.innerHTML = html; return node; }
function loading(msg) { return '<div class="empty"><span class="spinner"></span> ' + esc(msg || '加载中…') + '</div>'; }
function emptyBox(msg) { return '<div class="empty">' + esc(msg || '暂无数据') + '</div>'; }

/* ============================== State ============================== */
const STATE = {
  config: null,
  health: null,
  jobs: [],
  jobsTimer: null,
  eventsTimer: null,
  artifactCache: {},   // runId -> { name -> data }
};

/* ============================== Status bar ============================== */
function setStatus(text, kind) {
  const dot = $('#sb-dot'), st = $('#sb-status');
  if (st) st.textContent = text;
  if (dot) dot.className = 'dot' + (kind ? ' ' + kind : '');
}
function setStatusRight(text) { const r = $('#sb-right'); if (r) r.textContent = text || ''; }

/* ============================== Router ============================== */
const ROUTES = {};
function route(name, fn) { ROUTES[name] = fn; }

function parseHash() {
  const h = (location.hash || '#/dashboard').replace(/^#\/?/, '');
  const parts = h.split('/').filter(Boolean);
  return { name: parts[0] || 'dashboard', args: parts.slice(1) };
}
function navTo(hash) { location.hash = hash; }

async function render() {
  clearTimers();
  const { name, args } = parseHash();
  const view = $('#view');
  // highlight nav
  document.querySelectorAll('nav.side a').forEach(a => {
    a.classList.toggle('active', a.getAttribute('data-route') === name || (name === 'run' && a.getAttribute('data-route') === 'dashboard'));
  });
  const fn = ROUTES[name] || ROUTES.dashboard;
  view.innerHTML = loading();
  try {
    await fn(view, args);
  } catch (e) {
    view.innerHTML = '';
    view.appendChild(el('div', { class: 'note bad' }, '视图渲染失败：' + esc(e.message)));
    console.error(e);
  }
}
function clearTimers() {
  if (STATE.eventsTimer) { clearInterval(STATE.eventsTimer); STATE.eventsTimer = null; }
}

/* ============================== Shared loaders ============================== */
async function loadArtifact(runId, name) {
  STATE.artifactCache[runId] = STATE.artifactCache[runId] || {};
  if (name in STATE.artifactCache[runId]) return STATE.artifactCache[runId][name];
  let data = null;
  try { data = await api('/api/runs/' + encodeURIComponent(runId) + '/artifact/' + encodeURIComponent(name)); }
  catch (e) { data = { __error: e.status === 404 ? 'not available' : e.message }; }
  STATE.artifactCache[runId][name] = data;
  return data;
}

/* ============================== Charts (inline SVG) ============================== */
function svgEl(tag, attrs) {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const k in attrs) if (attrs[k] != null) n.setAttribute(k, attrs[k]);
  return n;
}
// Line chart of cumulative returns. series = [{name,color,points:[number]}], xlabels optional.
function lineChart(series, opts) {
  opts = opts || {};
  const W = opts.width || 640, H = opts.height || 220, pad = { l: 46, r: 12, t: 12, b: 24 };
  const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, class: 'chart', preserveAspectRatio: 'none' });
  let lo = Infinity, hi = -Infinity, maxLen = 0;
  series.forEach(s => { s.points.forEach(v => { if (isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }); maxLen = Math.max(maxLen, s.points.length); });
  if (!isFinite(lo)) { lo = 0; hi = 1; }
  if (lo === hi) { hi = lo + 1; lo = lo - 1; }
  const pad2 = (hi - lo) * 0.08; lo -= pad2; hi += pad2;
  const x = i => pad.l + (maxLen <= 1 ? 0 : (i / (maxLen - 1)) * (W - pad.l - pad.r));
  const y = v => pad.t + (1 - (v - lo) / (hi - lo)) * (H - pad.t - pad.b);
  // gridlines
  for (let g = 0; g <= 4; g++) {
    const gv = lo + (hi - lo) * g / 4, gy = y(gv);
    svg.appendChild(svgEl('line', { x1: pad.l, y1: gy, x2: W - pad.r, y2: gy, stroke: 'var(--line)', 'stroke-width': 1 }));
    const t = svgEl('text', { x: pad.l - 6, y: gy + 3, 'text-anchor': 'end', 'font-size': 9, fill: 'var(--faint)', 'font-family': 'var(--mono)' });
    t.textContent = (gv * 100).toFixed(1) + '%'; svg.appendChild(t);
  }
  // zero line
  if (lo < 0 && hi > 0) svg.appendChild(svgEl('line', { x1: pad.l, y1: y(0), x2: W - pad.r, y2: y(0), stroke: 'var(--line-strong)', 'stroke-width': 1, 'stroke-dasharray': '3,3' }));
  series.forEach(s => {
    let d = '';
    s.points.forEach((v, i) => { if (!isFinite(v)) return; d += (d ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1) + ' '; });
    if (d) svg.appendChild(svgEl('path', { d: d, fill: 'none', stroke: s.color || 'var(--steel)', 'stroke-width': 2, 'stroke-linejoin': 'round' }));
  });
  return svg;
}
// Sparkline for arrays of {value} or numbers.
function sparkline(values, opts) {
  opts = opts || {};
  const W = opts.width || 220, H = opts.height || 40;
  const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, class: 'spark' });
  const nums = values.map(v => typeof v === 'number' ? v : v.value).filter(v => isFinite(v));
  if (!nums.length) return svg;
  let lo = Math.min.apply(null, nums), hi = Math.max.apply(null, nums);
  if (lo === hi) { hi = lo + 1; lo -= 1; }
  const n = nums.length;
  const x = i => (n <= 1 ? 0 : (i / (n - 1)) * (W - 2)) + 1;
  const y = v => 2 + (1 - (v - lo) / (hi - lo)) * (H - 4);
  let d = '';
  nums.forEach((v, i) => { d += (d ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1) + ' '; });
  svg.appendChild(svgEl('path', { d: d, fill: 'none', stroke: opts.color || 'var(--steel)', 'stroke-width': 1.5 }));
  svg.appendChild(svgEl('circle', { cx: x(n - 1), cy: y(nums[n - 1]), r: 2.4, fill: opts.color || 'var(--steel)' }));
  return svg;
}
// Fear & Greed semicircle gauge (0-100).
function fgColor(v) {
  if (v == null) return 'var(--faint)';
  if (v < 25) return '#c0432b'; if (v < 45) return '#cf5a26'; if (v < 55) return '#b07d14';
  if (v < 75) return '#5a9e4e'; return '#3a8a5c';
}
function gaugeChart(value, label) {
  const W = 320, H = 190, cx = W / 2, cy = 168, R = 130;
  const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, class: 'chart', width: W, height: H });
  const arc = (a0, a1, color) => {
    const p0 = polar(cx, cy, R, a0), p1 = polar(cx, cy, R, a1);
    const large = (a1 - a0) > 180 ? 1 : 0;
    return svgEl('path', { d: 'M ' + p0.x + ' ' + p0.y + ' A ' + R + ' ' + R + ' 0 ' + large + ' 1 ' + p1.x + ' ' + p1.y,
      fill: 'none', stroke: color, 'stroke-width': 22, 'stroke-linecap': 'butt' });
  };
  // 0 -> 180deg(left), 100 -> 0deg(right). map value to angle along top semicircle.
  const segs = [[0, 25, '#c0432b'], [25, 45, '#cf5a26'], [45, 55, '#b07d14'], [55, 75, '#5a9e4e'], [75, 100, '#3a8a5c']];
  segs.forEach(s => { svg.appendChild(arc(180 - s[0] * 1.8, 180 - s[1] * 1.8, s[2])); });
  // needle
  if (value != null && isFinite(value)) {
    const ang = 180 - value * 1.8;
    const tip = polar(cx, cy, R - 6, ang);
    svg.appendChild(svgEl('line', { x1: cx, y1: cy, x2: tip.x, y2: tip.y, stroke: 'var(--ink)', 'stroke-width': 3, 'stroke-linecap': 'round' }));
    svg.appendChild(svgEl('circle', { cx: cx, cy: cy, r: 7, fill: 'var(--ink)' }));
  }
  return svg;
}
function polar(cx, cy, r, deg) { const a = deg * Math.PI / 180; return { x: cx + r * Math.cos(a), y: cy - r * Math.sin(a) }; }

// IC heatmap: cells = [{buy_time, sell_time, value}], color diverging around 0.
function heatmap(cells, valueKey) {
  const buys = [], sells = [];
  cells.forEach(c => { if (buys.indexOf(c.buy_time) < 0) buys.push(c.buy_time); if (sells.indexOf(c.sell_time) < 0) sells.push(c.sell_time); });
  buys.sort(); sells.sort();
  let maxAbs = 0;
  const map = {};
  cells.forEach(c => { const v = c[valueKey]; map[c.buy_time + '|' + c.sell_time] = v; if (isFinite(v)) maxAbs = Math.max(maxAbs, Math.abs(v)); });
  if (maxAbs === 0) maxAbs = 1;
  const cw = 30, ch = 22, lx = 56, ty = 56;
  const W = lx + sells.length * cw + 8, H = ty + buys.length * ch + 8;
  const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, width: Math.min(W, 760), class: 'chart' });
  sells.forEach((s, j) => {
    const t = svgEl('text', { x: lx + j * cw + cw / 2, y: ty - 6, 'text-anchor': 'middle', 'font-size': 8.5, fill: 'var(--faint)', 'font-family': 'var(--mono)', transform: 'rotate(-50 ' + (lx + j * cw + cw / 2) + ' ' + (ty - 6) + ')' });
    t.textContent = s; svg.appendChild(t);
  });
  buys.forEach((b, i) => {
    const t = svgEl('text', { x: lx - 6, y: ty + i * ch + ch / 2 + 3, 'text-anchor': 'end', 'font-size': 9, fill: 'var(--faint)', 'font-family': 'var(--mono)' });
    t.textContent = b; svg.appendChild(t);
    sells.forEach((s, j) => {
      const v = map[b + '|' + s];
      let fill = 'var(--surface-2)';
      if (isFinite(v)) {
        const ratio = Math.max(-1, Math.min(1, v / maxAbs));
        fill = ratio >= 0 ? 'rgba(58,138,92,' + (0.12 + 0.78 * ratio) + ')' : 'rgba(192,67,43,' + (0.12 + 0.78 * -ratio) + ')';
      }
      const rect = svgEl('rect', { x: lx + j * cw, y: ty + i * ch, width: cw - 1.5, height: ch - 1.5, rx: 2, fill: fill, stroke: 'var(--line)', 'stroke-width': 0.5 });
      const title = svgEl('title'); title.textContent = b + '→' + s + ': ' + (isFinite(v) ? v.toFixed(4) : 'n/a');
      rect.appendChild(title); svg.appendChild(rect);
    });
  });
  return svg;
}
// Horizontal bars
function barRows(items) {
  const max = Math.max.apply(null, items.map(i => Math.abs(i.value)).concat([1e-9]));
  const wrap = el('div');
  items.forEach(i => {
    const w = max ? Math.abs(i.value) / max * 100 : 0;
    wrap.appendChild(el('div', { class: 'barrow' }, [
      el('div', { text: i.label }),
      el('div', { class: 'track' }, el('div', { class: 'fill ' + (i.color || (i.value < 0 ? 'ember' : 'port')), style: 'width:' + w.toFixed(1) + '%' })),
      el('div', { class: 'bv', text: i.display != null ? i.display : fmt(i.value) }),
    ]));
  });
  return wrap;
}

/* ============================== Header / boot ============================== */
function renderBadges() {
  const box = $('#brand-badges');
  box.innerHTML = '';
  const c = STATE.config || {};
  const h = STATE.health || {};
  const add = (label, val) => box.appendChild(el('span', { class: 'tag', html: esc(label) + ' <b>' + esc(val) + '</b>' }));
  if (c.market_id) add('Market', c.market_id);
  if (c.caliber_version) add('Caliber', c.caliber_version);
  if (c.resolution) add('Res', c.resolution);
  if (c.benchmark) add('Bench', Array.isArray(c.benchmark) ? c.benchmark.join(',') : c.benchmark);
  if (c.model) add('Model', c.model);
  if (h.version) add('v', h.version);
}

/* ============================== Tabs helper ============================== */
function tabBar(tabs, current, onSelect) {
  const bar = el('div', { class: 'tabs' });
  tabs.forEach(t => {
    bar.appendChild(el('button', { class: t.key === current ? 'active' : '', onclick: () => onSelect(t.key) }, t.label));
  });
  return bar;
}

/* ============================== JSON tree fallback ============================== */
function jsonTree(data, key, open) {
  if (data === null || typeof data !== 'object') {
    const cls = typeof data === 'number' ? 'jn' : typeof data === 'boolean' ? 'jbool' : 'js';
    return el('div', { class: 'leaf' }, [
      key != null ? el('span', { class: 'jk', text: key + ': ' }) : null,
      el('span', { class: cls, text: typeof data === 'string' ? JSON.stringify(data) : String(data) }),
    ]);
  }
  const isArr = Array.isArray(data);
  const entries = isArr ? data.map((v, i) => [i, v]) : Object.keys(data).map(k => [k, data[k]]);
  const det = el('details', open ? { open: 'open' } : {});
  const count = entries.length;
  det.appendChild(el('summary', {}, [
    key != null ? el('span', { class: 'jk', text: key + ' ' }) : null,
    el('span', { class: 'jn', text: (isArr ? '[' + count + ']' : '{' + count + '}') }),
  ]));
  entries.forEach(([k, v]) => det.appendChild(jsonTree(v, String(k), false)));
  return det;
}

/* ============================== Markdown (tiny) ============================== */
function mdToHtml(src) {
  if (!src) return '';
  const lines = String(src).split('\n');
  let out = [], inCode = false, inList = false, para = [];
  const inline = s => esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*]+)\*/g, '$1<em>$2</em>')
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (m, t, u) => /^(https?:)?\/\//.test(u) && !u.startsWith('/api') ? esc(t) : '<a href="' + esc(u) + '">' + esc(t) + '</a>');
  const flushPara = () => { if (para.length) { out.push('<p>' + para.map(inline).join(' ') + '</p>'); para = []; } };
  const flushList = () => { if (inList) { out.push('</ul>'); inList = false; } };
  for (let raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (/^```/.test(line)) { flushPara(); flushList(); inCode = !inCode; out.push(inCode ? '<pre><code>' : '</code></pre>'); continue; }
    if (inCode) { out.push(esc(raw)); continue; }
    if (/^#{1,6}\s/.test(line)) { flushPara(); flushList(); const lvl = line.match(/^#+/)[0].length; out.push('<h' + lvl + '>' + inline(line.replace(/^#+\s/, '')) + '</h' + lvl + '>'); continue; }
    if (/^[-*+]\s/.test(line)) { flushPara(); if (!inList) { out.push('<ul>'); inList = true; } out.push('<li>' + inline(line.replace(/^[-*+]\s/, '')) + '</li>'); continue; }
    if (/^>\s?/.test(line)) { flushPara(); flushList(); out.push('<blockquote>' + inline(line.replace(/^>\s?/, '')) + '</blockquote>'); continue; }
    if (/^(-{3,}|\*{3,})$/.test(line)) { flushPara(); flushList(); out.push('<hr>'); continue; }
    if (line.trim() === '') { flushPara(); flushList(); continue; }
    para.push(line);
  }
  flushPara(); flushList(); if (inCode) out.push('</code></pre>');
  return out.join('\n');
}

/* ============================== DASHBOARD ============================== */
route('dashboard', async (view) => {
  view.innerHTML = '';
  view.appendChild(el('div', { class: 'page-head' }, [
    el('h1', { text: 'Dashboard' }),
    el('div', { class: 'sub', text: '发起研究流程、运行单股自治循环工程师、追踪历史运行。' }),
  ]));

  // forms row
  const forms = el('div', { class: 'grid cols-2' });
  forms.appendChild(buildRunForm());
  forms.appendChild(buildAgentForm());
  view.appendChild(forms);

  // in-flight jobs
  const jobsCard = el('div', { class: 'card', id: 'jobs-card' }, [
    el('h3', {}, ['运行中的任务 ', el('span', { class: 'hint', text: '每 3 秒轮询 /api/jobs' })]),
    el('div', { id: 'jobs-body' }, emptyBox('无运行中的任务')),
  ]);
  view.appendChild(jobsCard);

  // runs table
  const runsCard = el('div', { class: 'card' }, [
    el('h3', {}, ['历史运行 ', el('span', { class: 'hint', text: '点击行查看详情' })]),
    el('div', { id: 'runs-body' }, loading()),
  ]);
  view.appendChild(runsCard);

  await refreshRuns();
  startJobsPolling();
});

function buildRunForm() {
  const c = STATE.config || {};
  const card = el('div', { class: 'card' });
  card.appendChild(el('h3', { text: '发起研究流程 · /api/run' }));
  const start = el('input', { type: 'date', value: '2025-03-03' });
  const end = el('input', { type: 'date', value: '2025-03-28' });
  const symbols = el('input', { type: 'text', placeholder: 'AAPL,MSFT … (留空=默认池)', style: 'min-width:200px' });
  const maxF = el('input', { type: 'number', value: 6, min: 1, max: 64, style: 'min-width:80px' });
  const withSent = el('input', { type: 'checkbox', checked: c.fear_greed_enabled !== false ? 'checked' : null });
  const useLlm = el('input', { type: 'checkbox' });
  const btn = el('button', { class: 'btn', text: '启动流程' });
  const msg = el('div', { class: 'hint', style: 'margin-top:8px' });
  card.appendChild(el('div', { class: 'form-row' }, [
    field('开始', start), field('结束', end), field('Max factors', maxF), field('Symbols', symbols),
  ]));
  card.appendChild(el('div', { class: 'form-row', style: 'margin-top:10px' }, [
    el('label', { class: 'toggle' }, [withSent, '含舆情']),
    el('label', { class: 'toggle' }, [useLlm, '用 LLM']),
    btn,
  ]));
  card.appendChild(msg);
  btn.addEventListener('click', async () => {
    btn.disabled = true; msg.textContent = '提交中…';
    const payload = { start: start.value, end: end.value, max_factors: Number(maxF.value), with_sentiment: withSent.checked, use_llm: useLlm.checked };
    const syms = symbols.value.split(',').map(s => s.trim()).filter(Boolean);
    if (syms.length) payload.symbols = syms;
    try {
      const r = await apiPost('/api/run', payload);
      msg.innerHTML = '已启动：<a href="#/run/' + esc(r.run_id) + '">' + esc(r.run_id) + '</a> (job ' + esc(r.job_id) + ')';
      startJobsPolling(true);
      setTimeout(refreshRuns, 800);
    } catch (e) { msg.innerHTML = '<span style="color:var(--rewrite)">失败：' + esc(e.message) + '</span>'; }
    btn.disabled = false;
  });
  return card;
}

function buildAgentForm() {
  const card = el('div', { class: 'card' });
  const c = STATE.config || {};
  card.appendChild(el('h3', {}, ['单股自治循环工程师 · /api/agent-react', c.react_model ? el('span', { class: 'hint', text: ' model=' + c.react_model }) : null]));
  const symbol = el('input', { type: 'text', value: 'AAPL', style: 'min-width:90px' });
  const task = el('input', { type: 'text', value: '寻找入场择时 alpha', style: 'min-width:240px' });
  const start = el('input', { type: 'date', value: '2025-03-03' });
  const end = el('input', { type: 'date', value: '2025-03-28' });
  const useLlm = el('input', { type: 'checkbox' });
  const btn = el('button', { class: 'btn steel', text: '运行 ReAct 循环' });
  const msg = el('div', { class: 'hint', style: 'margin-top:8px' });
  card.appendChild(el('div', { class: 'form-row' }, [field('Symbol', symbol), field('任务', task)]));
  card.appendChild(el('div', { class: 'form-row', style: 'margin-top:10px' }, [
    field('开始', start), field('结束', end),
    el('label', { class: 'toggle' }, [useLlm, '用 LLM']), btn,
  ]));
  card.appendChild(msg);
  btn.addEventListener('click', async () => {
    btn.disabled = true; msg.textContent = '提交中…';
    try {
      const r = await apiPost('/api/agent-react', { symbol: symbol.value.trim(), task: task.value, start: start.value, end: end.value, use_llm: useLlm.checked });
      msg.innerHTML = '已启动：<a href="#/run/' + esc(r.run_id) + '">' + esc(r.run_id) + '</a> (job ' + esc(r.job_id) + ')';
      startJobsPolling(true);
      setTimeout(refreshRuns, 800);
    } catch (e) { msg.innerHTML = '<span style="color:var(--rewrite)">失败：' + esc(e.message) + '</span>'; }
    btn.disabled = false;
  });
  return card;
}
function field(label, input) { return el('div', { class: 'field' }, [el('label', { text: label }), input]); }

async function refreshRuns() {
  const body = $('#runs-body');
  if (!body) return;
  let runs;
  try { runs = await api('/api/runs'); }
  catch (e) { body.innerHTML = ''; body.appendChild(el('div', { class: 'note bad' }, '加载运行列表失败：' + esc(e.message))); return; }
  if (!runs || !runs.length) { body.innerHTML = emptyBox('暂无历史运行，先发起一次研究流程。'); return; }
  const head = ['Run ID', 'Kind', 'Range', 'Symbols', 'Factors', 'Top factor', 'RankIC', 'Trials', 'Advisor'];
  const tbl = el('table', { class: 'tbl' });
  tbl.appendChild(el('thead', {}, el('tr', {}, head.map(h => el('th', { class: /RankIC|Trials|Factors|Symbols/.test(h) ? 'num' : '', text: h })))));
  const tb = el('tbody');
  runs.sort((a, b) => String(b.created || '').localeCompare(String(a.created || '')));
  runs.forEach(r => {
    const s = r.summary || {};
    const tf = s.top_factor || {};
    const tr = el('tr', { class: 'clickable', onclick: () => navTo('#/run/' + r.run_id) }, [
      el('td', {}, el('code', { text: r.run_id })),
      el('td', {}, el('span', { class: 'pill ' + (s.kind === 'agent_react' ? 'lift' : 'steel'), text: s.kind || '—' })),
      el('td', { html: rangeStr(s.range) }),
      el('td', { class: 'num', text: s.n_symbols != null ? s.n_symbols : '—' }),
      el('td', { class: 'num', text: s.n_factors != null ? s.n_factors : '—' }),
      el('td', {}, el('code', { text: tf.factor_id || '—' })),
      el('td', { class: 'num ' + signClass(tf.rank_ic), text: tf.rank_ic != null ? fmt(tf.rank_ic) : '—' }),
      el('td', { class: 'num', text: s.n_trials_global != null ? s.n_trials_global : '—' }),
      el('td', {}, verdictPill(s.advisor_verdict, s.advisor_score)),
    ]);
    tb.appendChild(tr);
  });
  tbl.appendChild(tb);
  body.innerHTML = '';
  body.appendChild(el('div', { class: 'tbl-wrap' }, tbl));
}
function rangeStr(range) {
  if (!range) return '—';
  if (Array.isArray(range)) return esc(range[0]) + ' → ' + esc(range[1]);
  return esc(String(range));
}
function verdictPill(verdict, score) {
  if (!verdict) return el('span', { class: 'pill gray', text: '—' });
  const cls = verdict === 'pass' ? 'pass' : verdict === 'watch' ? 'watch' : verdict === 'block' || verdict === 'fail' ? 'fail' : 'gray';
  return el('span', { class: 'pill ' + cls, text: verdict + (score != null ? ' · ' + score : '') });
}

/* ----- jobs polling ----- */
function startJobsPolling(force) {
  if (STATE.jobsTimer) return;
  pollJobs();
  STATE.jobsTimer = setInterval(pollJobs, 3000);
}
async function pollJobs() {
  let jobs = [];
  try { jobs = await api('/api/jobs'); } catch (e) { jobs = STATE.jobs; }
  STATE.jobs = jobs || [];
  const active = STATE.jobs.filter(j => j.status === 'running' || j.status === 'queued' || j.status === 'pending');
  setStatusRight(active.length ? (active.length + ' 个任务运行中') : '');
  const body = $('#jobs-body');
  if (!body) { // not on dashboard; stop polling if nothing active
    if (!active.length && STATE.jobsTimer) { clearInterval(STATE.jobsTimer); STATE.jobsTimer = null; }
    return;
  }
  if (!STATE.jobs.length) { body.innerHTML = emptyBox('无运行中的任务'); }
  else {
    const tbl = el('table', { class: 'tbl' });
    tbl.appendChild(el('thead', {}, el('tr', {}, ['Job', 'Status', 'Run', 'Params', ''].map(h => el('th', { text: h })))));
    const tb = el('tbody');
    STATE.jobs.forEach(j => {
      const isActive = j.status === 'running' || j.status === 'queued' || j.status === 'pending';
      const cancelBtn = el('button', { class: 'btn sm danger', text: '取消', disabled: isActive ? null : 'disabled',
        onclick: async () => { cancelBtn.disabled = true; try { await apiPost('/api/jobs/cancel', { run_id: j.run_id }); pollJobs(); } catch (e) { cancelBtn.disabled = false; } } });
      tb.appendChild(el('tr', {}, [
        el('td', {}, el('code', { text: j.job_id })),
        el('td', {}, el('span', { class: 'pill ' + (isActive ? 'info' : j.status === 'done' || j.status === 'completed' ? 'pass' : 'gray'), text: (isActive ? '● ' : '') + (j.status || '?') })),
        el('td', {}, j.run_id ? el('a', { href: '#/run/' + j.run_id }, el('code', { text: j.run_id })) : '—'),
        el('td', {}, el('code', { class: 'hint', text: j.params ? JSON.stringify(j.params).slice(0, 80) : '—' })),
        el('td', {}, cancelBtn),
      ]));
    });
    tbl.appendChild(tb);
    body.innerHTML = ''; body.appendChild(el('div', { class: 'tbl-wrap' }, tbl));
  }
  if (!active.length && STATE.jobsTimer && !force) { clearInterval(STATE.jobsTimer); STATE.jobsTimer = null; }
}

/* ============================== RUN DETAIL ============================== */
route('run', async (view, args) => {
  const runId = args[0];
  if (!runId) { view.innerHTML = emptyBox('缺少 run id'); return; }
  let index;
  try { index = await api('/api/runs/' + encodeURIComponent(runId) + '/index'); }
  catch (e) { view.innerHTML = ''; view.appendChild(el('div', { class: 'note bad' }, '加载运行失败（' + esc(e.message) + '）。')); return; }
  STATE.artifactCache[runId] = STATE.artifactCache[runId] || {};
  const summary = index.summary || {};
  const artifacts = index.artifacts || [];

  view.innerHTML = '';
  view.appendChild(el('div', { class: 'crumb' }, [el('a', { href: '#/dashboard' }, '← Dashboard'), ' / 运行详情']));
  view.appendChild(el('div', { class: 'page-head' }, [
    el('h1', {}, el('code', { text: runId })),
    el('div', { class: 'sub', html: rangeStr(summary.range) + ' · ' + esc(summary.resolution || '') + ' · ' + esc(summary.market_id || '') }),
  ]));

  // summary metrics
  const tf = summary.top_factor || {};
  const metrics = el('div', { class: 'grid cols-4' }, [
    metricBox('Kind', summary.kind || '—'),
    metricBox('Symbols', summary.n_symbols != null ? summary.n_symbols + ' · ' + (summary.n_days || '?') + 'd' : '—'),
    metricBox('Top factor', tf.factor_id || '—', tf.rank_ic != null ? 'RankIC ' + fmt(tf.rank_ic) : ''),
    metricBox('Trials', summary.n_trials_global != null ? summary.n_trials_global : '—'),
  ]);
  view.appendChild(el('div', { class: 'card' }, [
    el('div', { style: 'display:flex;align-items:center;gap:10px;margin-bottom:12px;flex-wrap:wrap' }, [
      el('span', { class: 'hint', text: 'Advisor 裁决' }), verdictPill(summary.advisor_verdict, summary.advisor_score),
      summary.with_sentiment ? el('span', { class: 'pill steel', text: 'with sentiment' }) : null,
    ]),
    metrics,
  ]));

  // events timeline card
  const evCard = el('div', { class: 'card' }, [
    el('h3', {}, ['事件时间线 ', el('span', { class: 'hint', id: 'ev-status', text: '' })]),
    el('div', { id: 'ev-body' }, loading('加载事件…')),
  ]);
  view.appendChild(evCard);
  startEventsPolling(runId);

  // artifact tabs
  const TAB_DEFS = [
    { key: 'scorecard', label: 'Scorecard' },
    { key: 'single_factor', label: 'Single-factor' },
    { key: 'governance', label: 'Governance' },
    { key: 'portfolio', label: 'Portfolio' },
    { key: 'alpha_beta', label: 'Alpha / Beta' },
    { key: 'discovery', label: 'Discovery + Combo' },
    { key: 'dossier_report', label: 'Dossier' },
    { key: 'advisor_review', label: 'Advisor Review' },
    { key: 'fear_greed', label: 'Fear & Greed' },
    { key: '__json', label: 'Raw artifacts' },
  ].filter(t => t.key === '__json' || t.key === 'discovery' || artifacts.indexOf(t.key) >= 0 ||
    (t.key === 'discovery' && (artifacts.indexOf('discovery') >= 0 || artifacts.indexOf('factor_combo') >= 0)));

  const tabsHost = el('div');
  const artBody = el('div', { id: 'art-body' });
  const card = el('div', { class: 'card' }, [el('h3', { text: '工件视图' }), tabsHost, artBody]);
  view.appendChild(card);

  let current = TAB_DEFS[0].key;
  const renderTabs = () => { tabsHost.innerHTML = ''; tabsHost.appendChild(tabBar(TAB_DEFS, current, k => { current = k; renderTabs(); openTab(k); })); };
  const openTab = async (k) => {
    artBody.innerHTML = loading();
    try {
      if (k === '__json') return renderRawArtifacts(artBody, runId, artifacts);
      const data = await loadArtifact(runId, k);
      if (data && data.__error) { artBody.innerHTML = emptyBox(k + '：' + data.__error); return; }
      const r = ARTIFACT_RENDERERS[k];
      artBody.innerHTML = '';
      if (r) await r(artBody, data, runId);
      else artBody.appendChild(jsonTree(data, k, true));
    } catch (e) { artBody.innerHTML = ''; artBody.appendChild(el('div', { class: 'note bad' }, '渲染失败：' + esc(e.message))); }
  };
  renderTabs();
  openTab(current);
});

function metricBox(lbl, val, sub) {
  return el('div', { class: 'metric' }, [
    el('div', { class: 'lbl', text: lbl }),
    el('div', { class: 'val mono', text: String(val) }),
    sub ? el('div', { class: 'sub', text: sub }) : null,
  ]);
}

/* ----- events polling ----- */
function startEventsPolling(runId) {
  let since = 0;
  const phases = {}; // ordered phase -> [events]
  const phaseOrder = [];
  const body = () => $('#ev-body');
  const statusNode = () => $('#ev-status');
  const renderEvents = () => {
    const b = body(); if (!b) return;
    b.innerHTML = '';
    if (!phaseOrder.length) { b.innerHTML = emptyBox('暂无事件'); return; }
    phaseOrder.forEach(ph => {
      const grp = el('div', { class: 'evgroup' }, [el('div', { class: 'ph', text: ph })]);
      phases[ph].forEach(ev => {
        const metricsStr = ev.metrics ? Object.keys(ev.metrics).map(k => k + '=' + ev.metrics[k]).join(' · ') : '';
        grp.appendChild(el('div', { class: 'event' }, [
          el('div', { class: 'lvl ' + (ev.level || 'info') }),
          el('div', {}, [
            el('div', { style: 'display:flex;gap:8px;align-items:baseline;justify-content:space-between' }, [
              el('span', { class: 'et', text: ev.title || ev.kind || '事件' }),
              el('span', { class: 'ets', text: (ev.ts || '').replace('T', ' ').slice(0, 19) }),
            ]),
            ev.detail ? el('div', { class: 'ed', text: ev.detail }) : null,
            ev.thinking ? el('div', { class: 'think', text: ev.thinking }) : null,
            metricsStr ? el('div', { class: 'em', text: metricsStr }) : null,
          ]),
        ]));
      });
      b.appendChild(grp);
    });
  };
  const tick = async () => {
    let resp;
    try { resp = await api('/api/runs/' + encodeURIComponent(runId) + '/events?since=' + since); }
    catch (e) { const s = statusNode(); if (s) s.textContent = '事件流错误'; return; }
    (resp.events || []).forEach(ev => {
      since = Math.max(since, ev.seq || 0);
      const ph = ev.phase || '其它';
      if (!(ph in phases)) { phases[ph] = []; phaseOrder.push(ph); }
      phases[ph].push(ev);
    });
    renderEvents();
    const s = statusNode();
    const running = !resp.done && (resp.status === 'running' || resp.status === 'queued' || resp.status == null);
    if (s) s.innerHTML = running ? '<span class="spinner"></span> 运行中 (' + esc(resp.status || 'running') + ')' : '已完成 · status=' + esc(resp.status || 'done') + ' · ' + (resp.last_seq || since) + ' 条';
    if (!running && STATE.eventsTimer) { clearInterval(STATE.eventsTimer); STATE.eventsTimer = null; }
  };
  tick();
  STATE.eventsTimer = setInterval(tick, 2000);
}

function renderRawArtifacts(host, runId, names) {
  host.innerHTML = '';
  const sel = el('select');
  names.forEach(n => sel.appendChild(el('option', { value: n, text: n })));
  const out = el('div', { class: 'jtree', style: 'margin-top:10px' });
  const load = async () => {
    out.innerHTML = loading();
    const data = await loadArtifact(runId, sel.value);
    out.innerHTML = '';
    if (data && data.__error) out.appendChild(el('div', { class: 'note warn' }, sel.value + '：' + esc(data.__error)));
    else out.appendChild(jsonTree(data, sel.value, true));
  };
  sel.addEventListener('change', load);
  host.appendChild(el('div', { class: 'field' }, [el('label', { text: '选择工件' }), sel]));
  host.appendChild(out);
  load();
}

/* ============================== Artifact renderers ============================== */
const ARTIFACT_RENDERERS = {};

// --- Scorecard ---
ARTIFACT_RENDERERS.scorecard = (host, data) => {
  const dims = data.dimensions || [];
  const colorOf = c => (c === 'green' || c === 'yellow' || c === 'red' || c === 'gray') ? c : 'gray';
  const overall = data.overall_color || data.overall || computeOverall(dims);
  host.appendChild(el('div', { class: 'overallbar' }, [
    el('div', { class: 'dot c-' + colorOf(overall) }),
    el('div', {}, [
      el('div', { style: 'font-weight:650', text: '整体评级：' + (overall || '—') }),
      el('div', { class: 'hint', text: '代表因子 ' + (data.factor || '—') + ' · 红=任一核心维不通过 / 黄=有保留 / 绿=有核心维通过 / 灰=证据不足' }),
    ]),
  ]));
  if (!dims.length) { host.appendChild(el('div', emptyBox('无评分卡维度'))); return; }
  const grid = el('div', { class: 'scgrid' });
  dims.forEach(d => {
    const c = colorOf(d.color);
    grid.appendChild(el('div', { class: 'sccell c-' + c }, [
      el('div', { class: 'scd' }, [
        d.dimension || d.name || '维度',
        d.is_assumption ? el('span', { class: 'pill gray', style: 'margin-left:6px', text: '假设' }) : null,
        d.pit_safe === false ? el('span', { class: 'pill data_gap', style: 'margin-left:6px', text: 'PIT?' }) : null,
      ]),
      el('div', { class: 'scv', text: d.value != null ? fmt(d.value) : (c === 'gray' ? '证据不足' : '—') }),
      d.rule ? el('div', { class: 'scr', text: d.rule }) : null,
      d.caveat ? el('div', { class: 'scr', style: 'color:var(--adapt)', text: d.caveat }) : null,
    ]));
  });
  host.appendChild(grid);
};
function computeOverall(dims) {
  let hasRed = false, hasYellow = false, hasGreen = false;
  dims.forEach(d => { if (d.color === 'red' && d.pit_safe !== false && !d.is_assumption) hasRed = true; if (d.color === 'yellow') hasYellow = true; if (d.color === 'green') hasGreen = true; });
  if (hasRed) return 'red'; if (hasYellow) return 'yellow'; if (hasGreen) return 'green'; return 'gray';
}

// --- Single-factor ---
ARTIFACT_RENDERERS.single_factor = (host, data) => {
  const factors = data.factors || {};
  const ids = Object.keys(factors);
  if (!ids.length) { host.appendChild(el('div', emptyBox('无单因子结果'))); return; }
  const rows = ids.map(id => {
    const f = factors[id], o = f.overall || {}, m = f.meta || {};
    return { id, category: m.category, horizon: m.horizon_class,
      rank_ic: o.rank_ic_mean, icir: o.icir_mean, abs_ic: o.abs_ic_mean,
      net_sharpe: o.net_sharpe_top10_repr, cost: o.cost_bps, _f: f };
  });
  let sortKey = 'rank_ic', sortAsc = false;
  const tableHost = el('div');
  const heatHost = el('div', { style: 'margin-top:16px' });
  let selected = rows[0] ? rows[0].id : null;

  const cols = [
    { k: 'id', label: 'Factor', num: false }, { k: 'category', label: 'Category', num: false },
    { k: 'horizon', label: 'Horizon', num: false }, { k: 'rank_ic', label: 'RankIC', num: true },
    { k: 'icir', label: 'ICIR', num: true }, { k: 'abs_ic', label: '|IC|', num: true },
    { k: 'net_sharpe', label: 'NetSharpe', num: true }, { k: 'cost', label: 'cost(bp)', num: true },
  ];
  const renderTable = () => {
    rows.sort((a, b) => {
      let x = a[sortKey], y = b[sortKey];
      if (typeof x === 'string' || typeof y === 'string') return sortAsc ? String(x).localeCompare(String(y)) : String(y).localeCompare(String(x));
      x = x == null || !isFinite(x) ? -Infinity : x; y = y == null || !isFinite(y) ? -Infinity : y;
      return sortAsc ? x - y : y - x;
    });
    const tbl = el('table', { class: 'tbl' });
    const tr = el('tr');
    cols.forEach(c => {
      const th = el('th', { class: 'sortable' + (c.num ? ' num' : '') + (c.k === sortKey ? ' sorted' + (sortAsc ? ' asc' : '') : ''), text: c.label });
      th.addEventListener('click', () => { if (sortKey === c.k) sortAsc = !sortAsc; else { sortKey = c.k; sortAsc = false; } renderTable(); });
      tr.appendChild(th);
    });
    tbl.appendChild(el('thead', {}, tr));
    const tb = el('tbody');
    rows.forEach(r => {
      tb.appendChild(el('tr', { class: 'clickable' + (r.id === selected ? ' sel' : ''), onclick: () => { selected = r.id; renderTable(); renderHeat(); } }, [
        el('td', {}, el('code', { text: r.id })),
        el('td', { text: r.category || '—' }),
        el('td', {}, r.horizon ? el('span', { class: 'pill steel', text: r.horizon }) : '—'),
        el('td', { class: 'num ' + signClass(r.rank_ic), text: fmt(r.rank_ic) }),
        el('td', { class: 'num', text: fmt(r.icir) }),
        el('td', { class: 'num', text: fmt(r.abs_ic) }),
        el('td', { class: 'num ' + signClass(r.net_sharpe), text: fmt(r.net_sharpe) }),
        el('td', { class: 'num', text: r.cost != null ? fmt(r.cost, 1) : '—' }),
      ]));
    });
    tbl.appendChild(tb);
    tableHost.innerHTML = ''; tableHost.appendChild(el('div', { class: 'tbl-wrap' }, tbl));
  };
  const renderHeat = () => {
    heatHost.innerHTML = '';
    const f = factors[selected];
    const ict = (f && f.ic_table) || [];
    const usable = ict.filter(c => isFinite(c.rank_ic));
    heatHost.appendChild(el('h3', {}, ['IC 热力图 · ', el('code', { text: selected }), el('span', { class: 'hint', text: '  买入×卖出时点的 RankIC' })]));
    if (!usable.length) { heatHost.appendChild(el('div', emptyBox('该因子无可用 IC 网格（值为 null，研究段样本不足）。'))); return; }
    heatHost.appendChild(heatmap(usable, 'rank_ic'));
  };
  renderTable(); renderHeat();
  host.appendChild(tableHost); host.appendChild(heatHost);
};

// --- Governance ---
ARTIFACT_RENDERERS.governance = (host, data) => {
  const badge = (label, pass, extra) => el('div', { class: 'metric' }, [
    el('div', { class: 'lbl', text: label }),
    el('div', {}, el('span', { class: 'pill ' + (pass ? 'pass' : 'fail'), text: pass ? 'PASS' : 'FAIL' })),
    extra ? el('div', { class: 'sub', text: extra }) : null,
  ]);
  const hg = data.hard_gate || {};
  const noLook = data.no_lookahead || {};
  const fdr = (hg.fdr || data.fdr) || {};
  const dsr = (hg.dsr || (Array.isArray(data.dsr) ? { detail: data.dsr[0] } : data.dsr)) || {};
  const pbo = data.pbo || {};
  const fdrPass = fdr.pass != null ? fdr.pass : (fdr.detail && fdr.detail.n_significant > 0);
  const dsrPass = dsr.pass != null ? dsr.pass : (dsr.detail && dsr.detail.pass);
  host.appendChild(el('div', { class: 'grid cols-4' }, [
    badge('No look-ahead', noLook.all_pass, noLook.results ? noLook.results.length + ' 因子检查' : ''),
    badge('FDR (NW)', !!fdrPass, fdr.alpha != null ? 'alpha=' + fdr.alpha + (fdr.detail ? ' · sig=' + fdr.detail.n_significant : '') : ''),
    badge('DSR', !!dsrPass, dsr.detail ? 'dsr=' + fmt(dsr.detail.dsr) + ' / floor ' + (dsr.floor != null ? dsr.floor : '?') : ''),
    badge('PBO', pbo.pass != null ? pbo.pass : (pbo.pbo != null && pbo.pbo < 0.5), pbo.pbo != null ? 'pbo=' + fmt(pbo.pbo, 2) : ''),
  ]));
  const gated = data.gated_top_factors || [];
  host.appendChild(el('div', { style: 'margin-top:14px' }, [
    el('h3', {}, ['过硬门控因子 ', el('span', { class: 'hint', text: '(FDR-NW 通过)' })]),
    gated.length ? el('div', {}, gated.map(g => el('span', { class: 'pill pass', style: 'margin:3px', text: typeof g === 'string' ? g : (g.factor_id || JSON.stringify(g)) })))
      : el('div', { class: 'note warn' }, '0 个因子通过 FDR 硬门控（n_gated=' + (data.n_gated != null ? data.n_gated : 0) + '）。系统回退到最强 |IC| 仅供探索，标记为 research-only。'),
  ]));
  if (data.note) host.appendChild(el('div', { class: 'note', text: data.note }));
};

// --- Portfolio ---
ARTIFACT_RENDERERS.portfolio = (host, data) => {
  const comparison = data.comparison || [];
  host.appendChild(el('div', { class: 'hint', style: 'margin-bottom:10px', html: '因子 <code>' + esc(data.factor || '—') + '</code> · ' + esc(data.buy_time || '') + '→' + esc(data.sell_time || '') + ' · top ' + (data.top_quantile != null ? fmtPct(data.top_quantile, 0) : '—') + ' · dir ' + (data.direction != null ? data.direction : '—') }));
  if (comparison.length) {
    const tbl = el('table', { class: 'tbl' });
    tbl.appendChild(el('thead', {}, el('tr', {}, ['Scheme', 'Gross', 'Net flat', 'Net realized', 'Net Sharpe', 'Turnover', 'Holdings'].map((h, i) => el('th', { class: i ? 'num' : '', text: h })))));
    const tb = el('tbody');
    comparison.forEach(c => {
      tb.appendChild(el('tr', {}, [
        el('td', {}, el('span', { class: 'pill steel', text: c.scheme })),
        el('td', { class: 'num', text: fmt(c.gross_mean) }),
        el('td', { class: 'num ' + signClass(c.net_flat_mean), text: fmt(c.net_flat_mean) }),
        el('td', { class: 'num ' + signClass(c.net_realized_mean), text: fmt(c.net_realized_mean) }),
        el('td', { class: 'num ' + signClass(c.net_realized_sharpe), text: fmt(c.net_realized_sharpe, 3) }),
        el('td', { class: 'num', text: c.mean_turnover != null ? fmtPct(c.mean_turnover, 1) : '—' }),
        el('td', { class: 'num', text: c.mean_eff_holdings != null ? fmt(c.mean_eff_holdings, 2) : '—' }),
      ]));
    });
    tbl.appendChild(tb); host.appendChild(el('div', { class: 'tbl-wrap', style: 'margin-bottom:16px' }, tbl));
  }
  // cumulative return line from by_scheme.*.daily
  const by = data.by_scheme || {};
  const series = [];
  const palette = { equal: 'var(--steel)', rank: 'var(--ember)', score: 'var(--port)' };
  Object.keys(by).forEach(scheme => {
    const daily = (by[scheme].daily || []);
    if (!daily.length) return;
    let cum = 0; const pts = daily.map(d => { const r = d.net_realized != null ? d.net_realized : (d.net_flat != null ? d.net_flat : d.gross_return); cum += (isFinite(r) ? r : 0); return cum; });
    series.push({ name: scheme, color: palette[scheme] || 'var(--lift)', points: pts });
  });
  host.appendChild(el('h3', { text: '累计净收益（按方案）' }));
  if (series.length) {
    host.appendChild(lineChart(series, { height: 240 }));
    host.appendChild(el('div', { style: 'display:flex;gap:14px;margin-top:6px;flex-wrap:wrap' }, series.map(s =>
      el('span', { class: 'hint', html: '<span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:' + s.color + ';margin-right:5px"></span>' + esc(s.name) }))));
  } else host.appendChild(el('div', emptyBox('无每日序列可绘制累计收益。')));
};

// --- Alpha / Beta ---
ARTIFACT_RENDERERS.alpha_beta = (host, data) => {
  const attr = data.portfolio_attribution || {};
  if (attr.available === false) {
    host.appendChild(el('div', { class: 'note warn' }, 'Alpha/Beta 归因不可用：' + esc(attr.reason || '') + (attr.detail ? ' — ' + esc(attr.detail) : '')));
  } else {
    const items = [];
    if (attr.alpha != null) items.push({ label: 'alpha', value: attr.alpha, color: 'port' });
    if (attr.beta != null) items.push({ label: 'beta', value: attr.beta, color: 'ember', display: fmt(attr.beta, 3) });
    if (attr.alpha_t != null) items.push({ label: 'alpha t', value: attr.alpha_t, color: 'steel' });
    if (attr.r2 != null) items.push({ label: 'R²', value: attr.r2, color: 'adapt' });
    if (items.length) { host.appendChild(el('h3', { text: 'Alpha vs Beta 分解' })); host.appendChild(barRows(items)); }
    else host.appendChild(el('div', emptyBox('无 alpha/beta 数值。')));
  }
  // capacity curve
  const cap = data.capacity || {};
  if (cap.available && cap.curves && cap.curves.length) {
    host.appendChild(el('h3', { style: 'margin-top:18px', text: '容量曲线（净 Sharpe vs AUM）' }));
    const series = cap.curves.map((c, idx) => ({ name: 'impact ' + c.impact_coef, color: idx ? 'var(--ember)' : 'var(--steel)', points: c.points.map(p => p.net_sharpe) }));
    const grid = cap.aum_grid || (cap.curves[0].points || []).map(p => p.aum);
    host.appendChild(lineChart(series, { height: 200 }));
    host.appendChild(el('div', { class: 'hint', style: 'margin-top:4px', text: 'AUM 网格：' + grid.map(fmtMoney).join(' · ') }));
    (cap.capacity_limits || []).forEach(l => host.appendChild(el('div', { class: 'note', html: 'impact ' + l.impact_coef + '：容量(½Sharpe) ≈ <b>' + fmtMoney(l.capacity_aum_half_sharpe) + '</b>' + (l.censored ? ' (censored)' : '') })));
  }
  if (attr.caveat) host.appendChild(el('div', { class: 'note warn', text: attr.caveat }));
};

// --- Discovery + Factor combo ---
ARTIFACT_RENDERERS.discovery = async (host, data, runId) => {
  // data is discovery; also load factor_combo
  renderDiscovery(host, data);
  const combo = await loadArtifact(runId, 'factor_combo');
  const block = el('div', { style: 'margin-top:18px' });
  host.appendChild(block);
  if (combo && combo.__error) block.appendChild(el('div', { class: 'note warn' }, 'factor_combo：' + esc(combo.__error)));
  else renderFactorCombo(block, combo);
};
function renderDiscovery(host, data) {
  if (!data || data.__error) { host.appendChild(el('div', emptyBox('discovery 不可用'))); return; }
  host.appendChild(el('h3', {}, ['因子发现循环 ', el('span', { class: 'pill ' + (data.used_llm ? 'lift' : 'steel'), text: data.used_llm ? 'LLM' : 'offline' }), data.downgraded_to_offline ? el('span', { class: 'pill warn', style: 'margin-left:6px', text: 'downgraded' }) : null]));
  const w = data.windows || {};
  if (w.train) host.appendChild(el('div', { class: 'hint', html: 'train ' + rangeStr(w.train) + ' · val ' + rangeStr(w.val) + ' · <b style="color:var(--rewrite)">sealed ' + rangeStr(w.sealed) + '</b>（物理隔离，发现循环不可见）' }));
  const seeds = data.seeds_top || [];
  if (seeds.length) {
    host.appendChild(el('h3', { style: 'margin-top:12px', text: '种子因子（train IC）' }));
    const grid = el('div', { class: 'grid cols-3' });
    seeds.slice(0, 12).forEach(s => grid.appendChild(el('div', { class: 'metric' }, [
      el('div', { class: 'lbl', text: s.col || s.factor_id }),
      el('div', { class: 'val mono ' + signClass(s.train_ic), text: fmt(s.train_ic) }),
    ])));
    host.appendChild(grid);
  }
  const trials = data.trials || [];
  const accepted = trials.filter(t => t.accepted || t.status === 'accepted' || (t.train_ic != null && Math.abs(t.train_ic) >= (data.config && data.config.ic_threshold || 0)));
  host.appendChild(el('div', { class: 'hint', style: 'margin-top:10px', text: trials.length + ' 个候选试验 · ' + accepted.length + ' 个达到 IC 阈值 ' + (data.config ? data.config.ic_threshold : '')}));
}
function renderFactorCombo(host, data) {
  if (!data) { host.appendChild(el('div', emptyBox('factor_combo 不可用'))); return; }
  host.appendChild(el('h3', {}, ['GRPO / NSGA-II 组合搜索 ', el('span', { class: 'pill steel', text: data.method || '' })]));
  const obj = data.objectives || [];
  const labels = data.objective_labels || {};
  if (obj.length) host.appendChild(el('div', { style: 'margin:6px 0' }, obj.map(o => el('span', { class: 'pill lift', style: 'margin:2px', text: labels[o] || o }))));
  const rounds = data.rounds || [];
  if (rounds.length) {
    const lastFront = rounds.reduce((m, r) => Math.max(m, r.archive_front_size || 0), 0);
    host.appendChild(el('div', { class: 'grid cols-4', style: 'margin-top:8px' }, [
      metricBox('Rounds', (data.config && data.config.rounds_run) != null ? data.config.rounds_run : rounds.length),
      metricBox('Pool', data.pool_size != null ? data.pool_size : '—'),
      metricBox('Pareto front', lastFront),
      metricBox('Search mode', (data.config && data.config.search_mode) || '—'),
    ]));
    const fronts = rounds.map(r => r.archive_front_size || 0);
    host.appendChild(el('div', { style: 'margin-top:10px' }, [el('div', { class: 'hint', text: 'Pareto front 规模随轮次' }), sparkline(fronts, { width: 320, height: 44, color: 'var(--port)' })]));
  } else host.appendChild(el('div', emptyBox('无搜索轮次记录。')));
  const front = data.pareto_front || data.front || [];
  if (Array.isArray(front) && front.length) {
    host.appendChild(el('h3', { style: 'margin-top:14px', text: 'Pareto 前沿成员' }));
    const grid = el('div', { class: 'grid cols-2' });
    front.slice(0, 8).forEach(f => grid.appendChild(el('div', { class: 'card', style: 'margin:0' }, [
      el('code', { text: (f.combo || f.factors || f.id || '').toString() }),
      el('div', { class: 'hint', text: Object.keys(f).filter(k => typeof f[k] === 'number').map(k => k + '=' + fmt(f[k])).join(' · ') }),
    ])));
    host.appendChild(grid);
  }
}

// --- Dossier ---
ARTIFACT_RENDERERS.dossier_report = async (host, data, runId) => {
  // Prefer markdown if a sibling endpoint exists; render from json sections otherwise.
  if (typeof data === 'string') { host.appendChild(el('div', { class: 'md', html: mdToHtml(data) })); return; }
  if (data.markdown || data.md) { host.appendChild(el('div', { class: 'md', html: mdToHtml(data.markdown || data.md) })); }
  host.appendChild(el('h2', { text: data.title || '尽调报告' }));
  if (data.disclaimer) host.appendChild(el('div', { class: 'note warn', text: data.disclaimer }));
  const sections = data.sections || {};
  Object.keys(sections).forEach(key => {
    const sec = sections[key];
    const card = el('div', { class: 'card', style: 'margin-bottom:12px' });
    card.appendChild(el('h3', { text: sectionTitle(key) }));
    if (typeof sec === 'string') card.appendChild(el('div', { class: 'md', html: mdToHtml(sec) }));
    else if (sec && (sec.text || sec.body || sec.markdown)) card.appendChild(el('div', { class: 'md', html: mdToHtml(sec.text || sec.body || sec.markdown) }));
    else card.appendChild(jsonTree(sec, null, true));
    host.appendChild(card);
  });
  const cites = data.citations || data.references || [];
  if (cites.length) {
    const c = el('div', { class: 'card' }, [el('h3', { text: '引用' })]);
    const ul = el('ul', { class: 'clean' });
    cites.forEach(ci => ul.appendChild(el('li', { text: typeof ci === 'string' ? ci : (ci.ref || ci.source || JSON.stringify(ci)) })));
    c.appendChild(ul); host.appendChild(c);
  }
  if (!Object.keys(sections).length && !data.markdown) host.appendChild(jsonTree(data, 'dossier_report', true));
};
function sectionTitle(k) {
  const m = { summary: '① 摘要', evidence: '② 证据', oos_walk_forward: '样本外滚动', sealed: '⑦ 封闭段一次性核对', attribution: '归因', cost: '成本', capacity: '容量' };
  return m[k] || k;
}

// --- Advisor review ---
ARTIFACT_RENDERERS.advisor_review = (host, data) => {
  const overall = data.overall || {};
  host.appendChild(el('div', { class: 'card', style: 'margin-bottom:14px' }, [
    el('div', { style: 'display:flex;align-items:center;gap:12px;flex-wrap:wrap' }, [
      el('h3', { style: 'margin:0', text: '总体裁决' }), verdictPill(overall.verdict, overall.score),
      el('span', { class: 'hint', text: data.method || '' }),
    ]),
    overall.summary ? el('div', { style: 'margin-top:8px', text: overall.summary }) : null,
  ]));
  const blocking = overall.blocking_issues || [];
  if (blocking.length) {
    const c = el('div', { class: 'note bad' }, [el('strong', { text: '阻断项：' })]);
    const ul = el('ul', { style: 'margin:6px 0 0' });
    blocking.forEach(b => ul.appendChild(el('li', { text: typeof b === 'string' ? b : (b.title || JSON.stringify(b)) })));
    c.appendChild(ul); host.appendChild(c);
  } else host.appendChild(el('div', { class: 'note', text: '无高优先级阻断项。' }));
  (data.advisors || []).forEach(ad => {
    const card = el('div', { class: 'card', style: 'margin-bottom:12px' });
    card.appendChild(el('div', { style: 'display:flex;align-items:center;gap:10px;justify-content:space-between;flex-wrap:wrap' }, [
      el('div', {}, [el('span', { style: 'font-weight:650', text: ad.name || ad.id }), ad.role ? el('span', { class: 'hint', text: '  ' + ad.role }) : null]),
      el('div', { style: 'display:flex;gap:8px;align-items:center' }, [verdictPill(ad.verdict, ad.score)]),
    ]));
    if (ad.summary) card.appendChild(el('div', { class: 'hint', style: 'margin-top:4px', text: ad.summary }));
    const findings = ad.findings || [];
    if (findings.length) {
      const fwrap = el('div', { class: 'findings', style: 'margin-top:10px' });
      findings.forEach(f => fwrap.appendChild(el('div', { class: 'finding sev-' + (f.severity || 'low') }, [
        el('div', { style: 'display:flex;gap:8px;align-items:center' }, [el('span', { class: 'pill ' + pillClass(f.severity), text: (f.severity || 'low').toUpperCase() }), el('span', { class: 'ft', text: f.title || '' })]),
        f.detail ? el('div', { class: 'fd', text: f.detail }) : null,
        f.evidence ? el('div', { class: 'fe', text: 'evidence: ' + f.evidence }) : null,
        f.action ? el('div', { class: 'fa', text: '→ ' + f.action }) : null,
      ])));
      card.appendChild(fwrap);
    }
    host.appendChild(card);
  });
};

// --- Fear & greed (for run) ---
ARTIFACT_RENDERERS.fear_greed = (host, data) => { renderFearGreed(host, data); };

/* ============================== SENTIMENT view ============================== */
route('sentiment', async (view) => {
  view.innerHTML = '';
  view.appendChild(el('div', { class: 'page-head' }, [el('h1', { text: 'Sentiment & Fear-Greed' }), el('div', { class: 'sub', text: 'CNN 风格的 Fear & Greed 指数、分量拆解、每日轨迹与新闻摘要。' })]));

  // date range picker
  const start = el('input', { type: 'date', value: '2025-03-03' });
  const end = el('input', { type: 'date', value: '2025-03-28' });
  const btn = el('button', { class: 'btn', text: '查询' });
  view.appendChild(el('div', { class: 'card' }, [el('div', { class: 'form-row' }, [field('开始', start), field('结束', end), btn])]));

  const fgHost = el('div', { class: 'card' }, [el('h3', { text: 'Fear & Greed' }), el('div', { id: 'fg-host' }, loading())]);
  view.appendChild(fgHost);

  // news digest (from latest run if any)
  const newsHost = el('div', { class: 'card' }, [el('h3', { text: '新闻摘要' }), el('div', { id: 'news-host' }, loading())]);
  view.appendChild(newsHost);

  const loadFG = async () => {
    const host = $('#fg-host'); host.innerHTML = loading();
    try {
      const data = await api('/api/fear-greed?start=' + encodeURIComponent(start.value) + '&end=' + encodeURIComponent(end.value));
      host.innerHTML = ''; renderFearGreed(host, data);
    } catch (e) { host.innerHTML = ''; host.appendChild(el('div', { class: 'note bad' }, 'Fear&Greed 加载失败：' + esc(e.message))); }
  };
  btn.addEventListener('click', loadFG);
  loadFG();
  loadLatestNews($('#news-host'));
});

function renderFearGreed(host, data) {
  if (!data || data.__error) { host.appendChild(el('div', emptyBox('Fear&Greed 不可用'))); return; }
  const top = el('div', { class: 'grid cols-2' });
  // gauge
  const gaugeWrap = el('div', { class: 'gauge-wrap' });
  gaugeWrap.appendChild(gaugeChart(data.value, data.label));
  gaugeWrap.appendChild(el('div', { class: 'gauge-val', style: 'color:' + fgColor(data.value), text: data.value != null ? fmt(data.value, 1) : '—' }));
  gaugeWrap.appendChild(el('div', { class: 'gauge-label', style: 'color:' + fgColor(data.value), text: data.label || '' }));
  top.appendChild(el('div', {}, gaugeWrap));
  // component bars
  const comp = data.components || {};
  const compBox = el('div', {});
  compBox.appendChild(el('h3', { text: '分量拆解' }));
  Object.keys(comp).forEach(name => {
    const c = comp[name];
    const w = Math.max(0, Math.min(100, c.value || 0));
    compBox.appendChild(el('div', { class: 'barrow', style: 'grid-template-columns:150px 1fr 90px' }, [
      el('div', {}, [el('div', { style: 'font-size:12px', text: name }), c.status && c.status !== 'computed' ? el('span', { class: 'pill data_gap', text: c.status }) : null]),
      el('div', { class: 'track' }, el('div', { class: 'fill', style: 'width:' + w + '%;background:' + fgColor(c.value) })),
      el('div', { class: 'bv', text: fmt(c.value, 1) + ' ' + (c.label || '') }),
    ]));
  });
  top.appendChild(compBox);
  host.appendChild(top);

  // daily sparkline
  const daily = data.daily || [];
  if (daily.length) {
    host.appendChild(el('h3', { style: 'margin-top:16px', text: '每日轨迹' }));
    const series = [{ name: 'fg', color: 'var(--ember)', points: daily.map(d => d.value) }];
    // build a simple 0-100 line chart (not percent)
    host.appendChild(simpleLine(daily.map(d => d.value), { labels: daily.map(d => d.trade_date), height: 150, min: 0, max: 100 }));
  }
  if (data.note) host.appendChild(el('div', { class: 'note warn', text: data.note }));
}
// 0-100 line for fear/greed daily
function simpleLine(values, opts) {
  opts = opts || {};
  const W = opts.width || 700, H = opts.height || 150, pad = { l: 32, r: 10, t: 10, b: 20 };
  const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, class: 'chart' });
  const lo = opts.min != null ? opts.min : Math.min.apply(null, values);
  const hi = opts.max != null ? opts.max : Math.max.apply(null, values);
  const n = values.length;
  const x = i => pad.l + (n <= 1 ? 0 : i / (n - 1) * (W - pad.l - pad.r));
  const y = v => pad.t + (1 - (v - lo) / (hi - lo)) * (H - pad.t - pad.b);
  [0, 25, 50, 75, 100].forEach(g => {
    if (g < lo || g > hi) return;
    svg.appendChild(svgEl('line', { x1: pad.l, y1: y(g), x2: W - pad.r, y2: y(g), stroke: 'var(--line)' }));
    const t = svgEl('text', { x: pad.l - 5, y: y(g) + 3, 'text-anchor': 'end', 'font-size': 9, fill: 'var(--faint)', 'font-family': 'var(--mono)' }); t.textContent = g; svg.appendChild(t);
  });
  let d = '';
  values.forEach((v, i) => { if (!isFinite(v)) return; d += (d ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1) + ' '; });
  svg.appendChild(svgEl('path', { d: d, fill: 'none', stroke: 'var(--ember)', 'stroke-width': 2 }));
  values.forEach((v, i) => svg.appendChild(svgEl('circle', { cx: x(i), cy: y(v), r: 2, fill: fgColor(v) })));
  return svg;
}

async function loadLatestNews(host) {
  host.innerHTML = loading('查找最近运行的新闻摘要…');
  let runs = [];
  try { runs = await api('/api/runs'); } catch (e) { host.innerHTML = emptyBox('无法读取运行列表。'); return; }
  if (!runs.length) { host.innerHTML = emptyBox('暂无运行；新闻摘要随研究流程生成。'); return; }
  runs.sort((a, b) => String(b.created || '').localeCompare(String(a.created || '')));
  const runId = runs[0].run_id;
  const data = await loadArtifact(runId, 'news_digest');
  host.innerHTML = '';
  host.appendChild(el('div', { class: 'hint', html: '来自最近运行 <a href="#/run/' + esc(runId) + '">' + esc(runId) + '</a>' }));
  renderNewsDigest(host, data);
}
function renderNewsDigest(host, data) {
  if (!data || data.__error || data.available === false) { host.appendChild(el('div', emptyBox('该运行无新闻摘要。'))); return; }
  host.appendChild(el('div', { class: 'hint', html: rangeStr(data.range) + ' · ' + (data.n_news || 0) + ' 条新闻 · ' + (data.n_days || 0) + ' 天 · provider=' + esc(data.provider || '') + (data.used_llm ? '' : ' · <b>模型维重算前视已剔除</b>') }));
  const themes = data.themes || [];
  if (themes.length) {
    host.appendChild(el('h3', { style: 'margin-top:12px', text: '主题' }));
    const grid = el('div', { class: 'grid cols-2' });
    themes.forEach(t => {
      const card = el('div', { class: 'card', style: 'margin:0' });
      card.appendChild(el('div', { style: 'display:flex;justify-content:space-between;align-items:center' }, [
        el('span', { style: 'font-weight:650', text: t.theme }),
        el('span', { class: 'pill ' + (t.trend === 'heating' ? 'warn' : t.trend === 'cooling' ? 'steel' : 'gray'), text: t.trend || '' }),
      ]));
      card.appendChild(el('div', { class: 'hint', text: (t.total_news || 0) + ' 条 · 平均情绪 ' + fmt(t.avg_sentiment, 3) + ' · 最新 ' + fmt(t.latest_sentiment, 3) }));
      if (t.spark && t.spark.length) card.appendChild(sparkline(t.spark.map(s => s.sentiment), { width: 280, height: 40, color: 'var(--ember)' }));
      grid.appendChild(card);
    });
    host.appendChild(grid);
  }
  const timeline = data.timeline || [];
  if (timeline.length) {
    host.appendChild(el('h3', { style: 'margin-top:14px', text: '时间线' }));
    const ul = el('ul', { class: 'clean' });
    timeline.slice(0, 12).forEach(t => ul.appendChild(el('li', { text: (t.date || t.trade_date || '') + ' · ' + (t.summary || t.headline || t.title || JSON.stringify(t)) })));
    host.appendChild(ul);
  }
  const heads = data.top_headlines || data.headlines || [];
  if (heads.length) {
    host.appendChild(el('h3', { style: 'margin-top:14px', text: '头条' }));
    const ul = el('ul', { class: 'clean' });
    heads.slice(0, 15).forEach(h => {
      const title = typeof h === 'string' ? h : (h.title || h.headline || '');
      const sent = typeof h === 'object' && h.sentiment != null ? ' (' + fmt(h.sentiment, 2) + ')' : '';
      ul.appendChild(el('li', {}, [document.createTextNode(title + sent)]));
    });
    host.appendChild(ul);
  }
  if (data.note || data.caveat) host.appendChild(el('div', { class: 'note warn', text: data.note || data.caveat }));
}

/* ============================== SKILLS view ============================== */
route('skills', async (view) => {
  view.innerHTML = '';
  view.appendChild(el('div', { class: 'page-head' }, [el('h1', { text: 'Skills' }), el('div', { class: 'sub', text: 'Skills 作为一等公民：所有者、是否触碰封闭窗、是否计入 DSR 试验预算。' })]));
  let skills;
  try { skills = await api('/api/skills'); }
  catch (e) { view.appendChild(el('div', { class: 'note bad' }, '加载 skills 失败：' + esc(e.message))); return; }
  if (!skills || !skills.length) { view.appendChild(el('div', emptyBox('无已注册 skill。'))); return; }
  const grid = el('div', { class: 'grid cols-3' });
  skills.forEach(s => {
    const card = el('div', { class: 'card skillcard', style: 'margin:0' });
    card.appendChild(el('div', { class: 'sh' }, [
      el('span', { class: 'nm', text: s.name }),
      el('span', { class: 'pill ' + (s.kind === 'mcp' ? 'lift' : 'steel'), text: s.kind || '' }),
    ]));
    const badges = el('div', { class: 'badges' });
    if (s.owner) badges.appendChild(el('span', { class: 'pill steel', text: 'owner: ' + s.owner }));
    badges.appendChild(touchesSealedBadge(s.touches_sealed));
    badges.appendChild(el('span', { class: 'pill ' + (s.counts_dsr ? 'warn' : 'gray'), text: s.counts_dsr ? 'counts DSR' : 'no DSR' }));
    card.appendChild(badges);
    if (s.description) card.appendChild(el('div', { class: 'desc', text: s.description }));
    grid.appendChild(card);
  });
  view.appendChild(grid);
});
function touchesSealedBadge(v) {
  // never -> green (safe), controlled/amber -> amber, forbidden/true -> red
  let cls = 'green', label = 'sealed: never';
  if (v === 'controlled' || v === 'amber' || v === 'limited') { cls = 'amber'; label = 'sealed: controlled'; }
  else if (v === 'forbidden' || v === true || v === 'red') { cls = 'red'; label = 'sealed: forbidden'; }
  else if (v === 'never' || v === false || v == null) { cls = 'green'; label = 'sealed: never'; }
  else { cls = 'gray'; label = 'sealed: ' + v; }
  return el('span', { class: 'pill ' + cls, text: label });
}

/* ============================== TOOLKIT view ============================== */
route('toolkit', async (view) => {
  view.innerHTML = '';
  view.appendChild(el('div', { class: 'page-head' }, [el('h1', { text: 'Toolkit & Caliber' }), el('div', { class: 'sub', text: 'TOOL_REGISTRY、口径快照与 LLM 缓存统计。' })]));
  let tk;
  try { tk = await api('/api/toolkit'); }
  catch (e) { view.appendChild(el('div', { class: 'note bad' }, '加载 toolkit 失败：' + esc(e.message))); return; }
  const tools = tk.tools || [];
  // tool registry table
  const toolCard = el('div', { class: 'card' }, [el('h3', {}, ['TOOL_REGISTRY ', el('span', { class: 'hint', text: tools.length + ' 个工具' })])]);
  if (tools.length) {
    const tbl = el('table', { class: 'tbl' });
    tbl.appendChild(el('thead', {}, el('tr', {}, ['Tool', 'Category', 'Summary', 'Used by'].map(h => el('th', { text: h })))));
    const tb = el('tbody');
    tools.forEach(t => tb.appendChild(el('tr', {}, [
      el('td', {}, el('code', { text: t.name })),
      el('td', {}, el('span', { class: 'pill steel', text: t.category || '' })),
      el('td', { text: t.summary || '' }),
      el('td', {}, (t.used_by || []).map(u => el('span', { class: 'pill gray', style: 'margin:2px', text: u }))),
    ])));
    tbl.appendChild(tb);
    toolCard.appendChild(el('div', { class: 'tbl-wrap' }, tbl));
  } else toolCard.appendChild(el('div', emptyBox('无工具注册。')));
  view.appendChild(toolCard);

  // caliber snapshot
  const cal = tk.caliber || {};
  const calCard = el('div', { class: 'card' }, [el('h3', { text: '口径快照 (Caliber)' })]);
  if (Object.keys(cal).length) calCard.appendChild(kvList(cal));
  else calCard.appendChild(el('div', emptyBox('无口径快照。')));
  view.appendChild(calCard);

  // llm cache
  const cache = tk.llm_cache || {};
  const cacheCard = el('div', { class: 'card' }, [el('h3', { text: 'LLM 缓存统计' })]);
  if (Object.keys(cache).length) {
    const grid = el('div', { class: 'grid cols-4' });
    Object.keys(cache).forEach(k => grid.appendChild(metricBox(k, typeof cache[k] === 'object' ? JSON.stringify(cache[k]) : String(cache[k]))));
    cacheCard.appendChild(grid);
  } else cacheCard.appendChild(el('div', emptyBox('无缓存统计。')));
  view.appendChild(cacheCard);
});
function kvList(obj) {
  const dl = el('dl', { class: 'kv' });
  Object.keys(obj).forEach(k => {
    const v = obj[k];
    dl.appendChild(el('dt', { text: k }));
    dl.appendChild(el('dd', { text: v == null ? '—' : (typeof v === 'object' ? JSON.stringify(v) : String(v)) }));
  });
  return dl;
}

/* ============================== Boot ============================== */
async function boot() {
  // theme
  const saved = (function () { try { return localStorage.getItem('af-theme'); } catch (e) { return null; } })();
  if (saved) document.documentElement.setAttribute('data-theme', saved);
  $('#theme-toggle').addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', cur);
    try { localStorage.setItem('af-theme', cur); } catch (e) { /* ignore */ }
  });

  // load config + health in parallel; tolerate failures
  setStatus('连接服务…');
  const results = await Promise.allSettled([api('/api/health'), api('/api/config')]);
  STATE.health = results[0].status === 'fulfilled' ? results[0].value : null;
  STATE.config = results[1].status === 'fulfilled' ? results[1].value : null;
  renderBadges();
  if (STATE.health && STATE.health.ok) setStatus((STATE.health.service || 'alphaforge') + ' 已连接', 'ok');
  else setStatus('服务不可达（视图仍可加载）', 'bad');

  window.addEventListener('hashchange', render);
  if (!location.hash) location.hash = '#/dashboard';
  render();
  // background jobs awareness across views
  startJobsPolling();
}
boot();
