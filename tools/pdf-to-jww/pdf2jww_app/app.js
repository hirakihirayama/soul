'use strict';
// PDF→JWW 振り分け — 画面。要素の形・区分・置き先はサーバ(pdf2jww_app.py)が持ち、ここは選ぶ操作と描画だけ。
// 操作は「区分 / 矩形 / 個別の番号」でサーバへ送る。サーバは個別の番号を形の座標に直して 振り分け.json に残す。

const TOKEN = new URLSearchParams(location.search).get('t') || '';
const KEYS = '1234567890qwertyuiopasdfghjklzxcvbnm';
// グループの色: 系列色とその淡色。赤は「未分類」(グループ別表示)に取っておく
const GROUP_COLORS = ['#106DB1', '#0B9455', '#4689CD', '#6B7480', '#0B5FA5', '#6BBF95', '#7FB2DE', '#A9B1BA'];
const C_UN = '#1C1E21', C_DONE = '#B5BDC6', C_SEL = '#D95A5F', C_UN_G = '#D95A5F';
const FONT = '"Noto Sans JP","Yu Gothic","Hiragino Kaku Gothic ProN",Meiryo,sans-serif';
const CELL = 2.0;
const $ = id => document.getElementById(id);

let D, G, N, T, SRC, BB, W, H;
let grid = new Map();
let view = { s: 1, vx: 0, vy: 0 };
let cv, ctx, dpr = 1, cw = 0, ch = 0;
let under = null;
let paths = [], texts = [];
let sel = new Set(), selMode = null, selCat = null, selRect = null, selRectCat = null, selPath = null;
let activeCat = -1;
let catUn = [], catTotal = [], catMembers = [];
let keyToTarget = {}, targetKey = {}, groupColor = {};
let busy = false, drawPending = false;
let drag = null, spaceDown = false, spaceUsed = false, hoverXY = null;

