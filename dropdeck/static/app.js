const TOKEN = location.hash.slice(1) || sessionStorage.getItem('t') || '';
try { sessionStorage.setItem('t', TOKEN); } catch {}
const $ = id => document.getElementById(id);
let tracks = [], current = null, sel = null, clips = [], seen = new Set(), stopAt = null;
let loaded = false, crates = [], crate = 0, plan = {}, rev = 0, lists = [], listId = 0;
const ticked = new Set();
const STYLES = { auto: 'Auto', blend: 'Smooth Blend', long: 'Long Blend', club: 'Club Blend', radio: 'Radio Mix', megamix: 'Megamix Mode', echo: 'Echo Out', filter: 'Filter Sweep', cut: 'Quick Cut', drums_first: 'Drum Mix', lift: 'Energy Lift', stems: 'Vocal-safe (stems)' };
const BARS = { blend: 16, long: 32, club: 16, radio: 4, megamix: 8, echo: 4, filter: 8, cut: 4, drums_first: 16, lift: 8, stems: 16, auto: 16 };
const COLORS = { intro: '#4f8cff', verse: '#8bc34a', chorus: '#ff5c8a', breakdown: '#9c6bff', instrumental: '#26c6da', drums: '#ff9800', outro: '#78909c', peak: '#ff5c8a', section: '#666f80' };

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
  try { s = await api('/api/state?rev=' + rev); } catch { return; }
  const first = !loaded;
  if (first) { const saved = await api('/api/set'); clips = saved.clips; $('bpm').value = saved.bpm; loaded = true; }
  rev = s.rev;
  if (s.tracks) {
    tracks = s.tracks; crates = s.crates; lists = s.playlists; drawLists();
    clips = clips.filter(c => byId(c.track));
    if (current) current = byId(current.id) || null;
    drawCrates(); drawTracks(); drawSong(); drawSet();
  }
  const names = { beats: 'Beats', stems: 'Stems', director: 'AI director' };
  $('models').textContent = Object.entries(s.models).map(([k, m]) =>
    `${names[k]}: ${m.error ? 'problem' : m.ready ? 'ready' : m.installed ? 'not downloaded' : 'not installed'}`).join(' · ');
  $('models').title = Object.values(s.models).map(m => m.error).filter(Boolean).join('\n');
  const m = s.stats, show = (v, u = '%') => v == null ? 'n/a' : v + u;
  $('meters').textContent = `Heat ${m.heat || 'n/a'} · CPU ${show(m.cpu)} · GPU ${show(m.gpu)} · Memory ${show(m.memory_percent)} (DropDeck ${show(m.app_memory_gb, ' GB')})`;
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
  busy = !!active;
}
// poll quickly only while working; rest when idle or hidden (less wake-up, less heat)
let busy = false, timer = null;
async function poll() {
  clearTimeout(timer);
  if (!document.hidden || busy) await refresh();
  clearTimeout(timer);
  timer = setTimeout(poll, busy || Object.keys(waiting).length ? 1000 : $('deck').paused ? 5000 : 15000);
}
const byId = id => tracks.find(t => t.id === id);
async function start(path, body, then) { const d = await api(path, body); if (then) waiting[d.job] = then; busy = true; poll(); }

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

