const TOKEN = location.hash.slice(1) || sessionStorage.getItem('t') || '';
try { sessionStorage.setItem('t', TOKEN); } catch {}
const $ = id => document.getElementById(id);
let tracks = [], current = null, sel = null, clips = [], seen = new Set(), stopAt = null;
let loaded = false;

const fmt = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
const url = p => `${p}${p.includes('?') ? '&' : '?'}token=${encodeURIComponent(TOKEN)}`;
const say = m => $('statusText').textContent = m;
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

async function api(path, body, method) {
  const opts = { method: method || (body ? 'POST' : 'GET'), headers: { 'X-Token': TOKEN } };
  if (body instanceof FormData) opts.body = body;
  else if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { say(d.error || `Error ${r.status}`); throw new Error(d.error); }
  return d;
}

// ---------- state polling ----------
const waiting = {};
async function refresh() {
  let s;
  try { s = await api('/api/state'); } catch { return; }
  const first = !loaded;
  if (first) { const saved = await api('/api/set'); clips = saved.clips; $('bpm').value = saved.bpm; loaded = true; }
  const changed = first || s.tracks.map(t => t.id).join() !== tracks.map(t => t.id).join();
  tracks = s.tracks;
  if (changed) { clips = clips.filter(c => byId(c.track)); drawTracks(); drawSet(); }
  const names = { beats: 'Beats', stems: 'Stems', director: 'AI director' };
  $('models').textContent = Object.entries(s.models).map(([k, m]) =>
    `${names[k]}: ${m.error ? 'problem' : m.ready ? 'ready' : m.installed ? 'not downloaded' : 'not installed'}`).join(' · ');
  $('models').title = Object.values(s.models).map(m => m.error).filter(Boolean).join('\n');
  $('heat').textContent = s.thermal == null ? '' : 'Heat: ' + ['normal', 'warm', 'hot', 'critical'][s.thermal];
  $('mode').value = s.mode;
  const active = s.jobs.find(j => j.state === 'running') || s.jobs.find(j => j.state === 'queued');
  if (active) { say(s.note || active.message); $('bar').value = active.progress; }
  for (const j of s.jobs) {
    if (['queued', 'running'].includes(j.state) || seen.has(j.id)) continue;
    seen.add(j.id);
    if (!active) { say(j.state === 'error' ? `${j.label} failed: ${j.message}` : j.message); $('bar').value = j.state === 'done' ? 1 : 0; }
    if (j.state === 'done' && waiting[j.id]) waiting[j.id](j.result);
    delete waiting[j.id];
  }
}
const byId = id => tracks.find(t => t.id === id);
async function start(path, body, then) { const d = await api(path, body); if (then) waiting[d.job] = then; refresh(); }

// ---------- import ----------
function upload(files) {
  const f = new FormData();
  [...files].forEach(x => f.append('files', x));
  if (files.length) { say('Uploading…'); start('/api/upload', f); }
}
$('files').onchange = e => { upload(e.target.files); e.target.value = ''; };
const drop = $('drop');
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', e => e.preventDefault());
drop.ondragover = () => drop.classList.add('over');
drop.ondragleave = () => drop.classList.remove('over');
drop.ondrop = e => { drop.classList.remove('over'); upload(e.dataTransfer.files); };
$('choose').onclick = async () => { const d = await api('/api/choose-folder', {}); if (d.path) $('folder').value = d.path; };
$('bpm').onchange = () => drawSet();
$('addFolder').onclick = () => start('/api/folder', { path: $('folder').value });
$('addLink').onclick = () => start('/api/link', { url: $('link').value });
$('xml').onchange = async e => {
  const f = new FormData(); f.append('library', e.target.files[0]);
  const d = await api('/api/itunes', f); e.target.value = '';
  $('playlists').replaceChildren(...d.playlists.map(p => el('option', { value: p.index }, `${p.name} (${p.count})`)));
  $('playlists').hidden = $('addPlaylist').hidden = !d.playlists.length;
  if (!d.playlists.length) say('No local, unprotected tracks found in that library');
};
$('addPlaylist').onclick = () => start('/api/itunes/import', { index: +$('playlists').value });

function drawTracks() {
  $('tracks').replaceChildren(...tracks.map(t => el('li', { className: current?.id === t.id ? 'on' : '', onclick: () => openTrack(t) },
    el('span', { className: 'name', title: t.title }, t.title),
    el('span', { className: 'dim' }, `${Math.round(t.bpm)} · ${t.camelot || '?'} · ${fmt(t.duration)}`),
    el('button', { title: 'Remove', onclick: async e => { e.stopPropagation(); await api('/api/track/' + t.id, null, 'DELETE'); if (current?.id === t.id) { current = sel = null; $('player').removeAttribute('src'); drawWave(); } refresh(); } }, '×'))));
}