// ------------------------------------------------------------------ 通信
async function api(path, body) {
  const opt = body === undefined ? { headers: { 'X-Token': TOKEN } }
    : { method: 'POST', headers: { 'X-Token': TOKEN, 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

function toast(msg, err) {
  const t = $('toast');
  t.textContent = msg; t.hidden = false; t.classList.toggle('err', !!err);
  clearTimeout(toast._h); toast._h = setTimeout(() => { t.hidden = true; }, err ? 9000 : 6000);
}

// ------------------------------------------------------------------ 幾何
function textCorners(g) {           // [3,x1,y1,角度,sx,sy,字送り,文字列,幅]
  const th = g[3] * Math.PI / 180, c = Math.cos(th), s = Math.sin(th), w = g[8], h = g[5];
  return [[0, 0], [w, 0], [w, h], [0, h]].map(([u, v]) => [g[1] + u * c - v * s, g[2] + u * s + v * c]);
}

function arcEnds(g) {
  const [, cx, cy, r, a0, sw] = g;
  return [[cx + r * Math.cos(a0), cy + r * Math.sin(a0)], [cx + r * Math.cos(a0 + sw), cy + r * Math.sin(a0 + sw)]];
}

function isFull(g) { return Math.abs(g[5]) >= 2 * Math.PI - 1e-6; }

function computeBB() {
  BB = new Float64Array(N * 4);
  for (let j = 0; j < N; j++) {
    const g = G[j]; let x0, y0, x1, y1;
    if (g[0] === 0) { x0 = Math.min(g[1], g[3]); x1 = Math.max(g[1], g[3]); y0 = Math.min(g[2], g[4]); y1 = Math.max(g[2], g[4]); }
    else if (g[0] === 1) {
      const [, cx, cy, r, a0, sw] = g;
      if (isFull(g)) { x0 = cx - r; x1 = cx + r; y0 = cy - r; y1 = cy + r; }
      else {
        const pts = arcEnds(g);
        const lo = Math.min(a0, a0 + sw), hi = Math.max(a0, a0 + sw);
        for (let q = Math.ceil(lo / (Math.PI / 2)); q * Math.PI / 2 <= hi; q++) pts.push([cx + r * Math.cos(q * Math.PI / 2), cy + r * Math.sin(q * Math.PI / 2)]);
        x0 = Math.min(...pts.map(p => p[0])); x1 = Math.max(...pts.map(p => p[0]));
        y0 = Math.min(...pts.map(p => p[1])); y1 = Math.max(...pts.map(p => p[1]));
      }
    } else if (g[0] === 2) { x0 = x1 = g[1]; y0 = y1 = g[2]; }
    else {
      const cs = textCorners(g);
      x0 = Math.min(...cs.map(p => p[0])); x1 = Math.max(...cs.map(p => p[0]));
      y0 = Math.min(...cs.map(p => p[1])); y1 = Math.max(...cs.map(p => p[1]));
    }
    BB[j * 4] = x0; BB[j * 4 + 1] = y0; BB[j * 4 + 2] = x1; BB[j * 4 + 3] = y1;
  }
}

const cellKey = (gx, gy) => (gx + 50000) * 100000 + (gy + 50000);
function buildGrid() {
  grid = new Map();
  for (let j = 0; j < N; j++) {
    const ax = Math.floor(BB[j * 4] / CELL), bx = Math.floor(BB[j * 4 + 2] / CELL);
    const ay = Math.floor(BB[j * 4 + 1] / CELL), by = Math.floor(BB[j * 4 + 3] / CELL);
    for (let gx = ax; gx <= bx; gx++) for (let gy = ay; gy <= by; gy++) {
      const k = cellKey(gx, gy); let a = grid.get(k); if (!a) { a = []; grid.set(k, a); } a.push(j);
    }
  }
}

function query(x0, y0, x1, y1) {
  const out = new Set();
  for (let gx = Math.floor(x0 / CELL); gx <= Math.floor(x1 / CELL); gx++)
    for (let gy = Math.floor(y0 / CELL); gy <= Math.floor(y1 / CELL); gy++) {
      const a = grid.get(cellKey(gx, gy)); if (a) for (const j of a) out.add(j);
    }
  return out;
}

function segDist(px, py, x1, y1, x2, y2) {
  const dx = x2 - x1, dy = y2 - y1, L2 = dx * dx + dy * dy;
  const t = L2 < 1e-18 ? 0 : Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / L2));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

function dist(j, px, py) {
  const g = G[j];
  if (g[0] === 0) return segDist(px, py, g[1], g[2], g[3], g[4]);
  if (g[0] === 1) {
    const [, cx, cy, r, a0, sw] = g, d = Math.hypot(px - cx, py - cy);
    if (isFull(g)) return Math.abs(d - r);
    const a = Math.atan2(py - cy, px - cx);
    const t = sw >= 0 ? ((a - a0) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) : ((a0 - a) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI);
    if (t <= Math.abs(sw)) return Math.abs(d - r);
    return Math.min(...arcEnds(g).map(q => Math.hypot(px - q[0], py - q[1])));
  }
  if (g[0] === 2) return Math.hypot(px - g[1], py - g[2]);
  const x0 = BB[j * 4], y0 = BB[j * 4 + 1], x1 = BB[j * 4 + 2], y1 = BB[j * 4 + 3];
  return Math.hypot(Math.max(x0 - px, 0, px - x1), Math.max(y0 - py, 0, py - y1));
}

function pickAt(mx, my) {
  const tol = 6 / view.s;
  let best = -1, bd = tol;
  for (const j of query(mx - tol, my - tol, mx + tol, my + tol)) {
    const d = dist(j, mx, my);
    if (d < bd || (d === bd && best >= 0 && G[j][0] !== 3)) { best = j; bd = d; }
  }
  return best;
}

// ------------------------------------------------------------------ 座標
const toModel = (X, Y) => [view.vx + (X - cw / 2) / view.s, view.vy - (Y - ch / 2) / view.s];
const toScreen = (x, y) => [cw / 2 + (x - view.vx) * view.s, ch / 2 - (y - view.vy) * view.s];
function setModel() { ctx.setTransform(dpr * view.s, 0, 0, -dpr * view.s, dpr * (cw / 2 - view.vx * view.s), dpr * (ch / 2 + view.vy * view.s)); }

function resize() {
  const r = $('center').getBoundingClientRect();
  dpr = window.devicePixelRatio || 1; cw = r.width; ch = r.height;
  cv.width = Math.round(cw * dpr); cv.height = Math.round(ch * dpr);
  draw();
}

function fit() { view.s = Math.min(cw / W, ch / H) * 0.96; view.vx = 0; view.vy = 0; draw(); }

function zoomAt(X, Y, f) {          // 画面の点 (X, Y) を動かさずに拡大縮小
  const [mx, my] = toModel(X, Y);
  view.s = Math.max(0.5, Math.min(2000, view.s * f));
  view.vx = mx - (X - cw / 2) / view.s; view.vy = my + (Y - ch / 2) / view.s;
  scheduleDraw();
}

function panBy(fx, fy) { view.vx += fx * cw / view.s; view.vy += fy * ch / view.s; scheduleDraw(); }

// ------------------------------------------------------------------ 描画
function colorOf(j) {
  const t = T[j];
  if ($('mode').value === 'group') return t < 0 ? C_UN_G : groupColor[D.profile.targets[t].g];
  return t < 0 ? C_UN : C_DONE;
}

function addGeom(p, j) {
  const g = G[j];
  if (g[0] === 0) { p.moveTo(g[1], g[2]); p.lineTo(g[3], g[4]); }
  else if (g[0] === 1) {
    const [, cx, cy, r, a0, sw] = g;
    p.moveTo(cx + r * Math.cos(a0), cy + r * Math.sin(a0));
    p.arc(cx, cy, r, a0, a0 + sw, sw < 0);
  } else if (g[0] === 2) { p.moveTo(g[1] + 0.12, g[2]); p.arc(g[1], g[2], 0.12, 0, 2 * Math.PI); }
}

function buildPaths() {
  const by = new Map();
  texts = [];
  for (let j = 0; j < N; j++) {
    if (G[j][0] === 3) { texts.push(j); continue; }
    const c = colorOf(j);
    let p = by.get(c); if (!p) { p = new Path2D(); by.set(c, p); }
    addGeom(p, j);
  }
  // 済み(淡い色)を先に、未分類を後に描く
  paths = [...by.entries()].sort((a, b) => (a[0] === C_DONE ? -1 : 0) - (b[0] === C_DONE ? -1 : 0));
}

function buildSelPath() {
  selPath = new Path2D();
  for (const j of sel) if (G[j][0] !== 3) addGeom(selPath, j);
}

function scheduleDraw() { if (!drawPending) { drawPending = true; requestAnimationFrame(() => { drawPending = false; draw(); }); } }

function drawText(j, color) {
  const g = G[j];
  const [X, Y] = toScreen(g[1], g[2]);
  const px = g[5] * view.s;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (px < 5) {                       // 小さいときは字の枠だけ
    const cs = textCorners(g).map(p => toScreen(p[0], p[1]));
    ctx.strokeStyle = color; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(...cs[0]); for (const q of cs.slice(1)) ctx.lineTo(...q); ctx.closePath(); ctx.stroke();
    return;
  }
  ctx.save();
  ctx.translate(X, Y); ctx.rotate(-g[3] * Math.PI / 180);
  ctx.font = `${px}px ${FONT}`;
  const m = ctx.measureText(g[7]).width;
  if (m > 0) ctx.scale(g[8] * view.s / m, 1);
  ctx.fillStyle = color; ctx.textBaseline = 'bottom';
  ctx.fillText(g[7], 0, 0);
  ctx.restore();
}

function draw() {
  if (!ctx || !G) return;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = '#FFFFFF'; ctx.fillRect(0, 0, cv.width, cv.height);
  if ($('showPdf').checked && under) {
    const [x0, y0] = toScreen(-W / 2, H / 2);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 0.28; ctx.drawImage(under, x0, y0, W * view.s, H * view.s); ctx.globalAlpha = 1;
  }
  const dim = sel.size > 0;
  setModel();
  ctx.lineWidth = 1 / view.s;
  for (const [c, p] of paths) { ctx.globalAlpha = dim ? 0.35 : 1; ctx.strokeStyle = c; ctx.stroke(p); }
  ctx.globalAlpha = dim ? 0.35 : 1;
  for (const j of texts) drawText(j, colorOf(j));
  ctx.globalAlpha = 1;
  if (selPath) {
    setModel(); ctx.lineWidth = 2.2 / view.s; ctx.strokeStyle = C_SEL; ctx.stroke(selPath);
    for (const j of sel) if (G[j][0] === 3) drawText(j, C_SEL);
  }
  if (drag && drag.kind === 'rect' && drag.moved) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.strokeStyle = '#106DB1'; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
    ctx.strokeRect(Math.min(drag.x0, drag.x1), Math.min(drag.y0, drag.y1), Math.abs(drag.x1 - drag.x0), Math.abs(drag.y1 - drag.y0));
    ctx.setLineDash([]);
  }
}

// ------------------------------------------------------------------ 状態・一覧
function setState(st) {
  T = st.t; SRC = st.s;
  catUn = new Array(D.cats.length).fill(0);
  for (let j = 0; j < N; j++) if (T[j] < 0) catUn[D.cat[j]]++;
  const tc = new Array(D.profile.targets.length).fill(0); let un = 0;
  for (let j = 0; j < N; j++) { if (T[j] < 0) un++; else tc[T[j]]++; }
  for (const b of document.querySelectorAll('#targets button[data-ti]')) b.querySelector('.n').textContent = tc[+b.dataset.ti].toLocaleString();
  const done = N - un;
  $('bar').style.width = (100 * done / N).toFixed(1) + '%';
  $('counts').textContent = `未分類 ${un.toLocaleString()} / ${N.toLocaleString()} 要素(${(100 * done / N).toFixed(1)}% 済み)・操作 ${st.nops}`;
  $('btnUndo').disabled = !st.nops; $('btnRedo').disabled = !st.nredo;
  buildPaths(); renderCats(); updateSelInfo(); draw();
}

function catSection(name) {
  if (name.startsWith('機械: ')) return 2;
  if (name.includes('(隣の線に従う)')) return 1;
  return 0;
}

function renderCats() {
  const ul = $('cats'); ul.innerHTML = '';
  const hide = $('hideDone').checked;
  const heads = ['判断が要るもの', 'かけら・小さな点(隣の線に従う)', '機械で置いたもの(見直し用)'];
  let last = -1;
  D.cats.forEach((name, i) => {
    if (hide && catUn[i] === 0) return;
    const sec = catSection(name);
    if (sec !== last) { const h = document.createElement('li'); h.className = 'sep'; h.textContent = heads[sec]; ul.appendChild(h); last = sec; }
    const li = document.createElement('li');
    li.dataset.ci = i;
    if (i === activeCat) li.classList.add('active');
    if (catUn[i] === 0) li.classList.add('done');
    li.innerHTML = `<span class="nm"></span><span class="ct"><b>${catUn[i].toLocaleString()}</b> / ${catTotal[i].toLocaleString()}</span>`;
    li.querySelector('.nm').textContent = name;
    li.title = '押すとこの区分をまとめて選ぶ(未分類 / 全数)';
    li.onclick = () => selectCat(i, true);
    ul.appendChild(li);
  });
}

function setupTargets() {
  const box = $('targets'); box.innerHTML = '';
  const roles = D.profile.roles;
  const gs = [...new Set(D.profile.targets.map(t => t.g))];
  gs.forEach((g, i) => { groupColor[g] = GROUP_COLORS[i % GROUP_COLORS.length]; });
  let ki = 0, lastG = -1;
  D.profile.targets.forEach((t, ti) => {
    if (t.key === roles['確認用']) return;          // 元の字の輪郭の置き場は選ばせない
    if (t.g !== lastG) {
      const h = document.createElement('div'); h.className = 'grp';
      h.innerHTML = `<span class="sw" style="background:${groupColor[t.g]}"></span><span></span>`;
      h.lastChild.textContent = `${t.g.toString(16).toUpperCase()} ${t.group}`;
      box.appendChild(h); lastG = t.g;
    }
    const k = ki < KEYS.length ? KEYS[ki++] : '';
    if (k) { keyToTarget[k] = t.key; targetKey[t.key] = k; }
    const b = document.createElement('button');
    b.dataset.ti = ti; b.title = `${t.key} ${t.group} / ${t.name}`;
    b.innerHTML = `<span class="k">${k}</span><span class="nm"></span><span class="n">0</span>`;
    b.querySelector('.nm').textContent = `${t.l.toString(16).toUpperCase()} ${t.name}`;
    b.onclick = () => assign(t.key);
    box.appendChild(b);
  });
}

function tname(ti) { if (ti < 0) return '未分類'; const t = D.profile.targets[ti]; return `${t.key} ${t.group}/${t.name}`; }
const SRC_N = ['未分類', '機械', '人', 'かけら(隣の線に従う)'];

function updateSelInfo() {
  const el = $('selinfo');
  if (!sel.size) { el.textContent = 'なし'; return; }
  let un = 0; for (const j of sel) if (T[j] < 0) un++;
  const how = selMode === 'cat' ? `区分「${selCat}」` : selMode === 'rect' ? '矩形の中' : '個別に選んだもの';
  el.textContent = `${how}: ${sel.size.toLocaleString()} 要素(うち未分類 ${un.toLocaleString()})`;
}

// ------------------------------------------------------------------ 選ぶ
function setSel(set, mode, extra = {}) {
  sel = set; selMode = set.size ? mode : null;
  selCat = extra.cat ?? null; selRect = extra.rect ?? null; selRectCat = extra.rectCat ?? null;
  buildSelPath(); updateSelInfo(); draw();
}

function combine(set, e) {
  if (e.shiftKey) { const s = new Set(sel); for (const j of set) s.add(j); setSel(s, 'idx'); return true; }
  if (e.altKey || e.ctrlKey || e.metaKey) { const s = new Set(sel); for (const j of set) s.delete(j); setSel(s, 'idx'); return true; }   // Windows は Alt でメニューが開くことがあるので Ctrl でも外せる
  return false;
}

function selectCat(i, fromList) {
  activeCat = i;
  setSel(new Set(catMembers[i]), 'cat', { cat: D.cats[i] });
  renderCats();
  if (fromList) {
    const li = document.querySelector(`#cats li[data-ci="${i}"]`);
    if (li) li.scrollIntoView({ block: 'nearest' });
  }
}

function clearSel() { activeCat = -1; setSel(new Set(), null); renderCats(); }

function nextCat() {
  const order = D.cats.map((_, i) => i);
  const start = activeCat >= 0 ? order.indexOf(activeCat) + 1 : 0;
  for (let k = 0; k < order.length; k++) {
    const i = order[(start + k) % order.length];
    if (catUn[i] > 0 && catSection(D.cats[i]) === 0) { selectCat(i, true); return; }
  }
  toast('判断が要る区分の未分類はもうありません');
  clearSel();
}

function similar() {
  if (!sel.size) return;
  const cs = new Set(); for (const j of sel) cs.add(D.cat[j]);
  if (cs.size === 1) { selectCat([...cs][0], true); return; }
  const s = new Set(); for (const c of cs) for (const j of catMembers[c]) s.add(j);
  activeCat = -1; setSel(s, 'idx'); renderCats();
}

// ------------------------------------------------------------------ 当てる
async function assign(key) {
  if (busy) return;
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  if (!sel.size) { toast('先に区分を押すか、図面で選んでください'); return; }
  let s;
  if (selMode === 'cat') s = { cat: selCat };
  else if (selMode === 'rect') s = selRectCat ? { rect: selRect, cat: selRectCat } : { rect: selRect };
  else s = { idx: [...sel] };
  const only = selMode !== 'idx' && $('onlyUn').checked && key !== '';   // 個別に選んだもの・未分類に戻すときは絞らない
  const ti = key ? D.profile.targets.findIndex(t => t.key === key) : -1;
  const label = `${selMode === 'cat' ? '区分「' + selCat + '」' : selMode === 'rect' ? '矩形' : '個別 ' + sel.size + '要素'} → ${tname(ti)}`;
  busy = true;
  try {
    const st = await api('/api/op', { sel: s, to: key, only_unassigned: only, label });
    const wasCat = selMode === 'cat';
    setState(st);
    if (wasCat && $('autoNext').checked) nextCat(); else clearSel();
    toast(label);
  } catch (e) { toast('当てられませんでした: ' + e.message, true); }
  finally { busy = false; }
}

async function undo() { if (busy) return; busy = true; try { setState(await api('/api/undo', {})); } catch (e) { toast(e.message, true); } finally { busy = false; } }
async function redo() { if (busy) return; busy = true; try { setState(await api('/api/redo', {})); } catch (e) { toast(e.message, true); } finally { busy = false; } }

async function exportJww() {
  if (busy) return; busy = true;
  $('btnExport').disabled = true; $('btnExport').textContent = '書き出し中…';
  try {
    const r = await api('/api/export', {});
    const lines = Object.entries(r['置き先別']).map(([k, v]) => `  ${k}: ${v.toLocaleString()}`).join('\n');
    toast(`書き出しました\n${r.path}\n未分類 ${r['未分類'].toLocaleString()} 要素\n${lines}`);
  } catch (e) { toast('書き出せませんでした: ' + e.message, true); }
  finally { busy = false; $('btnExport').disabled = false; $('btnExport').textContent = 'JWW に書き出す'; }
}

// ------------------------------------------------------------------ 入力
function hud(j) {
  if (j < 0) { $('hud').textContent = ''; return; }
  const g = G[j], kind = ['線', '円弧', '点', '文字'][g[0]];
  const rule = D.rule[j] >= 0 ? `・規則: ${D.rules[D.rule[j]]}` : '';
  const txt = g[0] === 3 ? `「${g[7]}」` : '';
  $('hud').textContent = `${kind}${txt} ・区分: ${D.cats[D.cat[j]]} ・置き先: ${tname(T[j])}(${SRC_N[SRC[j]]})${rule}`;
}

function bind() {
  new ResizeObserver(resize).observe($('center'));
  cv.addEventListener('contextmenu', e => e.preventDefault());
  cv.addEventListener('wheel', e => {
    e.preventDefault();
    // Mac のピンチは ctrlKey 付きの wheel として届く → 常に拡大縮小。2本指スクロール・ホイールは設定に従う
    if (e.ctrlKey || $('wheel').value === 'zoom') {
      zoomAt(e.offsetX, e.offsetY, Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)));
    } else {
      view.vx += e.deltaX / view.s; view.vy -= e.deltaY / view.s; scheduleDraw();
    }
  }, { passive: false });
  cv.addEventListener('mousedown', e => {
    if (e.button === 2 || e.button === 1 || spaceDown) {
      drag = { kind: 'pan', x: e.clientX, y: e.clientY, vx: view.vx, vy: view.vy }; spaceUsed = true; e.preventDefault(); return;
    }
    if (e.button === 0) drag = { kind: 'rect', x0: e.offsetX, y0: e.offsetY, x1: e.offsetX, y1: e.offsetY, moved: false };
  });
  window.addEventListener('mousemove', e => {
    if (drag && drag.kind === 'pan') {
      view.vx = drag.vx - (e.clientX - drag.x) / view.s; view.vy = drag.vy + (e.clientY - drag.y) / view.s; scheduleDraw(); return;
    }
    if (drag && drag.kind === 'rect') {
      const r = cv.getBoundingClientRect();
      drag.x1 = e.clientX - r.left; drag.y1 = e.clientY - r.top;
      if (Math.abs(drag.x1 - drag.x0) + Math.abs(drag.y1 - drag.y0) > 4) drag.moved = true;
      scheduleDraw(); return;
    }
    if (e.target === cv) {
      hoverXY = [e.offsetX, e.offsetY];
      if (!hud._p) { hud._p = true; requestAnimationFrame(() => { hud._p = false; if (hoverXY) hud(pickAt(...toModel(...hoverXY))); }); }
    }
  });
  window.addEventListener('mouseup', e => {
    if (!drag) return;
    const d = drag; drag = null;
    if (d.kind !== 'rect') return;
    if (!d.moved) {                                     // クリック: 1要素
      const j = pickAt(...toModel(d.x0, d.y0));
      const set = new Set(j >= 0 ? [j] : []);
      if (!combine(set, e)) { activeCat = -1; setSel(set, 'idx'); renderCats(); }
      return;
    }
    const [ax, ay] = toModel(Math.min(d.x0, d.x1), Math.max(d.y0, d.y1));
    const [bx, by] = toModel(Math.max(d.x0, d.x1), Math.min(d.y0, d.y1));
    const inCat = $('rectInCat').checked && activeCat >= 0 ? activeCat : -1;
    const set = new Set();
    for (const j of query(ax, ay, bx, by)) {
      if (BB[j * 4] >= ax && BB[j * 4 + 1] >= ay && BB[j * 4 + 2] <= bx && BB[j * 4 + 3] <= by && (inCat < 0 || D.cat[j] === inCat)) set.add(j);
    }
    if (!combine(set, e)) {
      const rc = inCat >= 0 ? D.cats[inCat] : null;
      if (inCat < 0) activeCat = -1;
      setSel(set, 'rect', { rect: [ax, ay, bx, by], rectCat: rc }); renderCats();
    }
  });
  cv.addEventListener('dblclick', e => {                // ダブルクリック: つながったまとまり
    const j = pickAt(...toModel(e.offsetX, e.offsetY));
    if (j < 0) return;
    const c = D.comp[j];
    const set = new Set(c >= 0 ? compMembers.get(c) : [j]);
    if (!combine(set, e)) { activeCat = -1; setSel(set, 'idx'); renderCats(); }
  });
  cv.addEventListener('mouseleave', () => { hoverXY = null; $('hud').textContent = ''; });

  window.addEventListener('keydown', e => {
    if ((e.target.tagName === 'SELECT' || e.target.tagName === 'TEXTAREA' || (e.target.tagName === 'INPUT' && e.target.type !== 'checkbox')) && e.key !== 'Escape') return;
    if (e.target.blur && e.target !== document.body) e.target.blur();   // チェックボックス・ボタンにフォーカスが残るとキーが横取りされる
    const k = e.key;
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'y') { e.preventDefault(); redo(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (k === ' ') { e.preventDefault(); if (!spaceDown) { spaceDown = true; spaceUsed = false; cv.classList.add('pan'); } return; }
    if (k === 'Escape') { $('help').hidden = true; clearSel(); }
    else if (k === 'Tab') { e.preventDefault(); similar(); }
    else if (k === 'Backspace' || k === 'Delete') { e.preventDefault(); assign(''); }
    else if (k === 'Home') fit();
    else if (k.startsWith('Arrow')) {       // 矢印キーで上下左右へ(Shift で大きく)
      e.preventDefault();
      const m = e.shiftKey ? 0.5 : 0.15;
      panBy(k === 'ArrowLeft' ? -m : k === 'ArrowRight' ? m : 0, k === 'ArrowUp' ? m : k === 'ArrowDown' ? -m : 0);
    }
    else if (k === '+' || k === '=' || k === ';') zoomAt(cw / 2, ch / 2, 1.25);
    else if (k === '-') zoomAt(cw / 2, ch / 2, 0.8);
    else if (keyToTarget[k.toLowerCase()]) { e.preventDefault(); assign(keyToTarget[k.toLowerCase()]); }
  });
  window.addEventListener('keyup', e => {
    if (e.key === ' ') { spaceDown = false; cv.classList.remove('pan'); if (!spaceUsed) nextCat(); }
  });

  $('hideDone').onchange = renderCats;
  $('showPdf').onchange = draw;
  $('mode').onchange = () => { buildPaths(); draw(); };
  $('btnUndo').onclick = undo; $('btnRedo').onclick = redo;
  $('btnExport').onclick = exportJww;
  $('btnUn').onclick = () => assign('');
  $('btnSimilar').onclick = similar;
  $('btnClear').onclick = clearSel;
  $('btnHelp').onclick = () => { $('help').hidden = false; };
  $('btnFit').onclick = fit;
  // 2本指・ホイールの既定: Mac は移動(トラックパッド)、それ以外は拡大縮小(マウスのホイール)。選んだものはこの端末に覚える
  let wm = null;
  try { wm = localStorage.getItem('pdf2jww.wheel'); } catch (e) { /* 使えない環境では覚えない */ }
  $('wheel').value = wm || (/Mac/.test(navigator.platform) ? 'pan' : 'zoom');
  $('wheel').onchange = () => { try { localStorage.setItem('pdf2jww.wheel', $('wheel').value); } catch (e) { /* 同上 */ } };
  $('btnHelpClose').onclick = () => { $('help').hidden = true; };
}

let compMembers = new Map();

async function init() {
  cv = $('cv'); ctx = cv.getContext('2d');
  try {
    D = await api('/api/init');
  } catch (e) { $('loading').textContent = '読み込めませんでした: ' + e.message; return; }
  G = D.geo; N = G.length; [W, H] = D.paper;
  $('docname').textContent = `${D.pdf} ${D.page}頁`;
  $('profname').textContent = `対応表: ${D.profile.name}`;
  $('profname').title = D.profile.state || '';
  $('who').textContent = `操作する人: ${D.who}`;
  computeBB(); buildGrid();
  catTotal = new Array(D.cats.length).fill(0);
  catMembers = D.cats.map(() => []);
  for (let j = 0; j < N; j++) { catTotal[D.cat[j]]++; catMembers[D.cat[j]].push(j); }
  for (let j = 0; j < N; j++) { const c = D.comp[j]; if (c >= 0) { let a = compMembers.get(c); if (!a) { a = []; compMembers.set(c, a); } a.push(j); } }
  setupTargets();
  bind();
  resize(); fit();
  setState(D.state);
  $('loading').remove();
  under = new Image();
  under.onload = draw;
  under.src = '/api/underlay?t=' + encodeURIComponent(TOKEN);
}

init();