function visible() {
  const q = $('search').value.toLowerCase(), c = crates.find(x => x.id === crate);
  return tracks.filter(t => (!c || c.tracks.includes(t.id)) && (!q || (t.title + ' ' + t.notes).toLowerCase().includes(q)));
}
function drawCrates() {
  const chip = (id, name) => {
    const b = el('button', { className: 'chip' + (crate === id ? ' on' : ''), onclick: () => { crate = id; drawCrates(); drawTracks(); } }, name);
    if (id) {
      b.ondragover = e => { e.preventDefault(); b.classList.add('over'); };
      b.ondragleave = () => b.classList.remove('over');
      b.ondrop = async e => { e.preventDefault(); e.stopPropagation(); const t = e.dataTransfer.getData('text/plain'); if (byId(t)) { await api(`/api/crates/${id}/${t}`, { member: true }); refresh(); } };
    }
    return b;
  };
  $('crates').replaceChildren(chip(0, `All (${tracks.length})`), ...crates.map(c => chip(c.id, `${c.name} (${c.tracks.length})`)));
  $('delCrate').hidden = !crate;
}
function drawTracks() {
  $('tracks').replaceChildren(...visible().map(t => el('li', { className: current?.id === t.id ? 'on' : '', draggable: true,
    ondragstart: e => e.dataTransfer.setData('text/plain', t.id), onclick: () => openTrack(t) },
    el('input', { type: 'checkbox', checked: ticked.has(t.id), title: 'Include in AI Mix', onclick: e => { e.stopPropagation(); e.target.checked ? ticked.add(t.id) : ticked.delete(t.id); } }),
    el('span', { className: 'name', title: t.title }, t.title),
    el('span', { className: 'dim' }, `${Math.round(t.bpm)} · ${t.camelot || '?'} · E${t.energy || '?'} · ${fmt(t.duration)}`),
    el('button', { title: crate ? 'Remove from crate' : 'Delete from library', onclick: async e => {
      e.stopPropagation();
      if (crate) await api(`/api/crates/${crate}/${t.id}`, { member: false });
      else { await api('/api/track/' + t.id, null, 'DELETE'); ticked.delete(t.id); if (current?.id === t.id) { current = sel = null; $('player').removeAttribute('src'); } }
      refresh(); } }, '×'))));
}
$('search').oninput = drawTracks;
$('tickAll').onclick = () => { const v = visible(), all = v.every(t => ticked.has(t.id)); v.forEach(t => all ? ticked.delete(t.id) : ticked.add(t.id)); drawTracks(); };
$('newCrate').onclick = async () => { await api('/api/crates', { name: $('crateName').value }); $('crateName').value = ''; refresh(); };
$('delCrate').onclick = async () => { await api('/api/crates/' + crate, null, 'DELETE'); crate = 0; refresh(); };

// ---------- playlists ----------
const deck = $('deck');
const currentList = () => lists.find(p => p.id === listId);
function drawLists() {
  if (!currentList()) listId = lists[0]?.id || 0;
  $('plPick').replaceChildren(...(lists.length ? lists.map(p => el('option', { value: p.id }, `${p.name} (${p.tracks.length})`)) : [el('option', { value: 0 }, 'No playlists yet')]));
  $('plPick').value = listId;
  const p = currentList();
  const put = async songs => { await api('/api/playlists', { name: p.name, tracks: songs }); refresh(); };
  const move = (i, d) => { const s = [...p.tracks], j = i + d; if (j >= 0 && j < s.length) { [s[i], s[j]] = [s[j], s[i]]; put(s); } };
  $('plSongs').replaceChildren(...(p?.tracks || []).map((id, i) => el('li', {}, el('span', { className: 'name' }, `${i + 1}. ${byId(id)?.title || ''}`),
    el('button', { onclick: () => move(i, -1) }, '↑'), el('button', { onclick: () => move(i, 1) }, '↓'),
    el('button', { onclick: () => put(p.tracks.filter((_, n) => n !== i)) }, '×'))));
}
$('plPick').onchange = e => { listId = +e.target.value; drawLists(); };
$('plSave').onclick = async () => {
  if (ticked.size < 2) return say('Tick at least two songs, in the order you want them');
  listId = (await api('/api/playlists', { name: $('plName').value, tracks: [...ticked] })).id;
  $('plName').value = ''; ticked.clear(); drawTracks(); refresh();
};
$('plAdd').onclick = async () => {
  const p = currentList();
  if (!p || !ticked.size) return say('Pick a playlist and tick some songs');
  await api('/api/playlists', { name: p.name, tracks: [...p.tracks, ...[...ticked].filter(t => !p.tracks.includes(t))] });
  ticked.clear(); drawTracks(); refresh();
};
$('plDel').onclick = async () => { if (listId) { await api('/api/playlists/' + listId, null, 'DELETE'); refresh(); } };
$('plPlay').onclick = () => {
  if (!listId) return say('Save a playlist first');
  deck.pause();
  start(`/api/playlists/${listId}/play`, { loop: $('plLoop').checked, reorder: $('plReorder').checked, allow_overlap: $('overlap').checked }, r => {
    deck.hidden = false; deck.loop = $('plLoop').checked; deck.dataset.seamless = r.loop ? '1' : '';
    deck.src = url('/api/playback/' + r.file);
    $('plInfo').textContent = (r.reused ? 'Already mixed, reusing it. ' : '') + r.tracklist.map(x => `${x[0]} ${x[1]}`).join(' · ');
    showReport('Playlist mix', r.report);
    deck.play().catch(() => say('Mix ready: press play'));
  });
};
$('plLoop').onchange = e => {
  deck.loop = e.target.checked;
  if (e.target.checked && deck.src && !deck.dataset.seamless) say('Looping. Press Auto-mix & play again for a blended loop point');
  if (!e.target.checked && deck.dataset.seamless) say('Loop off: this mix ends on the blend back into song 1');
};
const awake = on => api('/api/awake', { on }).catch(() => {});
deck.onplay = () => awake(true);
deck.onpause = deck.onended = () => awake(false);