// ---------- waveform ----------
function openTrack(t) {
  current = t; sel = null;
  $('trackTitle').textContent = `${t.title} — ${t.bpm} BPM, ${t.key}` + (t.engine === 'basic' ? ' (basic beat detection)' : '');
  $('player').src = url('/api/audio/' + t.id);
  $('suggest').replaceChildren(...(t.suggestions.length ? [el('span', { className: 'dim' }, 'Suggested:')] : []),
    ...t.suggestions.map(([a, b]) => el('button', { onclick: () => { sel = [a, b]; drawWave(); $('player').currentTime = a; } }, `${fmt(a)}–${fmt(b)}`)));
  drawTracks(); drawWave();
}
const canvas = $('wave');
function drawWave() {
  const w = canvas.width = canvas.clientWidth * devicePixelRatio, h = canvas.height = 130 * devicePixelRatio;
  const g = canvas.getContext('2d');
  $('sel').textContent = sel ? `Selected ${fmt(sel[0])} → ${fmt(sel[1])} (${(sel[1] - sel[0]).toFixed(1)} s)` : 'Drag across the waveform to select.';
  if (!current) return;
  const x = s => s / current.duration * w;
  if (sel) { g.fillStyle = '#4a3a14'; g.fillRect(x(sel[0]), 0, x(sel[1]) - x(sel[0]), h); }
  g.fillStyle = '#9aa0ad';
  current.peaks.forEach((p, i) => g.fillRect(i / current.peaks.length * w, h / 2 - p * h * .45, Math.max(1, w / current.peaks.length - .5), p * h * .9 + 1));
  g.fillStyle = '#ffb02e'; g.fillRect(x($('player').currentTime || 0), 0, 2, h);
}
function snap(s) {
  if (!$('snap').checked || !current.downbeats.length) return s;
  return current.downbeats.reduce((a, b) => Math.abs(b - s) < Math.abs(a - s) ? b : a);
}
let drag = null;
const at = e => { const r = canvas.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * current.duration; };
canvas.onpointerdown = e => { if (!current) return; drag = at(e); canvas.setPointerCapture(e.pointerId); };
canvas.onpointermove = e => { if (drag == null) return; const t = at(e); sel = [Math.min(drag, t), Math.max(drag, t)]; drawWave(); };
canvas.onpointerup = e => {
  if (drag == null) return;
  const t = at(e);
  if (Math.abs(t - drag) < current.duration * .005) $('player').currentTime = t;
  else sel = [snap(Math.min(drag, t)), snap(Math.max(drag, t))];
  drag = null; drawWave();
};
$('player').ontimeupdate = () => { if (stopAt != null && $('player').currentTime >= stopAt) { $('player').pause(); stopAt = null; } drawWave(); };
$('playSel').onclick = () => { if (!sel) return; $('player').currentTime = sel[0]; stopAt = sel[1]; $('player').play(); };
$('whole').onclick = () => { if (current) { sel = [0, current.duration]; drawWave(); } };
$('addPick').onclick = () => {
  if (!current || !sel || sel[1] - sel[0] < 4) return say('Select at least 4 seconds first');
  clips.push({ track: current.id, start: sel[0], end: sel[1], style: 'auto', bars: 16 }); drawSet();
};
window.onresize = drawWave;

// ---------- set ----------
const STYLES = { auto: 'Auto', blend: 'Smooth blend (bass swap)', stems: 'Vocal-safe stem blend', drums_first: 'Drums first', echo: 'Echo out', filter: 'Filter sweep', cut: 'Hard cut' };
const select = (options, value, onchange) => { const s = el('select', { onchange }, ...options.map(([v, l]) => el('option', { value: v }, l))); s.value = value; return s; };
function drawSet() {
  if (loaded) api('/api/set', { clips, bpm: $('bpm').value }).catch(() => {});
  const move = (i, d) => { const j = i + d; if (j >= 0 && j < clips.length) { [clips[i], clips[j]] = [clips[j], clips[i]]; drawSet(); } };
  $('set').replaceChildren(...clips.map((c, i) => {
    const t = byId(c.track);
    const li = el('li', {}, el('b', {}, `${i + 1}.`), el('span', { className: 'name' }, t ? t.title : '…'),
      el('span', { className: 'dim' }, `${fmt(c.start)}–${fmt(c.end)}`),
      el('button', { onclick: () => move(i, -1) }, '↑'), el('button', { onclick: () => move(i, 1) }, '↓'),
      el('button', { onclick: () => { clips.splice(i, 1); drawSet(); } }, '×'));
    if (i < clips.length - 1) li.append(el('div', { className: 'trans' }, 'then',
      select(Object.entries(STYLES), c.style, e => { c.style = e.target.value; drawSet(); }),
      select([4, 8, 16, 32].map(b => [b, b + ' bars']), c.bars, e => { c.bars = +e.target.value; drawSet(); }),
      el('button', { onclick: () => start('/api/preview', { ...payload(), index: i }, () => { const p = $('out'); p.hidden = false; p.src = url('/api/preview.wav?v=' + Date.now()); p.play().catch(() => {}); }) }, 'Preview blend')));
    return li;
  }));
  const total = clips.reduce((s, c) => s + c.end - c.start, 0);
  $('length').textContent = clips.length ? `${clips.length} picks, about ${fmt(total)}` : '';
}
const payload = () => ({ clips, bpm: +$('bpm').value || 0, format: $('format').value });
$('direct').onclick = () => start('/api/direct', { ...payload(), instruction: $('instruction').value }, r => {
  r.plan.forEach((p, i) => { if (clips[i]) Object.assign(clips[i], p); }); drawSet();
});
$('render').onclick = () => start('/api/render', payload(), r => {
  const p = $('out'); p.hidden = false; p.src = url('/api/mix/' + r.file);
  $('tracklist').textContent = `Saved in Music/DropDeck Mixes: ${r.file}\n` + r.tracklist.map(x => `${x[0]}  ${x[1]}  [${x[2]}]`).join('\n');
});
$('getModels').onclick = () => start('/api/models', {});
$('cancel').onclick = () => api('/api/cancel', {});
$('mode').onchange = e => api('/api/mode', { mode: e.target.value });
refresh(); setInterval(refresh, 1200);