// ---------- waveform ----------
async function openTrack(t) {
  current = t; sel = null;
  $('player').src = url('/api/audio/' + t.id);
  drawTracks(); drawSong();
  const h = (await api('/api/history/' + t.id)).history;
  $('past').textContent = h.length ? 'Previous transitions: ' + h.slice(0, 5).map(x => `${x.a === t.id ? 'into ' + (byId(x.b)?.title || 'removed') : 'from ' + (byId(x.a)?.title || 'removed')} (${STYLES[x.style] || x.style}, ${Math.round(x.score)})`).join(' · ') : '';
}
const pick = ([a, b]) => { sel = [a, b]; drawWave(); $('player').currentTime = a; };
function drawSong() {
  const t = current;
  $('notes').disabled = !t;
  if (document.activeElement !== $('notes')) $('notes').value = t?.notes || '';
  if (!t) { $('trackTitle').textContent = 'Click a song on the left.'; $('suggest').replaceChildren(); $('sectionList').replaceChildren(); drawWave(); return; }
  $('trackTitle').textContent = `${t.title} · ${t.bpm} BPM · ${t.key} (${t.camelot || '?'}) · energy ${t.energy || '?'}/10` + (t.engine === 'basic' ? ' · basic beat detection' : '');
  $('suggest').replaceChildren(...(t.suggestions.length ? [el('span', { className: 'dim' }, 'Suggested:')] : []),
    ...t.suggestions.map(r => el('button', { onclick: () => pick(r) }, `${fmt(r[0])}–${fmt(r[1])}`)),
    ...(t.favorites.length ? [el('span', { className: 'dim' }, 'Favorites:')] : []),
    ...t.favorites.map(r => el('button', { onclick: () => pick(r) }, `★ ${fmt(r[0])}–${fmt(r[1])}`)));
  const labels = Object.keys(COLORS);
  $('sectionList').replaceChildren(...(t.sections?.length ? [el('span', { className: 'dim' }, 'Sections (estimates, change any):')] : []),
    ...(t.sections || []).map((x, i) => {
      const s = select(labels.map(l => [l, `${fmt(x.start)} ${l}${x.vocals ? ' ♪' : ''}`]), x.label, async e => { await api('/api/track/' + t.id, { section: { index: i, label: e.target.value } }); refresh(); });
      s.className = 'sec'; s.style.borderLeftColor = COLORS[x.label];
      return s;
    }));
  drawWave();
}
$('notes').onchange = async () => { if (current) { await api('/api/track/' + current.id, { notes: $('notes').value }); refresh(); } };
$('fav').onclick = async () => { if (!current || !sel) return say('Select a part first'); await api('/api/track/' + current.id, { favorites: [...current.favorites, sel] }); refresh(); };
$('cue').onclick = async () => { if (!current) return; await api('/api/track/' + current.id, { cues: [...current.cues, $('player').currentTime] }); refresh(); };
const canvas = $('wave');
function zones() {
  // where the blends in the current plan or set happen for this song
  const out = [];
  clips.forEach((c, i) => {
    const p = plan[i];
    if (!p) return;
    if (c.track === current.id) out.push(p.out);
    if (clips[(i + 1) % clips.length]?.track === current.id) out.push(p.in);
  });
  if (!out.length && current.sections?.length) {
    const first = current.sections[0], last = current.sections[current.sections.length - 1];
    out.push([first.start, first.end], [last.start, last.end]);
  }
  return out;
}
function drawWave() {
  const w = canvas.width = canvas.clientWidth * devicePixelRatio, h = canvas.height = 170 * devicePixelRatio, d = devicePixelRatio;
  const g = canvas.getContext('2d');
  $('sel').textContent = sel ? `Selected ${fmt(sel[0])} → ${fmt(sel[1])} (${(sel[1] - sel[0]).toFixed(1)} s)` : 'Drag across the waveform to select.';
  if (!current) return;
  const x = s => s / current.duration * w;
  if (sel) { g.fillStyle = '#4a3a14'; g.fillRect(x(sel[0]), 0, x(sel[1]) - x(sel[0]), h); }
  g.fillStyle = '#9aa0ad';
  current.peaks.forEach((p, i) => g.fillRect(i / current.peaks.length * w, h / 2 - p * h * .36, Math.max(1, w / current.peaks.length - .5), p * h * .72 + 1));
  g.font = `${11 * d}px system-ui`;
  (current.sections || []).forEach(s => {
    g.fillStyle = COLORS[s.label]; g.fillRect(x(s.start), 0, x(s.end) - x(s.start) - d, 14 * d);
    g.fillStyle = '#0b0c0e'; if (x(s.end) - x(s.start) > 40 * d) g.fillText(s.label, x(s.start) + 3 * d, 11 * d);
  });
  g.fillStyle = '#3ddc84'; zones().forEach(([a, b]) => g.fillRect(x(a), h - 7 * d, x(b) - x(a), 7 * d));
  g.fillStyle = '#fff'; current.cues.forEach(c => g.fillRect(x(c), 14 * d, d, h - 14 * d));
  g.fillStyle = '#ffb02e'; g.fillRect(x($('player').currentTime || 0), 0, 2 * d, h);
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
  clips.push({ track: current.id, start: sel[0], end: sel[1], style: 'auto', bars: 16 }); plan = {}; drawSet();
};
window.onresize = drawWave;

// ---------- set ----------
const select = (options, value, onchange) => { const s = el('select', { onchange }, ...options.map(([v, l]) => el('option', { value: v }, l))); s.value = value; return s; };
const scoreText = s => `Score ${s.overall} · BPM ${s.bpm} · Key ${s.harmonic} · Vocals ${s.vocal ?? 'unchecked'} · Energy ${s.energy}`;
function drawSet() {
  if (loaded) api('/api/set', { clips, bpm: $('bpm').value }).catch(() => {});
  const move = (i, d) => { const j = i + d; if (j >= 0 && j < clips.length) { [clips[i], clips[j]] = [clips[j], clips[i]]; plan = {}; drawSet(); } };
  $('set').replaceChildren(...clips.map((c, i) => {
    const t = byId(c.track);
    const li = el('li', {}, el('b', {}, `${i + 1}.`), el('span', { className: 'name' }, t ? t.title : '…'),
      el('span', { className: 'dim' }, `${fmt(c.start)}–${fmt(c.end)}`),
      el('button', { onclick: () => move(i, -1) }, '↑'), el('button', { onclick: () => move(i, 1) }, '↓'),
      el('button', { onclick: () => { clips.splice(i, 1); plan = {}; drawSet(); } }, '×'));
    if (i < clips.length - 1) {
      li.append(el('div', { className: 'trans' }, 'then',
        select(Object.entries(STYLES), c.style, e => { c.style = e.target.value; c.bars = BARS[c.style]; delete plan[i]; drawSet(); }),
        select([1, 4, 8, 16, 32].map(b => [b, b + (b > 1 ? ' bars' : ' bar')]), c.bars, e => { c.bars = +e.target.value; delete plan[i]; drawSet(); }),
        el('button', { onclick: () => start('/api/preview', { ...payload(), index: i }, () => { const p = $('out'); p.hidden = false; p.src = url('/api/preview.wav?v=' + Date.now()); p.play().catch(() => {}); }) }, 'Preview blend')));
      const p = plan[i];
      if (p) li.append(el('div', { className: 'why' + (p.scores.overall < 65 || p.scores.harmonic < 50 ? ' warn' : '') }, `${scoreText(p.scores)}. ${(p.why || []).join('; ')}`));
    }
    return li;
  }));
  const total = clips.reduce((s, c) => s + c.end - c.start, 0);
  $('length').textContent = clips.length ? `${clips.length} picks, about ${fmt(total)}` : '';
  if (!Object.keys(plan).length) $('report').replaceChildren();
  if (current) drawWave();
}
function showReport(title, r) {
  if (!r) return;
  $('report').replaceChildren(el('b', {}, `${title}: ${scoreText(r.scores)}`),
    el('ul', {}, ...r.tips.map(t => el('li', { className: 'warn' }, t))),
    el('div', { className: 'dim' }, 'Scores are estimated from song analysis, not from listening to the finished mix.'));
}
$('aiStyle').replaceChildren(...Object.entries(STYLES).map(([v, l]) => el('option', { value: v }, v === 'auto' ? 'AI chooses' : l)));
$('aimix').onclick = () => {
  // ticked songs win; otherwise rework the picks already in the set (their ranges are kept)
  const chosen = ticked.size ? [...ticked].map(id => ({ track: id })) : clips.map(c => ({ track: c.track, start: c.start, end: c.end }));
  start('/api/aimix', { clips: chosen, bpm: +$('bpm').value || 0, style: $('aiStyle').value, minutes: +$('minutes').value, keep_order: $('keepOrder').checked, allow_overlap: $('overlap').checked }, r => {
    clips = r.clips; plan = Object.fromEntries(r.transitions.map((t, i) => [i, t]));
    $('bpm').value = r.bpm; ticked.clear(); drawTracks(); drawSet();
    showReport(`Suggested mix, about ${fmt(r.seconds)}. Review it, then press Create mix`, r);
    $('set').scrollIntoView({ behavior: 'smooth' });
  });
};
$('clearSet').onclick = () => { clips = []; plan = {}; $('bpm').value = ''; drawSet(); };
const payload = () => ({ clips, bpm: +$('bpm').value || 0, format: $('format').value });
$('direct').onclick = () => start('/api/direct', { ...payload(), instruction: $('instruction').value }, r => {
  r.plan.forEach((p, i) => { if (clips[i]) Object.assign(clips[i], p); }); plan = {}; drawSet();
});
$('render').onclick = () => start('/api/render', payload(), r => {
  const p = $('out'); p.hidden = false; p.src = url('/api/mix/' + r.file);
  $('tracklist').textContent = `Saved in Music/DropDeck Mixes: ${r.file} (with tracklist, YouTube chapters and cue sheet)\n` + r.tracklist.map(x => `${x[0]}  ${x[1]}  [${x[2]}]`).join('\n');
  showReport('Mix quality', r.report);
});
$('getModels').onclick = () => start('/api/models', {});
$('cancel').onclick = () => api('/api/cancel', {});
$('mode').onchange = e => api('/api/mode', { mode: e.target.value });
poll();
