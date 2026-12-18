/* FSN Romanian Patch launcher - front end.
   Talks to installer.py through pywebview (window.pywebview.api) or, in "browser mode", through POST /api/<name> on the local server. */
(() => {
'use strict';

const $ = (s) => document.querySelector(s);
const REDUCED = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
const IS_HTTP = location.protocol.indexOf('http') === 0;
const TOKEN = ((location.hash.match(/t=([^&]+)/) || [])[1]) || '';
const IN_APP = /[?&]app=1/.test(location.search);   // opened inside the pywebview window (not in a browser)
const MONTHS = ['ian', 'feb', 'mar', 'apr', 'mai', 'iun', 'iul', 'aug', 'sep', 'oct', 'noi', 'dec'];
const TAGS = { missing: ['neinstalat', ''], current: ['instalat', 't-current'], outdated: ['versiune veche', 't-outdated'], inactive: ['instalat, dar inactiv', 't-outdated'], foreign: ['alt fișier', 't-foreign'], soon: ['în curând', 't-soon'] };

const S = { info: null, game: null, folder: '', busy: false, last: 0, muted: false, picked: new Set(), logs: [], job: '', jobIds: [], audio: false, stopped: false, closeOnPlay: true, leaving: false, locale: null, localeAsk: 0, confirmRestart: false, hold: false, volume: 100, dl: false, dlPct: 0, dlLabel: '' };

document.body.classList.toggle('browser', IS_HTTP && !IN_APP);

// ------------------------------------------------------------------ talking to the back end
function ready() {
  return new Promise((res) => {
    if (TOKEN) return res();                       // served by installer.py: the token in the address is all we need
    if (window.pywebview && window.pywebview.api) return res();
    window.addEventListener('pywebviewready', () => res(), { once: true });
  });
}

async function api(name, ...args) {
  if (TOKEN) {
    const r = await fetch('/api/' + name, { method: 'POST', headers: { 'X-Token': TOKEN, 'Content-Type': 'application/json' }, body: JSON.stringify(args) });
    let j;
    try { j = await r.json(); } catch (e) { throw new Error('Răspuns neașteptat de la program (HTTP ' + r.status + ')'); }
    if (!r.ok) throw new Error((j && j.error) || ('HTTP ' + r.status));
    return j;
  }
  if (window.pywebview && window.pywebview.api && window.pywebview.api[name]) return window.pywebview.api[name](...args);
  throw new Error('Nu am legătura cu programul.');
}

// ------------------------------------------------------------------ stage scaling (the design is 1120x700)
const DW = 1120, DH = 700;
function fit() {
  const s = Math.min(innerWidth / DW, innerHeight / DH);
  $('#app').style.transform = 'scale(' + s + ')';
  $('#in-wrap').style.transform = 'scale(' + s + ')';
  $('#st-wrap').style.transform = 'scale(' + s + ')';
}
addEventListener('resize', fit);
fit();

// ------------------------------------------------------------------ small drifting lights
(function motes() {
  const xs = [40, 110, 185, 260, 340, 415, 500, 575, 650, 720, 790, 860, 920, 75, 230, 380, 610, 830].map((x) => Math.round(x * 1.167));
  const box = $('#motes');
  xs.forEach((x, i) => {
    const d = document.createElement('div');
    d.className = 'mote';
    const sz = 2 + (i % 3);
    d.style.cssText = 'left:' + x + 'px;top:' + (500 + (i * 41) % 170) + 'px;width:' + sz + 'px;height:' + sz + 'px;animation-duration:' + (8 + (i % 5)) + 's;animation-delay:' + (i * 0.8).toFixed(1) + 's';
    box.appendChild(d);
  });
})();

// ------------------------------------------------------------------ calm down when nobody is looking
// The endless decorations (spinning circles, drifting lights, pulsing glow) are paused while the window is in the background,
// minimised, or the game is starting, so the launcher costs next to nothing next to the game.
function syncCalm() {
  document.body.classList.toggle('calm', document.hidden || !document.hasFocus() || !!S.leaving);
}
addEventListener('blur', syncCalm);
addEventListener('focus', syncCalm);
document.addEventListener('visibilitychange', syncCalm);

// ------------------------------------------------------------------ the message window ("Instalator" speaks)
let typeRaf = 0;
function say(text, kind) {
  const el = $('#msg'), next = $('#next');
  cancelAnimationFrame(typeRaf);
  el.className = kind === 'err' ? 'err' : '';
  S.full = text;
  if (REDUCED || text.length < 3) { el.textContent = text; next.classList.remove('hide'); return; }
  el.textContent = '';
  next.classList.add('hide');
  const t0 = performance.now();
  const step = (now) => {                              // about 125 characters a second, tied to the screen refresh (no timer running while hidden)
    const n = Math.min(text.length, Math.floor((now - t0) / 8) + 2);
    el.textContent = text.slice(0, n);
    if (n >= text.length) { next.classList.remove('hide'); return; }
    typeRaf = requestAnimationFrame(step);
  };
  typeRaf = requestAnimationFrame(step);
}
$('#msgbox').addEventListener('click', (e) => {
  if (e.target.closest('button')) return;
  cancelAnimationFrame(typeRaf);
  $('#msg').textContent = S.full || '';
  $('#next').classList.remove('hide');
});

function setFill(p) {
  $('#fill').style.width = Math.max(0, Math.min(100, p)) + '%';
  $('#pct').textContent = S.busy ? Math.round(p) + '%' : '';
}

// ------------------------------------------------------------------ log
function addLog(e) {
  S.logs.push(e);
  if (S.logs.length > 300) S.logs.shift();
  $('#logline').textContent = e.t + '  ' + e.msg;
  const row = document.createElement('div');
  row.className = e.level || 'info';
  const t = document.createElement('time');
  t.textContent = e.t;
  row.append(t, document.createTextNode(e.msg));
  const p = $('#logpanel');
  p.appendChild(row);
  p.scrollTop = p.scrollHeight;
}
function toggleLog(open) {
  const p = $('#logpanel');
  const o = open === undefined ? !p.classList.contains('open') : open;
  p.classList.toggle('open', o);
  $('#logrow').setAttribute('aria-expanded', String(o));
  if (o) p.scrollTop = p.scrollHeight;
}
$('#logrow').addEventListener('click', () => toggleLog());
addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  toggleLog(false);
  if (!$('#settings').hidden) stClose();
  document.querySelectorAll('.drawer.open').forEach((d) => d.classList.remove('open'));
});

// ------------------------------------------------------------------ rendering
function fmtDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
  return m ? (+m[3]) + ' ' + MONTHS[+m[2] - 1] + ' ' + m[1] : (iso || '');
}

const NOTE_TAG = /^(Nou|Remediat|Îmbunătățit|Important): ?([\s\S]*)$/, NOTE_KIND = { 'Nou': 'new', 'Remediat': 'fix', 'Îmbunătățit': 'up', 'Important': 'info' };
function renderNotes() {
  const box = $('#notes-body');
  box.textContent = '';
  (S.info.changelog || []).forEach((v) => {
    const head = document.createElement('div');
    head.className = 'ver';
    const a = document.createElement('span'), b = document.createElement('span');
    a.textContent = 'v' + v.version;
    b.textContent = fmtDate(v.date);
    head.append(a, b);
    const ul = document.createElement('ul');
    (v.items || []).forEach((it) => {
      const li = document.createElement('li'), m = NOTE_TAG.exec(it);
      if (m) {                                         // "Nou: ..." / "Remediat: ..." / "Îmbunătățit: ..." get a small label
        const tag = document.createElement('b');
        tag.className = 'tag ' + NOTE_KIND[m[1]];
        tag.textContent = m[1];
        li.className = 'tagged';
        li.append(tag, m[2]);
      } else li.textContent = it;
      ul.appendChild(li);
    });
    box.append(head, ul);
  });
}

// What the list shows: OPTIONS (Prolog + interfață, Traseul Fate, and the routes that are only announced). Each one bundles one or
// more patch files; installer.py knows which (manifest.json). `requires` = options that must be installed with it.
function compList() {
  return (S.game && S.game.ok && S.game.options && S.game.options.length) ? S.game.options : S.info.options.map((c) => Object.assign({}, c, { state: c.soon ? 'soon' : null }));
}
function pickable(c) { return !c.soon && c.available !== false; }

// ticking an option ticks what it needs; unticking one unticks what needs it
function setPick(id, on) {
  const list = compList(), me = list.find((c) => c.id === id);
  if (!me || !pickable(me)) return;
  if (on) {
    S.picked.add(id);
    (me.requires || []).forEach((r) => setPick(r, true));
  } else {
    S.picked.delete(id);
    list.filter((c) => (c.requires || []).indexOf(id) >= 0).forEach((c) => setPick(c.id, false));
  }
}
function syncChecks() {
  document.querySelectorAll('#comps input').forEach((cb) => { cb.checked = S.picked.has(cb.dataset.id); });
}

function renderComps() {
  const box = $('#comps');
  box.textContent = '';
  compList().forEach((c) => {
    const lab = document.createElement('label');
    lab.className = 'comp' + (c.soon ? ' soon' : (c.available === false ? ' na' : ''));
    lab.title = c.desc || '';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.dataset.id = c.id;
    cb.checked = pickable(c) && S.picked.has(c.id);
    cb.disabled = !pickable(c);
    cb.addEventListener('change', () => { setPick(c.id, cb.checked); syncChecks(); renderButtons(); });
    const b = document.createElement('b');
    b.textContent = c.title;
    if (c.soon) {                                          // a route that is not translated yet: grayed out, nothing to tick
      const txt = document.createElement('span');
      const sm = document.createElement('small');
      sm.className = 't-soon';
      sm.textContent = TAGS.soon[0];
      txt.append(b, sm);
      lab.append(cb, txt);
      box.appendChild(lab);
      return;
    }
    const txt = document.createElement('span');
    const sm = document.createElement('small');
    if (c.available === false) {
      sm.textContent = 'lipsește din program';
      sm.className = 't-gone';
    } else {
      sm.append(document.createTextNode(c.size_text));
      const tag = TAGS[c.state];
      if (tag && (c.state !== 'missing' || (S.game && S.game.ok))) {
        const t = document.createElement('span');
        t.className = tag[1];
        t.textContent = tag[0];
        sm.append(document.createTextNode(' · '), t);
      }
    }
    txt.append(b, sm);
    lab.append(cb, txt);
    box.appendChild(lab);
  });
}

const CHECK = '<path d="M5 12l5 5 9-10"/>';
const WARN = '<path d="M12 5v9M12 18v1"/>';
function fileIssues(g) {
  const f = (g && g.files) || {};
  return { miss: (f.missing || []).length, diff: (f.different || []).length };
}
function renderFolder() {
  const g = S.game, el = $('#fstatus');
  let cls = '', icon = '', text = '';
  if (!g) { text = 'Caut jocul…'; }
  else if (g.ok) {
    const fi = fileIssues(g);
    let extra = g.data === 'verified' ? ' · data.xp3 verificat' : g.data === 'different' ? ' · data.xp3 diferit (altă ediție?)' : '';
    if (fi.miss) extra += ' · lipsesc ' + fi.miss + ' fișiere din joc';
    else if (fi.diff) extra += ' · ' + fi.diff + ' fișiere cu altă mărime';
    const bad = g.data === 'different' || fi.miss || fi.diff;
    cls = bad ? 'warn' : 'ok';
    icon = bad ? WARN : CHECK;
    text = 'Fate.exe găsit' + extra;
  } else if (g.reason) { cls = g.folder ? 'bad' : ''; icon = g.folder ? WARN : ''; text = g.folder ? g.reason : 'Nu am găsit jocul singur. Apasă Browse… sau scrie calea.'; }
  el.className = cls;
  el.textContent = '';
  if (icon) { el.insertAdjacentHTML('beforeend', '<svg viewBox="0 0 24 24" aria-hidden="true">' + icon + '</svg>'); }
  const sp = document.createElement('span');
  sp.textContent = text;
  el.appendChild(sp);
}

function renderButtons() {
  syncCalm();
  const g = S.game;
  const gameOk = !!(g && g.ok), running = !!(g && g.running);
  const picked = compList().filter((c) => S.picked.has(c.id) && pickable(c)).length;
  const can = gameOk && !S.busy && !running;
  $('#btn-install').disabled = !(can && picked);
  $('#btn-uninstall').disabled = !(can && picked);
  $('#btn-play').disabled = !(gameOk && !S.busy && !running && !S.leaving);
  $('#browse').disabled = S.busy;
  $('#path').disabled = S.busy;
  $('#fix').hidden = !running;
  updRender();
}

function describe(g) {
  if (!g) return '';
  if (!g.ok) return g.reason || '';
  if (g.running) return 'Fate.exe rulează acum (sau a rămas o copie blocată în memorie).\nÎnchide-l, ca să pot continua.';
  const os = (g.options || []).filter((o) => pickable(o));
  const base = os.find((o) => o.id === 'base'), fate = os.find((o) => o.id === 'fate');
  let msg;
  if (os.length && os.every((o) => o.state === 'current')) msg = 'Totul este deja instalat și la zi, maestre.\nPornește jocul și alege un joc NOU ca să vezi prologul' + (fate ? ' și, după el, traseul Fate.' : '.');
  else if (os.some((o) => o.state === 'inactive')) {
    const dead = os.find((o) => o.state === 'inactive'), need = (dead.needs_ids || []).map((id) => ({ prolog: 'prologul', ui: 'interfața' }[id] || id));
    msg = '„' + dead.title + '” este în joc, dar nu merge: ' + (need.length > 1 ? 'lipsesc ' : 'lipsește ') + (need.join(' și ') || 'ce îi trebuie') + '.\nApasă Instalează și completez ce lipsește.';
  }
  else if (os.some((o) => o.state === 'outdated')) msg = 'Am găsit o versiune mai veche a patch-ului.\nApasă Instalează și o actualizez.';
  else if (base && base.state === 'current' && fate && fate.state === 'missing') msg = 'Prologul și interfața sunt instalate și la zi.\nBifează „Traseul Fate” dacă îl vrei și pe el, apoi apasă Instalează.';
  else msg = 'Am găsit jocul tău în folderul din dreapta sus. Ce să instalez, maestre?\nFișierele originale rămân neatinse, iar totul se poate dezinstala.';
  const fi = fileIssues(g);
  if (fi.miss) msg += '\nAtenție: lipsesc ' + fi.miss + ' fișiere din joc (copiere incompletă?).';
  else if (g.data === 'different') msg += '\nAtenție: data.xp3 pare din altă ediție, deci textul s-ar putea să nu se potrivească.';
  else if (fi.diff) msg += '\nNotă: ' + fi.diff + ' fișiere din joc au altă mărime decât cele verificate.';
  return msg;
}

function applyGame(g, announce) {
  S.game = g;
  if (g.folder) { S.folder = g.folder; $('#path').value = g.folder; $('#path').title = g.folder; }
  renderFolder();
  renderComps();
  renderButtons();
  renderLocale();
  if (announce) say(describe(g), g.ok ? '' : 'err');
}

async function refresh(announce) {
  if (!S.folder) return;
  try { applyGame(await api('select_game', S.folder), announce); } catch (e) { /* keep what is shown */ }
}

// ------------------------------------------------------------------ the Windows locale the game needs (Japanese)
function patchInstalled() {
  const cs = (S.game && S.game.components) || [];
  return cs.some((c) => c.state === 'current' || c.state === 'outdated');
}
function renderLocale() {
  const l = S.locale, el = $('#locale'), b = $('#locbtn');
  if (!l || !l.supported || !l.managed) { el.hidden = true; b.hidden = true; return; }
  el.hidden = false;
  let act = '', label = '';
  if (l.state === 'japanese' && !l.restart_needed) {
    el.className = 'ok'; el.textContent = 'Locale: japoneză ✓';
  } else if (l.state === 'pending') {
    el.className = 'warn'; el.textContent = 'Locale: japoneză după repornire'; act = 'restart'; label = 'Repornește acum';
  } else if (l.restart_needed) {                        // back to the original after the patch was removed
    el.className = 'warn'; el.textContent = 'Locale: revine la ' + l.configured + ' după repornire'; act = 'restart'; label = 'Repornește acum';
  } else {
    el.className = 'warn'; el.textContent = 'Locale: ' + l.live + ' (jocul cere ja-JP)';
    if (patchInstalled()) { act = 'set'; label = 'Setează limba japoneză'; }
  }
  b.hidden = !act;
  if (act) { b.dataset.act = act; b.textContent = S.confirmRestart && act === 'restart' ? 'Sigur? Apasă din nou' : label; }
}
async function loadLocale() {
  try { S.locale = await api('locale_state'); } catch (e) { /* keep the last one */ }
  renderLocale();
}
async function localeButton() {
  const b = $('#locbtn');
  if (b.dataset.act === 'restart') {
    if (!S.confirmRestart) {
      S.confirmRestart = true;
      renderLocale();
      say('Calculatorul se repornește în 30 de secunde după a doua apăsare. Salvează tot ce ai deschis. Anulare: Win+R, apoi shutdown /a');
      setTimeout(() => { S.confirmRestart = false; renderLocale(); }, 9000);
      return;
    }
    S.confirmRestart = false;
    try { await api('restart_pc'); } catch (e) { /* ignore */ }
    say('Repornire în 30 de secunde… Anulare: Win+R, apoi shutdown /a');
    return;
  }
  b.disabled = true;
  say('Windows va cere permisiunea de administrator…');
  let r = null;
  try { r = await api('set_japanese_locale'); } catch (e) { r = null; }
  b.disabled = false;
  S.localeAsk = 0;
  if (r) { if (r.info) S.locale = r.info; say(r.msg || 'Limba sistemului este deja japoneză.', r.level === 'err' ? 'err' : ''); }
  renderLocale();
}

// ------------------------------------------------------------------ actions
async function browse() {
  blip(520, 0.12, 0.05);
  let r;
  try { r = await api('pick_folder'); } catch (e) { r = null; }
  if (!r) return;
  if (r.no_dialog) { say(r.reason); $('#path').focus(); return; }
  applyGame(r, true);
}

async function job(kind) {
  const ids = compList().filter((c) => S.picked.has(c.id) && pickable(c)).map((c) => c.id);
  if (!ids.length) { say('Bifează cel puțin un element din listă.'); return; }
  S.busy = true;
  S.job = kind;
  S.jobIds = ids;
  renderButtons();
  setFill(0);
  let r;
  try { r = await api(kind, S.folder, ids); } catch (e) { r = { started: false, error: e.message }; }
  if (r && r.started === false) { S.busy = false; renderButtons(); setFill(0); say(r.error || 'Nu am putut porni operația.', 'err'); }
}

async function play(force) {
  if (S.leaving) return;
  S.leaving = true;
  renderButtons();
  let r;
  try { r = await api('play', S.folder, !!force); } catch (e) { r = { ok: false, error: e.message }; }
  if (r && r.locale_warning) {                        // Windows is not set to Japanese: warn first, a second press within 15 s starts anyway
    S.leaving = false;
    S.localeAsk = Date.now();
    S.locale = r.locale;
    renderButtons();
    renderLocale();
    say(r.error, 'err');
    return;
  }
  if (!(r && r.ok)) {
    S.leaving = false;
    renderButtons();
    say((r && r.error) || 'Nu am putut porni jocul.', 'err');
    return;
  }
  stopMusic();   // the game gets the memory and the sound card
  if (r.close) {
    say('Mult succes, maestre! Închid launcherul ca să las toată memoria jocului.\nAlege „Start” și un joc NOU ca să vezi prologul în română.');
    setTimeout(async () => { try { await api('close'); } catch (e) { /* gone already */ } window.close(); }, 3600);
  } else {
    say('Mult succes, maestre! Muzica e oprită, iar launcherul stă în fundal.\nAlege „Start” și un joc NOU ca să vezi prologul în română.');
    setTimeout(() => api('minimize').catch(() => {}), 2500);
    setTimeout(() => { S.leaving = false; renderButtons(); }, 3000);
  }
}

async function fixGame() {
  say('Închid Fate.exe…');
  try { await api('kill_game'); } catch (e) { /* shown by the refresh below */ }
  await refresh(true);
}

function onEvent(e) {
  if (e.job === 'media') { onMediaEvent(e); return; }       // the download of the promotional clips runs beside the installer
  if (e.job === 'update') { onUpdateEvent(e); return; }     // the update of the program itself
  if (e.job === 'restart') { onRestartEvent(e); return; }   // the launcher starting over after the download
  if (e.kind === 'start') {
    S.busy = true; S.job = e.job; renderButtons(); setFill(0);
    say(e.job === 'install' ? 'Se instalează… Lasă fereastra deschisă până se termină.' : 'Se elimină patch-urile… Câteva clipe.');
  } else if (e.kind === 'log') {
    addLog(e);
  } else if (e.kind === 'progress') {
    setFill(e.pct);
  } else if (e.kind === 'done') {
    S.busy = false;
    setFill(e.ok ? 100 : 0);
    renderButtons();
    const L = e.locale;
    S.localeAsk = 0;
    S.confirmRestart = false;
    if (!e.ok) say(e.error || 'A apărut o eroare.', 'err');
    else if (L && L.msg) say((e.job === 'install' ? 'Patch instalat. ' : 'Patch eliminat. ') + L.msg, (L.level === 'err' || L.action === 'restored') ? 'err' : '');
    else say(e.job === 'install' ? 'Gata, maestre! Pornește jocul și alege un joc NOU ca să vezi prologul în română' + ((S.jobIds || []).indexOf('fate') >= 0 ? ', iar după el traseul Fate.' : '.') : 'Gata. Fișierele jocului sunt din nou cele originale.');
    refresh(false).then(loadLocale);
  }
}

async function poll() {
  try {
    const ev = await api('events', S.last);
    for (const e of ev) { S.last = Math.max(S.last, e.i); onEvent(e); }
  } catch (e) { /* the back end is gone: the window is closing */ }
  setTimeout(poll, S.busy ? 250 : (document.hidden ? 2000 : 700));
}

// ------------------------------------------------------------------ music (Web Audio, so it can loop without a gap) and tiny UI sounds
let ac = null, master = null;
function volume() {
  if (!master) return;
  const t = ac.currentTime;
  master.gain.cancelScheduledValues(t);
  const quiet = S.muted || S.hold;                 // hold: the start-up intro is on screen (it may have its own sound)
  master.gain.setTargetAtTime(quiet ? 0 : 0.9 * Math.max(0, Math.min(100, S.volume)) / 100, t, quiet ? 0.12 : 0.4);   // 100 = the launcher's normal level (0.9)
}
function unlock() {
  if (ac && ac.state === 'suspended' && !S.muted) ac.resume();
}
function setMuted(m, save) {
  S.muted = m;
  document.body.classList.toggle('muted', m);
  if (save) api('set_muted', m).catch(() => {});
  if (!m && S.stopped) { S.stopped = false; initMusic(); return; }   // Play had switched the audio off: start it again
  volume();
  if (!m && ac && ac.state === 'suspended') ac.resume();
}
// fade out and release the audio device completely (used when the game starts)
function stopMusic() {
  S.stopped = true;
  S.muted = true;                                  // shown as muted; NOT saved: the saved choice stays what the user picked
  document.body.classList.add('muted');
  if (!ac) return;
  const a = ac, g = master;
  ac = null; master = null; S.audio = false; S.trackSrc = null; S.trackBuf = null;
  try { g.gain.cancelScheduledValues(a.currentTime); g.gain.setTargetAtTime(0, a.currentTime, 0.2); } catch (e) { /* ignore */ }
  setTimeout(() => { try { a.close(); } catch (e) { /* ignore */ } }, 900);
}
// (re)starts the title track from its beginning (Web Audio sources cannot be rewound, so a new one is made)
function startTrack() {
  if (!ac || !master || !S.trackBuf) return;
  if (S.trackSrc) { try { S.trackSrc.stop(); S.trackSrc.disconnect(); } catch (e) { /* ignore */ } }
  const m = S.trackMeta || {};
  const src = ac.createBufferSource();
  src.buffer = S.trackBuf;
  src.loop = true;
  if (m.loop_start != null && m.loop_length) { src.loopStart = m.loop_start / 44100; src.loopEnd = (m.loop_start + m.loop_length) / 44100; }
  src.connect(master);
  src.start();
  S.trackSrc = src; S.trackAt = ac.currentTime; S.trackStarts = (S.trackStarts || 0) + 1;
}
window.__fsnTrack = () => ({ n: S.trackStarts || 0, age: ac ? ac.currentTime - (S.trackAt || 0) : null, gain: master ? master.gain.value : null, state: ac ? ac.state : null });   // read-only status, for the tests
async function initMusic() {
  if (ac || S.musicLoading) return;                // already there, or on its way (the start-up and the permission can both ask)
  S.musicLoading = true;
  try { await loadMusic(); } finally { S.musicLoading = false; }
}
async function loadMusic() {
  let m;
  try { m = await api('music_meta', S.folder || null); } catch (e) { m = null; }
  if (!m || m.source === 'none') { $('#btn-mute').hidden = true; return; }
  $('#btn-mute').hidden = false;
  try {
    const r = await fetch('/music?f=' + encodeURIComponent(S.folder || ''), { headers: { 'X-Token': TOKEN } });
    if (!r.ok) throw new Error('music ' + r.status);
    const bytes = await r.arrayBuffer();
    const AC = window.AudioContext || window.webkitAudioContext;
    ac = new AC();
    master = ac.createGain();
    master.gain.value = 0;
    master.connect(ac.destination);
    S.trackBuf = await ac.decodeAudioData(bytes);
    S.trackMeta = m;
    startTrack();
    S.audio = true;
    volume();
    if (m.title) { const n = $('#now'); n.textContent = '♪ ' + m.title + (m.artist ? ' · ' + m.artist : ''); n.classList.add('on'); }
  } catch (e) {
    if (ac) { try { ac.close(); } catch (x) { /* ignore */ } ac = null; master = null; }
    $('#btn-mute').hidden = true;
  }
}
let lastBlip = 0;
function blip(f, d, v) {
  if (!ac || ac.state !== 'running' || S.muted) return;
  const t = ac.currentTime, o = ac.createOscillator(), g = ac.createGain();
  o.type = 'sine';
  o.frequency.setValueAtTime(f, t);
  o.frequency.exponentialRampToValueAtTime(f * 1.5, t + d);
  g.gain.setValueAtTime(0.0001, t);
  g.gain.exponentialRampToValueAtTime(v, t + 0.01);
  g.gain.exponentialRampToValueAtTime(0.0001, t + d);
  o.connect(g).connect(ac.destination);
  o.start(t);
  o.stop(t + d + 0.03);
}
const CLICKABLE = '.choice:not(:disabled), .comp:not(.na):not(.soon), #browse:not(:disabled), .ctl button, #fix, #locbtn, #dlcancel, .dr-tab, .dr-item, .st-card button:not(:disabled), #in-ok, #in-reject, #md-allow:not(:disabled), #md-deny:not(:disabled)';
document.addEventListener('pointerover', (e) => {
  const el = e.target.closest && e.target.closest(CLICKABLE);
  if (el && !el.contains(e.relatedTarget) && Date.now() - lastBlip > 70) { lastBlip = Date.now(); blip(880, 0.07, 0.02); }
});
document.addEventListener('pointerdown', unlock, true);
document.addEventListener('keydown', unlock, true);


// ------------------------------------------------------------------ start-up intro: logo, fan-project notice, then the person's own video
// The page is shown on top of everything (#intro). The launcher keeps loading behind it. Videos (packed into the exe from assets/intro) are optional; with several, one is picked at random.
const LOGO_MS = REDUCED ? 1200 : 2800, NOTICE_MS = 4500;
const intro = { on: false, phase: '', replay: false, need: false, gate: false, noticeAt: 0, loaded: false, att: 0, logoTok: 0, cb: null, timers: [], yt: null, ytPoll: 0 };

function clog(m) { api('client_log', String(m).slice(0, 300)).catch(() => {}); }
function introClear() { intro.timers.forEach(clearTimeout); intro.timers = []; }
function introAfter(ms, fn) { intro.timers.push(setTimeout(fn, ms)); }
function introPhase(p) { intro.phase = p; $('#intro').dataset.phase = p; if (p !== 'logo') flushLater(); }

// What may wait until the start-up logo is over (decoding the music, loading the pictures of the window behind it) waits, so that the logo has the
// whole machine to itself while it plays.
const later = [];
function afterLogo(fn) {
  if (!intro.on || intro.phase !== 'logo') { fn(); return; }
  later.push(fn);
  setTimeout(flushLater, 9000);                    // never forgotten, whatever happens to the intro
}
function flushLater() { while (later.length) { try { later.shift()(); } catch (e) { clog('later: ' + e); } } }

// A picture counts as ready when it is loaded AND decoded: an animation that starts before that runs on an empty layer and the picture pops in
// half-way (that was the stutter of the logo on the first start). Never waits for ever: after `ms` (or when the picture cannot be loaded) it goes on.
function decoded(im, ms) {
  return new Promise((res) => {
    if (!im || !im.getAttribute('src')) { res(); return; }
    let fin = false, tm = 0;
    const end = () => { if (!fin) { fin = true; clearTimeout(tm); res(); } };
    tm = setTimeout(end, ms || 2500);
    const dec = () => { (im.decode ? im.decode() : Promise.resolve()).then(end, end); };
    if (im.complete) { if (im.naturalWidth) dec(); else end(); }
    else { im.addEventListener('load', dec, { once: true }); im.addEventListener('error', end, { once: true }); }
  });
}
// two frames later, so that what was just decoded has been drawn once before the animation begins
function nextFrames() {
  return new Promise((res) => { const t = setTimeout(res, 400); requestAnimationFrame(() => requestAnimationFrame(() => { clearTimeout(t); res(); })); });
}

// The logo of the main window: its entrance animations start only when all its pictures are decoded (css: #logo:not(.go) is frozen and invisible).
// again = start the entrance from the beginning (after the intro, after the pictures arrived).
let logoTok = 0;
function logoPlay(again) {
  const box = $('#logo');
  if (!box) return;
  const tok = ++logoTok, layers = box.querySelectorAll('.l-slash, .l-crest, .l-word, .l-kana, .l-glow');
  if (again) {
    box.classList.remove('go');
    layers.forEach((n) => { n.style.animation = 'none'; });
    void box.offsetWidth;
    layers.forEach((n) => { n.style.animation = ''; });
  }
  if (intro.on) return;                            // introEnd starts it
  const run = () => { if (tok === logoTok) box.classList.add('go'); };
  Promise.all([...box.querySelectorAll('img[data-art][src]')].map((im) => decoded(im, 2500))).then(nextFrames).then(run, run);
}
function mediaUrl(kind, name) { return '/media?k=' + kind + '&t=' + encodeURIComponent(TOKEN) + '&n=' + encodeURIComponent(name || ''); }


// moving colour bubbles behind the intro (canvas; stops by itself when the intro is over or the video starts)
const PAL = {
  studio: ['#19e3a0', '#12b886', '#3ddcff', '#7c5cff', '#2dd4bf', '#b6ff6a', '#ff6fb1'],
  fate: ['#4f8cff', '#d8294a', '#7fb8ff', '#a77bff', '#ef5470']
};
const bub = { cv: null, g: null, W: 0, H: 0, dpr: 1, big: [], small: [], dust: [], raf: 0, last: 0, t: 0, mx: -999, my: -999, sprites: {} };
function rgbOf(h) { const n = parseInt(h.slice(1), 16); return (n >> 16) + ',' + ((n >> 8) & 255) + ',' + (n & 255); }
function sprite(kind, hex) {
  const key = kind + hex;
  if (bub.sprites[key]) return bub.sprites[key];
  const size = kind === 'blob' ? 160 : 96, c = document.createElement('canvas');
  c.width = c.height = size;
  const g = c.getContext('2d'), r = size / 2, rgb = rgbOf(hex);
  if (kind === 'blob') {
    const gr = g.createRadialGradient(r, r, 0, r, r, r);
    gr.addColorStop(0, 'rgba(' + rgb + ',.5)'); gr.addColorStop(0.45, 'rgba(' + rgb + ',.2)'); gr.addColorStop(1, 'rgba(' + rgb + ',0)');
    g.fillStyle = gr; g.fillRect(0, 0, size, size);
  } else {                                           // a soap bubble: faint body, brighter rim, small shine
    const gr = g.createRadialGradient(r * 0.85, r * 0.85, r * 0.1, r, r, r);
    gr.addColorStop(0, 'rgba(' + rgb + ',.10)'); gr.addColorStop(0.8, 'rgba(' + rgb + ',.16)'); gr.addColorStop(1, 'rgba(' + rgb + ',.5)');
    g.fillStyle = gr; g.beginPath(); g.arc(r, r, r - 2, 0, 7); g.fill();
    g.strokeStyle = 'rgba(' + rgb + ',.8)'; g.lineWidth = 2.4; g.stroke();
    g.fillStyle = 'rgba(255,255,255,.7)'; g.beginPath(); g.ellipse(r * 0.66, r * 0.6, r * 0.2, r * 0.11, -0.6, 0, 7); g.fill();
  }
  return (bub.sprites[key] = c);
}
function bubSize() {
  const cv = bub.cv;
  bub.dpr = Math.min(window.devicePixelRatio || 1, 1.5);
  bub.W = innerWidth; bub.H = innerHeight;
  cv.width = Math.round(bub.W * bub.dpr); cv.height = Math.round(bub.H * bub.dpr);
}
function bubbleStart(theme) {
  const cv = bub.cv = $('#in-bg');
  bub.g = cv.getContext('2d');
  bubSize();
  const pal = PAL[theme] || PAL.fate, R = Math.random, W = bub.W, H = bub.H, k = Math.max(0.6, Math.min(W / 1120, H / 700));
  bub.big = Array.from({ length: 9 }, (_, i) => ({ c: pal[i % pal.length], x: R() * W, y: R() * H, d: (300 + R() * 260) * k, vx: (R() - 0.5) * 22, vy: (R() - 0.5) * 16, ph: R() * 6.3, a: 0.55 + R() * 0.45 }));
  bub.small = Array.from({ length: 36 }, () => ({ c: pal[(R() * pal.length) | 0], x: R() * W, y: R() * H, d: (10 + R() * R() * 60) * k, v: 14 + R() * 46, sw: 8 + R() * 34, f: 0.3 + R() * 0.9, ph: R() * 6.3, a: 0.45 + R() * 0.5 }));
  bub.dust = Array.from({ length: 34 }, () => ({ x: R() * W, y: R() * H, v: 6 + R() * 18, ph: R() * 6.3, f: 0.6 + R() * 1.6 }));
  bub.t = 0; bub.last = 0;
  cv.style.opacity = '0';
  void cv.offsetWidth;
  cv.style.opacity = '1';
  cancelAnimationFrame(bub.raf);
  if (REDUCED) { bubDraw(); return; }
  bub.raf = requestAnimationFrame(bubFrame);
}
function bubDraw() {
  const g = bub.g, W = bub.W, H = bub.H, t = bub.t;
  g.setTransform(bub.dpr, 0, 0, bub.dpr, 0, 0);
  g.globalCompositeOperation = 'source-over';
  g.clearRect(0, 0, W, H);
  g.globalCompositeOperation = 'lighter';
  for (const b of bub.big) {
    const r = b.d / 2, pulse = 0.8 + 0.2 * Math.sin(t * 0.5 + b.ph);
    g.globalAlpha = b.a * pulse * 0.8;
    g.drawImage(sprite('blob', b.c), b.x - r, b.y - r, b.d, b.d);
  }
  g.globalCompositeOperation = 'source-over';
  for (const s of bub.small) {
    const x = s.x + Math.sin(t * s.f + s.ph) * s.sw, r = s.d / 2;
    g.globalAlpha = s.a * Math.min(1, s.y / (H * 0.25) + 0.15);   // they fade out near the top
    g.drawImage(sprite('bubble', s.c), x - r, s.y - r, s.d, s.d);
  }
  g.globalCompositeOperation = 'lighter';
  for (const p of bub.dust) {
    g.globalAlpha = 0.25 + 0.55 * Math.abs(Math.sin(t * p.f + p.ph));
    g.fillStyle = '#d8fff0';
    g.fillRect(p.x, p.y, 2, 2);
  }
  g.globalAlpha = 1;
}
function bubFrame(ts) {
  if (!intro.on || intro.phase === 'video') { bub.raf = 0; return; }
  const dt = Math.min(0.05, bub.last ? (ts - bub.last) / 1000 : 0.016);
  bub.last = ts; bub.t += dt;
  const W = bub.W, H = bub.H;
  for (const b of bub.big) {
    b.x += b.vx * dt + Math.sin(bub.t * 0.2 + b.ph) * 4 * dt; b.y += b.vy * dt;
    const r = b.d / 2;
    if (b.x < -r) b.x = W + r; else if (b.x > W + r) b.x = -r;
    if (b.y < -r) b.y = H + r; else if (b.y > H + r) b.y = -r;
  }
  for (const s of bub.small) {
    s.y -= s.v * dt;
    const dx = s.x - bub.mx, dy = s.y - bub.my, d2 = dx * dx + dy * dy;    // a gentle push away from the pointer
    if (d2 < 14400 && d2 > 1) { const f = (1 - Math.sqrt(d2) / 120) * 160 * dt, n = Math.sqrt(d2); s.x += dx / n * f; s.y += dy / n * f; }
    if (s.y < -s.d) { s.y = H + s.d; s.x = Math.random() * W; }
  }
  for (const p of bub.dust) { p.y -= p.v * dt; if (p.y < -4) { p.y = H + 4; p.x = Math.random() * W; } }
  bubDraw();
  bub.raf = requestAnimationFrame(bubFrame);
}
addEventListener('pointermove', (e) => { bub.mx = e.clientX; bub.my = e.clientY; });
addEventListener('resize', () => { if (intro.on && bub.cv) { bubSize(); if (REDUCED) bubDraw(); } });

// the person's logo: cut at its empty rows into emblem / word mark / tag line, so they can arrive one by one
function logoCuts(img) {
  try {
    const W = 320, H = Math.max(40, Math.min(520, Math.round(W * img.naturalHeight / img.naturalWidth)));
    const cv = document.createElement('canvas');
    cv.width = W; cv.height = H;
    const g = cv.getContext('2d', { willReadFrequently: true });
    g.drawImage(img, 0, 0, W, H);
    const d = g.getImageData(0, 0, W, H).data, row = [];
    for (let y = 0; y < H; y++) { let on = 0; for (let x = 0; x < W; x++) if (d[(y * W + x) * 4 + 3] > 8) { on = 1; break; } row.push(on); }
    const first = row.indexOf(1), last = row.lastIndexOf(1);
    if (first < 0) return [];
    const gaps = [];
    for (let y = first, s = -1; y <= last; y++) {
      if (!row[y]) { if (s < 0) s = y; } else if (s >= 0) { if (y - s >= Math.max(3, H * 0.02) && s > H * 0.35) gaps.push([s, y]); s = -1; }
    }
    return gaps.sort((a, b) => (b[1] - b[0]) - (a[1] - a[0])).slice(0, 2).map((q) => (q[0] + q[1]) / 2 / H).sort((a, b) => a - b);
  } catch (e) { return []; }
}
function logoLayout(img, url) {
  const stack = $('#in-logo-stack'), nw = img.naturalWidth || 480, nh = img.naturalHeight || 480;
  const s = Math.min(620 / nw, 540 / nh, 1.25);
  stack.style.width = Math.round(nw * s) + 'px';
  stack.style.height = Math.round(nh * s) + 'px';
  stack.style.setProperty('--logo-url', 'url("' + url + '")');
  stack.querySelectorAll('.lg-p.extra').forEach((n) => n.remove());
  const cuts = img.naturalWidth ? logoCuts(img) : [], edges = [0].concat(cuts, [1]), shine = $('#in-logo-shine'), layers = [img];
  cuts.forEach(() => {
    const c = img.cloneNode();
    c.removeAttribute('id'); c.classList.add('extra'); c.hidden = false;
    stack.insertBefore(c, shine);
    layers.push(c);
  });
  layers.forEach((l, i) => {
    l.dataset.k = String(i);
    l.style.setProperty('--t', (edges[i] * 100).toFixed(2) + '%');
    l.style.setProperty('--b', ((1 - edges[i + 1]) * 100).toFixed(2) + '%');
    l.style.transformOrigin = '50% ' + (((edges[i] + edges[i + 1]) / 2) * 100).toFixed(1) + '%';
  });
  $('#in-logo').dataset.layers = String(layers.length);
}

function introStart(replay, direct) {
  return new Promise((resolve) => {
    const I = S.info.intro || {};
    const el = $('#intro');
    intro.on = true; intro.replay = !!replay; intro.cb = resolve; intro.loaded = false;
    S.hold = true; volume();
    $('#stage').setAttribute('inert', '');
    introClear();
    if (replay) {                                  // new nodes, so that the entrance animations run again
      const old = $('#in-logo'), fresh = old.cloneNode(true);
      fresh.classList.remove('go');
      old.replaceWith(fresh);
    }
    const box = $('#in-logo'), img = $('#in-logo-img'), custom = !!(I.logo && TOKEN);
    box.classList.remove('go');                    // frozen at its first frame (css) until everything the animation needs has been decoded
    const tok = ++intro.logoTok, pending = [decoded(box.querySelector('.lg-ring'), 2000)];
    el.classList.toggle('studio', custom);
    if (custom) {                                  // the person's own logo (intro_logo.png next to the program, or the one inside the program)
      const url = mediaUrl('logo', I.logo_name);
      pending.push(new Promise((res) => {
        img.onload = () => { logoLayout(img, url); decoded(img, 2000).then(res); };
        img.onerror = () => { box.classList.remove('custom'); el.classList.remove('studio'); img.hidden = true; clog('intro logo: cannot load ' + I.logo_name); res(); };
      }));
      img.hidden = false;
      box.classList.add('custom');
      img.src = url;
    } else { img.hidden = true; box.classList.remove('custom'); box.dataset.layers = '0'; }
    bubbleStart(custom ? 'studio' : 'fate');
    $('#in-skip').hidden = true; $('#in-sound').hidden = true; $('#in-bar').hidden = true; $('#in-auto').hidden = true;
    el.classList.remove('out');
    el.hidden = false;
    introPhase('logo');
    if (direct === 'media') { box.classList.add('go'); introMedia(); return; }          // terms already accepted and the intro is switched off: only the one-time question about the clips
    const ms = REDUCED ? LOGO_MS : (custom ? 4000 : LOGO_MS);
    // the logo plays (and its time starts) when its pictures are ready, not before
    Promise.all(pending).then(nextFrames).then(() => {
      if (tok !== intro.logoTok || !intro.on || intro.phase !== 'logo') return;
      box.classList.add('go');
      introAfter(ms, introNotice);
    });
  });
}

function introNotice() {
  if (!intro.on || intro.phase !== 'logo') return;
  introClear();
  const I = S.info.intro || {};
  intro.gate = !I.notice_ok;                       // first time (or new terms): the card stays until the person confirms or rejects
  intro.need = intro.replay || intro.gate;         // otherwise it moves on by itself after a few seconds
  intro.noticeAt = performance.now();
  $('#in-ok').textContent = intro.gate ? 'Confirm · Continuă' : 'Continuă';
  $('#in-reject').hidden = !intro.gate;
  document.querySelector('#in-notice .in-hint').textContent = intro.gate ? 'Enter = Confirm' : 'Enter';
  introPhase('notice');
  const bar = $('#in-auto');
  bar.hidden = true;
  if (intro.need) { $('#in-ok').focus({ preventScroll: true }); }
  else { void bar.offsetWidth; bar.hidden = false; introAfter(NOTICE_MS, introNoticeDone); }
}

function introNoticeDone() {
  if (!intro.on || intro.phase !== 'notice') return;
  introClear();
  const I = S.info.intro || {};
  if (!I.notice_ok) { I.notice_ok = true; api('ack_notice').catch(() => {}); }
  if ((I.media === 'ask' || I.media_missing) && TOKEN) introMedia(); else introAfterMedia();
}

function introVideo(I) {
  introPhase('video');
  $('#in-skip').hidden = false; $('#in-bar').hidden = false; $('#in-bar i').style.width = '0';
  $('#in-skip').focus({ preventScroll: true });
  introPlay([]);
}

// plays a random video (the launcher picks: never the one played last time); a file that cannot be played is skipped in favour of another one
function introPlay(tried) {
  const v = $('#in-video'), att = ++intro.att;
  intro.loaded = false;
  introClear();
  ytDestroy();
  $('#intro').dataset.kind = 'file'; $('#intro').classList.remove('yt-ready'); $('#in-cap').hidden = true;
  api('intro_pick', tried).then((r) => {
    if (att !== intro.att || !intro.on || intro.phase !== 'video') return;
    const name = r && r.name;
    if (!name) { clog('intro video: nothing to play'); introEnd(); return; }
    const fail = (why) => {
      if (att !== intro.att || !intro.on || intro.phase !== 'video') return;
      clog('intro video ' + name + ': ' + why);
      const next = tried.concat(name);
      if (next.length < Math.min(r.count || 1, 3)) introPlay(next); else introEnd();
    };
    clog('intro video: ' + name + (r.count > 1 ? ' (one of ' + r.count + ')' : ''));
    if (name.startsWith('yt:')) { introPlayYT(name, r, att, fail); return; }
    v.onloadeddata = () => { if (att === intro.att) { intro.loaded = true; introClear(); } };
    v.onended = () => { if (att === intro.att) introEnd(); };
    v.onerror = () => fail('error ' + (v.error ? v.error.code + ' ' + (v.error.message || '') : '?'));
    v.ontimeupdate = () => { if (v.duration) $('#in-bar i').style.width = (100 * v.currentTime / v.duration).toFixed(1) + '%'; };
    v.muted = S.muted;
    v.src = mediaUrl('video', name);
    v.load();
    introAfter(8000, () => { if (!intro.loaded) fail('no data after 8 s'); });
    const p = v.play();
    if (p && p.catch) p.catch((err) => {
      if (att !== intro.att || !intro.on || intro.phase !== 'video') return;
      if (err && err.name === 'NotAllowedError') {   // the browser wants a click before it plays sound: play silently, say how to get the sound
        v.muted = true;
        $('#in-sound').hidden = false;
        v.play().catch((e2) => fail('play refused: ' + e2));
      } else if (err && err.name !== 'AbortError') fail('play: ' + err);
    });
  }).catch((e) => { if (att === intro.att) { clog('intro video: ' + e); introEnd(); } });
}

// ---- an official clip, streamed from YouTube through its own embedded player (the IFrame Player API); nothing is downloaded or kept.
// The player lies in the letterboxed box #in-yt and nothing of ours covers it. Only video ids from manifest.json reach here (installer.py checks them).
let ytApiP = null;
function ytLoadApi() {
  if (window.YT && window.YT.Player) return Promise.resolve(window.YT);
  if (ytApiP) return ytApiP;
  ytApiP = new Promise((resolve, reject) => {
    const prev = window.onYouTubeIframeAPIReady;
    const s = document.createElement('script');
    const t = setTimeout(() => { ytApiP = null; s.remove(); reject(new Error('YouTube: the player script did not answer in 9 s')); }, 9000);
    window.onYouTubeIframeAPIReady = () => { clearTimeout(t); try { if (typeof prev === 'function') prev(); } catch (e) { /* ignore */ } resolve(window.YT); };
    s.src = 'https://www.youtube.com/iframe_api'; s.async = true;
    s.onerror = () => { clearTimeout(t); ytApiP = null; s.remove(); reject(new Error('YouTube: the player script cannot be loaded')); };
    document.head.appendChild(s);
  });
  return ytApiP;
}
function ytDestroy() {
  clearInterval(intro.ytPoll); intro.ytPoll = 0;
  const p = intro.yt; intro.yt = null;
  if (p) { try { p.stopVideo(); } catch (e) { /* ignore */ } try { p.destroy(); } catch (e) { /* ignore */ } }
  const box = $('#in-yt');
  if (box && !box.querySelector('#in-ytp')) { box.textContent = ''; const d = document.createElement('div'); d.id = 'in-ytp'; box.appendChild(d); }
}
function ytCall(fn, dflt) { try { const p = intro.yt; return p && typeof p[fn] === 'function' ? p[fn]() : dflt; } catch (e) { return dflt; } }
function introPlayYT(name, r, att, fail) {
  const id = name.slice(3), el = $('#intro'), cap = $('#in-cap');
  const live = () => att === intro.att && intro.on && intro.phase === 'video';
  el.dataset.kind = 'yt';
  const credit = (r.title || 'Clip oficial') + (r.by ? ' · ' + r.by : '') + ' · YouTube';
  cap.textContent = 'Se încarcă clipul de pe YouTube…'; cap.hidden = false;
  if (navigator.onLine === false) { fail('offline'); return; }
  introAfter(14000, () => { if (!intro.loaded) fail('YouTube: the clip did not start in 14 s'); });
  ytLoadApi().then((YT) => {
    if (!live()) return;
    ytDestroy();
    intro.yt = new YT.Player('in-ytp', {
      host: 'https://www.youtube-nocookie.com', width: '100%', height: '100%', videoId: id,
      playerVars: { autoplay: 1, controls: 0, rel: 0, modestbranding: 1, playsinline: 1, iv_load_policy: 3, fs: 0, disablekb: 1, origin: location.origin },
      events: {
        onReady: (e) => {
          if (!live()) return;
          const fr = $('#in-yt iframe'); if (fr) fr.tabIndex = -1;                  // the player is only to be watched: no keyboard focus, and (css) no mouse
          if (S.muted) { try { e.target.mute(); } catch (x) { /* ignore */ } }
          try { e.target.playVideo(); } catch (x) { /* ignore */ }
          introAfter(4500, () => {                    // still not playing: the browser wants a click for sound; start silently and say how to get the sound
            if (!live() || intro.loaded) return;
            try { e.target.mute(); e.target.playVideo(); } catch (x) { /* ignore */ }
            $('#in-sound').hidden = false;
          });
        },
        onStateChange: (e) => {
          if (!live()) return;
          if (e.data === 1 && !intro.loaded) {         // playing
            intro.loaded = true; introClear();
            el.classList.add('yt-ready'); cap.textContent = credit;
            let last = -1, since = performance.now();
            intro.ytPoll = setInterval(() => {
              if (!live()) return;
              const t = ytCall('getCurrentTime', 0), d = ytCall('getDuration', 0), st = ytCall('getPlayerState', 1);
              if (d > 0) $('#in-bar i').style.width = Math.min(100, 100 * t / d).toFixed(1) + '%';
              if (Math.abs(t - last) > 0.05 || st === 2 || st === 0) { last = t; since = performance.now(); }
              else if (performance.now() - since > 30000) { clog('intro video ' + name + ': stalled for 30 s, moving on'); introEnd(); }
            }, 500);
          } else if (e.data === 0) { introEnd(); }     // ended
        },
        onError: (e) => fail('YouTube error ' + (e && e.data)),
      },
    });
  }).catch((err) => fail(String((err && err.message) || err)));
}

function introEnd() {
  if (!intro.on) return;
  introClear();
  intro.on = false;
  const v = $('#in-video'), el = $('#intro');
  try { v.pause(); } catch (e) { /* ignore */ }
  ytDestroy();                                     // the sound of a YouTube clip stops at once
  $('#in-cap').hidden = true;
  el.classList.add('out');
  setTimeout(() => {
    try { v.removeAttribute('src'); v.load(); } catch (e) { /* ignore */ }   // let go of the file
    v.onloadeddata = v.onended = v.onerror = v.ontimeupdate = null;
    el.hidden = true;
    el.classList.remove('out', 'yt-ready');
    el.dataset.kind = '';
  }, 480);
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  $('#stage').removeAttribute('inert');
  S.hold = false;
  startTrack();                                    // the track went on silently behind the intro: begin it again, from its first note
  volume();
  unlock();
  flushLater();
  logoPlay(true);                                  // the entrance of the main logo, from its first frame, once its pictures are decoded
  const cb = intro.cb; intro.cb = null;
  if (cb) cb();
  setTimeout(maybeCheckUpdate, 1500);
}

$('#in-ok').addEventListener('click', introNoticeDone);
$('#in-skip').addEventListener('click', introEnd);
$('#intro').addEventListener('pointerdown', (e) => {
  if (!intro.on) return;
  if (intro.phase === 'logo') introNotice();
  else if (intro.phase === 'notice' && !intro.need && !e.target.closest('#in-ok')) introNoticeDone();
  else if (intro.phase === 'video' && !$('#in-sound').hidden) {   // first click: sound on
    const v = $('#in-video');
    v.muted = false;
    if (intro.yt) ytCall('unMute');
    $('#in-sound').hidden = true;
  }
});
addEventListener('keydown', (e) => {
  if (!intro.on || e.ctrlKey || e.altKey || e.metaKey) return;
  const k = e.key, v = $('#in-video');
  unlock();
  if (intro.phase === 'logo') {
    if (['Enter', ' ', 'Escape', 'ArrowRight', 'ArrowDown'].includes(k)) { e.preventDefault(); introNotice(); }
  } else if (intro.phase === 'notice') {
    const onReject = document.activeElement && document.activeElement.id === 'in-reject';
    if (e.repeat || performance.now() - intro.noticeAt < 700) { if (k === 'Enter' || k === ' ') e.preventDefault(); return; }   // the key that skipped the logo must not also confirm
    if ((k === 'Enter' || k === ' ') && !onReject) { e.preventDefault(); introNoticeDone(); }
    else if (k === 'Escape' && !intro.need) { e.preventDefault(); introNoticeDone(); }
    else if (intro.gate && k === 'ArrowRight') { e.preventDefault(); $('#in-reject').focus(); }
    else if (intro.gate && k === 'ArrowLeft') { e.preventDefault(); $('#in-ok').focus(); }
  } else if (intro.phase === 'media') {          // nothing is pre-selected: Enter / Space act only on the button the person has focused
    const a = $('#md-allow'), d = $('#md-deny');
    if (k === 'ArrowRight' || k === 'ArrowDown') { e.preventDefault(); (document.activeElement === a && !d.disabled ? d : a).focus(); }
    else if (k === 'ArrowLeft' || k === 'ArrowUp') { e.preventDefault(); (document.activeElement === d && !a.disabled ? a : d).focus(); }
    else if ((k === 'Enter' || k === ' ') && !(document.activeElement && document.activeElement.closest && document.activeElement.closest('#in-media'))) e.preventDefault();
  } else if (intro.phase === 'video') {
    if (k === 'Escape' || k === 'Enter') { e.preventDefault(); introEnd(); }
    else if (intro.yt) {                          // a YouTube clip cannot be touched (no controls, no mouse, no keyboard in the player): only skip (Esc / Enter) and mute (M) work
      if (k === 'm' || k === 'M') { e.preventDefault(); ytCall(ytCall('isMuted', false) ? 'unMute' : 'mute'); $('#in-sound').hidden = true; }
      else if (k === ' ' || k === 'ArrowRight' || k === 'ArrowLeft') e.preventDefault();
    }
    else if (k === ' ') { e.preventDefault(); if (v.paused) v.play().catch(() => {}); else v.pause(); }
    else if (k === 'ArrowRight' && v.duration) { e.preventDefault(); v.currentTime = Math.min(v.duration - 0.2, v.currentTime + 5); }
    else if (k === 'ArrowLeft') { e.preventDefault(); v.currentTime = Math.max(0, v.currentTime - 5); }
    else if (k === 'm' || k === 'M') { e.preventDefault(); v.muted = !v.muted; $('#in-sound').hidden = true; }
  }
}, true);

// ------------------------------------------------------------------ artwork and music: only with the person's permission (the same switch as the clips)
// Without it the window keeps a plain look of its own and plays nothing. With it the files come from launcher_extras.xp3 (a download
// like the clips); installer.py serves them only while the permission is on.
// hold: the page is at the start-up logo, so the pictures of the window behind it wait until the logo is over (the pictures of the intro itself do not)
function applyArt(on, v, hold) {
  document.body.classList.toggle('art', !!on);
  if (intro.on && intro.phase === 'logo') hold = true;
  let fresh = false;
  document.querySelectorAll('img[data-art]').forEach((im) => {
    const inIntro = !!im.closest('#intro');
    if (on) {
      if (hold && !inIntro) return;
      const s = '../assets/' + im.dataset.art + '?v=' + (v || 0);
      if (im.getAttribute('src') !== s) { im.decoding = 'async'; im.setAttribute('src', s); if (!inIntro) fresh = true; }
    } else if (im.hasAttribute('src')) im.removeAttribute('src');
  });
  if (hold && on) { later.push(() => applyArt(on, v)); setTimeout(flushLater, 9000); }   // (the intro may not have started yet, so no afterLogo here)
  if (fresh) logoPlay(true);                       // new pictures: the entrance starts when they are decoded
}
async function syncExtras(tries) {
  let a;
  try { a = await api('art_state'); } catch (e) { return; }
  applyArt(a.art, a.v);
  S.artV = a.v;
  // the permission is on and the files are here, but the pictures could not be read a moment ago (a virus scanner may still be looking at a file that
  // has just arrived): ask again a few times, so that the new look appears without a restart
  const md = S.info.media || {};
  if (!a.art && md.choice === 'on' && md.ready && (tries || 0) < 3) setTimeout(() => syncExtras((tries || 0) + 1), 1500);
  const la = a.links || {};
  if (JSON.stringify(la) !== JSON.stringify(S.linkArt || {})) { S.linkArt = la; refreshDock(); }   // the logos on the links come and go with the permission
  let m = null;
  try { m = await api('music_meta', S.folder || null); } catch (e) { /* none */ }
  const has = !!(m && m.source && m.source !== 'none');
  if (has && !ac && !S.stopped) initMusic();                       // permission given / the track arrived: start it
  else if (!has && ac) { S.audio = false; stopMusic(); S.stopped = false; S.muted = !!S.info.music_muted; document.body.classList.toggle('muted', S.muted); $('#btn-mute').hidden = true; }
}

// ------------------------------------------------------------------ keyboard: the arrow keys move between buttons, boxes and options
const NAV = '#app button, #app input, #notes-body';
function navItems() {
  const scope = $('#settings').hidden ? NAV : '#settings button, #settings input, #settings select';
  return [...document.querySelectorAll(scope)].filter((el) => {
    if (el.disabled || el.hidden || el.closest('[hidden]')) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const top = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);   // not hidden under the open log
    return !!top && (top === el || el.contains(top));
  });
}
function navStep(dir) {
  const items = navItems();
  if (!items.length) return;
  const cur = items.includes(document.activeElement) ? document.activeElement : null;
  if (!cur) {
    const first = $('#settings').hidden ? $('#btn-install') : $('#st-done');
    (items.includes(first) ? first : items[0]).focus();
    return;
  }
  const a = cur.getBoundingClientRect();
  const ax = (a.left + a.right) / 2, ay = (a.top + a.bottom) / 2;
  let best = null, bestScore = Infinity;
  for (const el of items) {
    if (el === cur) continue;
    const b = el.getBoundingClientRect();
    const bx = (b.left + b.right) / 2, by = (b.top + b.bottom) / 2;
    let prim, cross, off;
    if (dir === 'ArrowDown' || dir === 'ArrowUp') {
      prim = dir === 'ArrowDown' ? b.top - a.bottom : a.top - b.bottom;
      if (prim < -3) continue;                      // only what lies wholly below / above (items beside each other do not count)
      prim = Math.max(0, prim);
      cross = Math.max(0, b.left - a.right, a.left - b.right);
      off = Math.abs(bx - ax);
    } else {
      prim = dir === 'ArrowRight' ? b.left - a.right : a.left - b.right;
      if (prim < -3) continue;                      // only what lies wholly to the right / left
      prim = Math.max(0, prim);
      cross = Math.max(0, b.top - a.bottom, a.top - b.bottom);
      off = Math.abs(by - ay);
    }
    const score = prim + 2 * cross + 0.1 * off;
    if (score < bestScore) { bestScore = score; best = el; }
  }
  if (best) { best.focus(); if (best.scrollIntoView) best.scrollIntoView({ block: 'nearest' }); blip(660, 0.05, 0.012); }
}
addEventListener('keydown', (e) => {
  if (intro.on || e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.key === 'Tab') { document.body.classList.add('kbd'); return; }
  const cur = document.activeElement;
  if (cur && ((cur.type === 'range' && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) || cur.tagName === 'SELECT')) return;   // the slider and the list use these keys themselves
  if (e.key === 'Enter' && cur && cur.tagName === 'INPUT' && cur.type === 'checkbox') { document.body.classList.add('kbd'); e.preventDefault(); cur.click(); return; }
  if (e.shiftKey || !['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
  document.body.classList.add('kbd');
  if (cur && cur.id === 'path') {                  // inside the path box the left/right keys move the cursor, until it hits an end
    const collapsed = cur.selectionStart === cur.selectionEnd;
    if (e.key === 'ArrowLeft' && !(collapsed && cur.selectionStart === 0)) return;
    if (e.key === 'ArrowRight' && !(collapsed && cur.selectionEnd === cur.value.length)) return;
  }
  if (cur && cur.id === 'notes-body') {            // the notes scroll first, then the focus moves on
    if (e.key === 'ArrowDown' && cur.scrollTop + cur.clientHeight < cur.scrollHeight - 1) return;
    if (e.key === 'ArrowUp' && cur.scrollTop > 0) return;
  }
  e.preventDefault();
  navStep(e.key);
});
document.addEventListener('pointerdown', () => document.body.classList.remove('kbd'), true);

// ------------------------------------------------------------------ v0.8: the promotional clips (ask, download, settings), link drawers, click ripple
// The clips (PV / CV) are not part of the program. The person is asked once (after the terms); only if they allow it are intro.xp3 / intro2.xp3
// downloaded (size and free disk space are shown first) and played. Everything about them is decided by installer.py; the page only shows it.
async function loadMedia() {
  try { S.info.media = await api('media_info'); } catch (e) { /* keep what is shown */ }
  syncExtras();
  return S.info.media || {};
}
async function loadIntroInfo() {
  try { const i = await api('intro_info'); if (i && typeof i === 'object') S.info.intro = i; } catch (e) { /* keep */ }
  return S.info.intro || {};
}
function factsRow(dl, k, v, cls) {
  const dt = document.createElement('dt'), dd = document.createElement('dd');
  dt.textContent = k; dd.textContent = v;
  if (cls) dd.className = cls;
  dl.append(dt, dd);
}
function mediaFacts(m, dl) {
  dl.textContent = '';
  if (m.youtube) factsRow(dl, 'Clipuri', m.youtube + ' clipuri oficiale, direct de pe YouTube (nu se descarcă)');
  factsRow(dl, 'Fișiere', (m.files || []).map((f) => f.name + ' (' + f.size_h + ')').join(' · ') || '—');
  if (m.need) factsRow(dl, 'De descărcat', m.need_h + (m.need !== m.total ? ' (din ' + m.total_h + ')' : ''));
  else factsRow(dl, 'De descărcat', 'nimic: fișierele sunt deja pe calculator', 'ok');
  factsRow(dl, 'Spațiu liber' + (m.drive ? ' pe ' + m.drive : ''), m.free_h || 'necunoscut', m.free == null ? '' : (m.enough ? 'ok' : 'bad'));
  factsRow(dl, 'Se salvează în', m.dir || '');
}

function introMedia() {
  if (!intro.on) return;
  introClear();
  introPhase('media');
  const warn = $('#md-warn');
  warn.textContent = ''; warn.className = '';
  $('#md-resume').hidden = true; $('#md-later').hidden = true;
  $('#md-allow').disabled = true; $('#md-deny').disabled = true;
  loadMedia().then((m) => {
    if (!intro.on || intro.phase !== 'media') return;
    if (!m.configured) { clog('clips: no download address in this version'); introEnd(); return; }
    $('#md-resume').hidden = $('#md-later').hidden = !m.missing;   // allowed before, but the files are not here (a reinstall, a deleted folder, a download that failed)
    mediaFacts(m, $('#md-facts'));
    $('#md-allow').textContent = m.need ? 'Permit și descarc' : 'Permit';
    $('#md-allow').disabled = !!(m.need && !m.enough);
    $('#md-deny').disabled = false;
    if (m.need && !m.enough) { warn.textContent = 'Nu este destul spațiu pe disc pentru descărcare. Poți elibera spațiu și alege din Setări mai târziu.'; warn.className = 'bad'; }
    else if (m.need) warn.textContent = 'Melodia și grafica se descarcă în fundal (câțiva MB); poți folosi launcherul între timp, iar ele apar după descărcare. Clipurile pornesc imediat, de pe YouTube.';
  });
}
function introAfterMedia() {
  const I = S.info.intro || {};
  if (I.video && TOKEN && I.media === 'on' && (I.enabled !== false || intro.replay)) introVideo(I); else introEnd();
}
$('#md-allow').addEventListener('click', async () => {
  if (!intro.on || intro.phase !== 'media') return;
  blip(520, 0.12, 0.05);
  $('#md-allow').disabled = true; $('#md-deny').disabled = true;
  let r;
  try { r = await api('media_allow'); } catch (e) { r = { started: false, error: e.message }; }
  if (r && r.error) {
    const w = $('#md-warn'); w.textContent = r.error; w.className = 'bad';
    $('#md-deny').disabled = false; $('#md-allow').disabled = false;
    return;
  }
  await loadIntroInfo();
  (S.info.intro || (S.info.intro = {})).notice_ok = true;
  loadMedia();
  introAfterMedia();
});
$('#md-deny').addEventListener('click', async () => {
  if (!intro.on || intro.phase !== 'media') return;
  blip(440, 0.1, 0.04);
  $('#md-allow').disabled = true; $('#md-deny').disabled = true;
  let r = null;
  try { r = await api('media_deny'); } catch (e) { /* the page still moves on */ }
  await loadIntroInfo();
  loadMedia();
  introEnd();
  say('Am înțeles: clipurile, muzica și grafica protejate rămân oprite, nu se descarcă nimic și nu mă conectez la YouTube' + (r && r.removed && r.removed.length ? '; am șters și fișierele descărcate mai înainte' : '') + '. Le poți permite oricând din Setări.');
});
$('#md-later').addEventListener('click', () => {
  if (!intro.on || intro.phase !== 'media') return;
  blip(440, 0.1, 0.04);
  introEnd();
  const note = 'Muzica și grafica sunt permise, dar încă nedescărcate: le iei din Setări (rotița din colț).';
  say(S.game && S.game.ok ? describe(S.game) + '\n' + note : note);   // keep the "what to install" message, the note goes under it
});
$('#in-reject').addEventListener('click', async () => {
  blip(300, 0.1, 0.04);
  try { await api('reject_terms'); } catch (e) { /* the program is closing */ }
  window.close();
});

function onMediaEvent(e) {
  if (e.kind === 'start') {
    S.dl = true; S.dlPct = 0; S.dlLabel = '';
    $('#dlcancel').hidden = false;
    if (!S.busy) { setFill(0); say('Descarc muzica și grafica… Poți folosi launcherul între timp; ele apar la următoarea pornire.'); }
    stRender();
  } else if (e.kind === 'progress') {
    S.dlPct = e.pct; S.dlLabel = e.label || '';
    if (!S.busy) { $('#fill').style.width = Math.max(0, Math.min(100, e.pct)) + '%'; $('#pct').textContent = Math.round(e.pct) + '%'; if (e.label) $('#logline').textContent = 'Descărcare: ' + e.label; }
    stProgress();
  } else if (e.kind === 'done') {
    S.dl = false;
    $('#dlcancel').hidden = true;
    if (!S.busy) { setFill(e.ok ? 100 : 0); $('#pct').textContent = ''; }
    const again = e.ok && S.info.auto_restart !== false;
    say(e.ok ? 'Muzica și grafica sunt descărcate și verificate.' + (again ? ' Launcherul repornește singur în câteva clipe, ca să apară.' : ' Apar la următoarea pornire.') : (e.error || 'Descărcarea nu s-a terminat.'), e.ok ? '' : 'err');
    loadIntroInfo().then(loadMedia).then((m) => { stRender(); if (again && m && m.choice === 'on' && m.ready) rstPlan(); });
  }
}
$('#dlcancel').addEventListener('click', () => { blip(300, 0.1, 0.04); api('media_cancel').catch(() => {}); });

// ---- settings: clips, music volume, language
function stNote(txt, cls) { const n = $('#st-media-info'); n.textContent = txt; n.className = 'st-note' + (cls ? ' ' + cls : ''); }
function stProgress() {
  const bar = $('#st-bar');
  if ($('#settings').hidden) return;
  bar.hidden = !S.dl;
  if (S.dl) { bar.querySelector('i').style.width = Math.max(0, Math.min(100, S.dlPct || 0)) + '%'; stNote('Se descarcă… ' + Math.round(S.dlPct || 0) + '% · ' + (S.dlLabel || ''), ''); }
}
function stRender() {
  if ($('#settings').hidden) return;
  const m = S.info.media || {}, on = m.choice === 'on', busy = !!(S.dl || m.busy);
  $('#st-media-on').checked = on;
  $('#st-upd-on').checked = S.info.updates !== false;
  $('#st-media-on').disabled = !m.configured;
  const anyFile = (m.files || []).some((f) => f.ready || f.partial || f.wrong_size);
  const partial = (m.files || []).some((f) => f.partial);
  $('#st-dl').hidden = busy || !m.configured || m.ready;
  $('#st-dl').textContent = partial ? 'Reia descărcarea' : 'Descarcă fișierele';
  $('#st-dl').disabled = !!(m.need && !m.enough);
  $('#st-cancel').hidden = !busy;
  $('#st-rm').hidden = busy || !(m.removable !== undefined ? m.removable : anyFile);
  if (!$('#st-rm').classList.contains('sure')) $('#st-rm').textContent = 'Șterge fișierele';
  $('#st-bar').hidden = !busy;
  const stale = (m.stale || []).length > 0;                 // the clip archives of an earlier version: the clips come from YouTube now
  $('#st-stale').hidden = $('#st-stale-rm').hidden = !stale || busy;
  if (stale) $('#st-stale').textContent = 'Clipurile descărcate de versiunea veche (' + m.stale.join(', ') + ', ' + m.stale_h + ') nu mai sunt necesare: clipurile se văd acum direct de pe YouTube. Le poți șterge ca să eliberezi spațiu; până atunci se mai redau de pe calculator.';
  if (busy) { stProgress(); return; }
  const fr = m.free_h ? ' Spațiu liber' + (m.drive ? ' pe ' + m.drive : '') + ': ' + m.free_h + '.' : '';
  if (!m.configured) stNote('Descărcarea muzicii și a graficii nu este disponibilă în această versiune (clipurile se văd de pe YouTube, după ce le permiți).', 'warn');
  else if (m.ready) stNote('Fișierele sunt pe calculator (' + m.total_h + ', în ' + m.dir + ').' + (on ? ' Clipurile se văd la pornire, de pe YouTube.' : ' Alegerea este oprită, deci nu se arată clipurile, muzica și grafica.'), on ? 'ok' : '');
  else if (m.need && !m.enough) stNote('Nu este destul spațiu: ai nevoie de ' + m.need_h + '.' + fr, 'bad');
  else if (m.choice === 'ask') stNote('Încă nu ai ales. Dacă le permiți, se descarcă ' + m.need_h + ' (muzica și grafica), iar clipurile se văd de pe YouTube.' + fr, '');
  else if (on) stNote('Lipsesc fișierele (' + m.need_h + ' de descărcat).' + fr, 'warn');
  else stNote('Oprit: clipurile, muzica și grafica nu se arată, nu se descarcă nimic și nu mă conectez la YouTube. Dacă le permiți, se descarcă ' + m.need_h + '.' + fr, '');
}
async function stOpen() {
  if (intro.on || !$('#settings').hidden) return;
  await loadMedia();
  const v = Math.max(0, Math.min(100, Math.round(S.volume)));
  $('#st-vol').value = v; $('#st-vol-v').textContent = v + '%';
  const sel = $('#st-lang');
  if (!sel.options.length) {
    (S.info.langs || [{ code: 'ro', name: 'Română', ready: true }]).forEach((l) => {
      const o = document.createElement('option');
      o.value = l.code; o.textContent = l.name + (l.ready ? '' : ' (în curând)'); o.disabled = !l.ready;
      sel.appendChild(o);
    });
  }
  sel.value = S.info.lang || 'ro';
  $('#st-rm').classList.remove('sure');
  $('#settings').hidden = false;
  $('#stage').setAttribute('inert', '');
  stRender();
  $('#st-done').focus({ preventScroll: true });
}
function stClose() {
  if ($('#settings').hidden) return;
  $('#settings').hidden = true;
  $('#stage').removeAttribute('inert');
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
}
$('#btn-settings').addEventListener('click', () => { blip(560, 0.1, 0.04); stOpen(); });
$('#st-x').addEventListener('click', stClose);
$('#st-done').addEventListener('click', () => { blip(520, 0.1, 0.04); stClose(); });
$('#st-scrim').addEventListener('pointerdown', stClose);
$('#st-upd-on').addEventListener('change', async (e) => {
  const on = e.target.checked;
  try { await api('set_updates', on); } catch (x) { e.target.checked = !on; return; }
  S.info.updates = on;
  if (!on) { U.mode = 'idle'; updRender(); }
  else { U.asked = false; U.dismissed = false; maybeCheckUpdate(); }
});
let offArmed = 0;
$('#st-media-on').addEventListener('change', async (e) => {
  const want = e.target.checked;
  let denied = null;
  const mm = S.info.media || {};
  if (!want && mm.removable && Date.now() > offArmed) {      // taking the permission back deletes the downloaded files (big, slow to get back): a second flip confirms
    e.target.checked = true;
    offArmed = Date.now() + 6000;
    stNote('Dacă retragi permisiunea, fișierele descărcate (' + (mm.total_h || '') + ') se șterg de pe calculator. Mută comutatorul încă o dată ca să confirmi.', 'warn');
    return;
  }
  offArmed = 0;
  e.target.disabled = true;
  if (want) {
    let r;
    try { r = await api('media_allow'); } catch (x) { r = { started: false, error: x.message }; }
    if (r && r.error) { await loadMedia(); stRender(); stNote(r.error, 'bad'); e.target.checked = false; e.target.disabled = false; return; }
  } else {
    try { denied = await api('media_deny'); } catch (x) { /* shown by the refresh */ }
  }
  await loadIntroInfo(); await loadMedia();
  e.target.disabled = false;
  stRender();
  if (denied && denied.removed && denied.removed.length) stNote('Ai retras permisiunea: am șters ' + denied.removed.length + ' fișier(e) descărcate. Le poți descărca din nou dacă permiți.', 'ok');
});
$('#st-dl').addEventListener('click', async () => {
  let r;
  try { r = await api('media_allow'); } catch (x) { r = { started: false, error: x.message }; }
  await loadIntroInfo(); await loadMedia(); stRender();
  if (r && r.error) stNote(r.error, 'bad');
});
$('#st-cancel').addEventListener('click', () => { api('media_cancel').catch(() => {}); });
$('#st-stale-rm').addEventListener('click', async () => {
  let r;
  try { r = await api('media_clean_stale'); } catch (x) { r = { ok: false, error: x.message }; }
  await loadIntroInfo(); await loadMedia(); stRender();
  if (r && r.ok) say('Am șters clipurile vechi' + (r.removed && r.removed.length ? ' (' + r.removed.join(', ') + ')' : '') + '. Clipurile se văd acum de pe YouTube.');
  else stNote((r && r.error) || 'Nu am putut șterge clipurile vechi.', 'bad');
});
let sureTimer = 0;
$('#st-rm').addEventListener('click', async () => {
  const b = $('#st-rm');
  if (!b.classList.contains('sure')) {                 // two presses: the files are big and take long to get back
    b.classList.add('sure'); b.textContent = 'Sigur? Apasă încă o dată';
    clearTimeout(sureTimer);
    sureTimer = setTimeout(() => { b.classList.remove('sure'); b.textContent = 'Șterge fișierele'; }, 4000);
    return;
  }
  clearTimeout(sureTimer);
  b.classList.remove('sure');
  let r;
  try { r = await api('media_remove'); } catch (x) { r = { ok: false, error: x.message }; }
  await loadIntroInfo(); await loadMedia(); stRender();
  if (r && r.ok) stNote('Am șters ' + (r.removed || []).length + ' fișier(e). Le poți descărca din nou oricând.', 'ok');
  else stNote((r && r.error) || 'Nu am putut șterge fișierele.', 'bad');
});
$('#st-reset').addEventListener('click', async () => {      // start over: the terms and the question about the clips come back, nothing is deleted
  let r;
  try { r = await api('reset_choices'); } catch (x) { r = { ok: false, error: x.message }; }
  if (!r || !r.ok) { stNote((r && r.error) || 'Nu am putut porni din nou alegerile.', 'bad'); return; }
  stClose();
  await loadIntroInfo(); await loadMedia();
  introStart(false);
});
let volSaved = 0;
$('#st-vol').addEventListener('input', (e) => {
  const v = +e.target.value;
  S.volume = v; $('#st-vol-v').textContent = v + '%';
  volume();
  clearTimeout(volSaved);
  volSaved = setTimeout(() => api('set_volume', v).catch(() => {}), 250);
});
$('#st-lang').addEventListener('change', async (e) => {
  let ok = false;
  try { ok = await api('set_lang', e.target.value); } catch (x) { /* ignore */ }
  if (ok) S.info.lang = e.target.value; else e.target.value = S.info.lang || 'ro';
});

// ---- the two drawers under the logo (TYPE-MOON on the web, the anime series and films). The page only sends the KEY of a link.
const LINK_ICON = { tm_site: ['i-globe', 24], tm_x: ['i-x', 24], tm_yt: ['i-yt', 24], fsn_x: ['i-x', 24], anime06: ['e-tv', 56], ubw: ['e-ubw', 56], hf: ['e-hf', 56] };
const SVGNS = 'http://www.w3.org/2000/svg';
function svgOf(id, vb, cls) {
  const s = document.createElementNS(SVGNS, 'svg'), u = document.createElementNS(SVGNS, 'use');
  s.setAttribute('viewBox', '0 0 ' + vb + ' ' + vb); s.setAttribute('aria-hidden', 'true');
  if (cls) s.setAttribute('class', cls);
  u.setAttribute('href', '#' + id);
  s.appendChild(u);
  return s;
}
function linkArt(l) { return (S.linkArt && S.linkArt[l.key]) || ''; }
// the items of one drawer; the logos of the anime and films are TYPE-MOON's: they appear only while the permission for the artwork is on
function fillDrawer(dr) {
  const links = S.info.links || [];
  const list = dr.querySelector('.dr-list');
  list.textContent = '';
  links.filter((l) => l.group === dr.dataset.group).forEach((l, i) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'dr-item'; b.dataset.key = l.key; b.style.setProperty('--i', i);
    b.title = l.label + ' · ' + l.note + ' (se deschide în browser)';
    const ico = document.createElement('span'); ico.className = 'dr-ico';
    const art = linkArt(l);
    if (art) { const im = document.createElement('img'); im.alt = ''; im.src = '../assets/' + art + '?v=' + (S.artV || 0); ico.classList.add('art'); ico.appendChild(im); }
    else { const ic = LINK_ICON[l.key] || ['i-globe', 24]; ico.appendChild(svgOf(ic[0], ic[1])); }
    const txt = document.createElement('span'); txt.className = 'dr-txt';
    const t = document.createElement('b'); t.textContent = l.label;
    const n = document.createElement('small'); n.textContent = l.note;
    txt.append(t, n);
    const go = svgOf('i-go', 24, 'dr-go');
    go.innerHTML = '<path d="M7 17L17 7M9 7h8v8"/>';
    b.append(ico, txt, go);
    b.addEventListener('click', () => openLink(l));
    list.appendChild(b);
  });
}
// the three small pictures on the tab "Anime și filme": the launcher's own glyphs, or TYPE-MOON's logos while the permission for the artwork is on
function fillMini() {
  const mini = document.querySelector('#dr-anime .dr-mini');
  if (!mini) return;
  const keys = [['anime06', 'e-tv'], ['ubw', 'e-ubw'], ['hf', 'e-hf']];
  const arts = keys.map(([k]) => (S.linkArt || {})[k]);
  mini.textContent = '';
  mini.classList.toggle('art', arts.every(Boolean));
  keys.forEach(([k, sym], i) => {
    if (arts.every(Boolean)) { const im = document.createElement('img'); im.alt = ''; im.src = '../assets/' + arts[i] + '?v=' + (S.artV || 0); mini.appendChild(im); }
    else mini.appendChild(svgOf(sym, 56));
  });
}
function refreshDock() { document.querySelectorAll('.drawer').forEach(fillDrawer); fillMini(); }
function renderDock() {
  fillMini();
  document.querySelectorAll('.drawer').forEach((dr) => {
    fillDrawer(dr);
    const tab = dr.querySelector('.dr-tab');
    const sync = () => tab.setAttribute('aria-expanded', String(dr.matches(':hover, :focus-within, .open')));
    ['mouseenter', 'mouseleave', 'focusin', 'focusout'].forEach((ev) => dr.addEventListener(ev, () => setTimeout(sync, 0)));
    tab.addEventListener('click', () => {
      const open = !dr.classList.contains('open');
      document.querySelectorAll('.drawer.open').forEach((d) => d.classList.remove('open'));
      dr.classList.toggle('open', open);
      sync();
    });
  });
}
document.addEventListener('pointerdown', (e) => {
  if (e.target.closest && e.target.closest('.drawer')) return;
  document.querySelectorAll('.drawer.open').forEach((d) => d.classList.remove('open'));
}, true);
async function openLink(l) {
  blip(700, 0.1, 0.04);
  let r;
  try { r = await api('open_link', l.key); } catch (e) { r = { ok: false, error: e.message }; }
  if (r && r.ok) say('Deschid „' + l.label + '” în browserul tău.\n(' + l.note + ')');
  else say((r && r.error) || 'Nu am putut deschide link-ul.', 'err');
}

// ---- a ripple where a button is pressed
const RIPPLE = '.choice, .ctl button, #browse, .dr-tab, .dr-item, #in-ok, #in-reject, #md-allow, #md-deny, .st-card button, #fix, #locbtn, #dlcancel';
document.addEventListener('pointerdown', (e) => {
  const el = e.target.closest && e.target.closest(RIPPLE);
  if (!el || el.disabled || REDUCED) return;
  const r = el.getBoundingClientRect(), k = (el.offsetWidth ? r.width / el.offsetWidth : 1) || 1;
  const d = Math.max(r.width, r.height) * 2 / k;
  const i = document.createElement('i');
  i.className = 'rip';
  i.style.cssText = 'left:' + ((e.clientX - r.left) / k) + 'px;top:' + ((e.clientY - r.top) / k) + 'px;width:' + d + 'px;height:' + d + 'px';
  el.appendChild(i);
  setTimeout(() => i.remove(), 650);
}, true);

// ------------------------------------------------------------------ wiring
$('#btn-install').addEventListener('click', () => { blip(520, 0.12, 0.05); job('install'); });
$('#btn-uninstall').addEventListener('click', () => { blip(520, 0.12, 0.05); job('uninstall'); });
$('#btn-play').addEventListener('click', () => { blip(520, 0.12, 0.05); play(Date.now() - S.localeAsk < 15000); });
$('#locbtn').addEventListener('click', localeButton);
$('#browse').addEventListener('click', browse);
$('#fix').addEventListener('click', fixGame);
$('#btn-mute').addEventListener('click', () => setMuted(!S.muted, true));
let replayAsk = false;
$('#btn-intro').addEventListener('click', () => {
  if (intro.on || replayAsk) return;
  replayAsk = true;                                      // the list of videos is read again first (files may have been added since the start)
  api('intro_info').then((i) => { if (i && typeof i === 'object') S.info.intro = i; }).catch(() => {}).then(() => {
    replayAsk = false;
    if (intro.on) return;
    if ((S.info.intro || {}).media === 'off') say('Clipurile promoționale sunt oprite, așa că revezi doar logo-ul și termenii. Le poți permite din Setări (rotița din colț).');
    introStart(true);
  });
});
$('#opt-intro').addEventListener('change', (e) => { (S.info.intro || (S.info.intro = {})).enabled = e.target.checked; api('set_intro', e.target.checked).catch(() => {}); });
$('#opt-close').addEventListener('change', (e) => { S.closeOnPlay = e.target.checked; api('set_close_on_play', e.target.checked).catch(() => {}); });
$('#btn-min').addEventListener('click', () => api('minimize').catch(() => {}));
$('#btn-close').addEventListener('click', async () => { try { await api('close'); } catch (e) { /* ignore */ } window.close(); });
$('#path').addEventListener('change', async () => {
  const v = $('#path').value.trim();
  if (!v) return;
  try { applyGame(await api('select_game', v), true); } catch (e) { say('Nu pot verifica folderul.', 'err'); }
});
addEventListener('focus', () => { if (!S.busy && S.folder) refresh(false).then(loadLocale); });

// ------------------------------------------------------------------ updates: a small banner, only when GitHub has a program that differs from this one
const U = { mode: 'idle', tag: '', size: '', pct: 0, err: '', asked: false, checking: false, dismissed: false };
function updRender() {
  const box = $('#upd');
  if (!box) return;
  box.hidden = U.mode === 'idle';
  box.classList.toggle('bad', U.mode === 'bad');
  const go = $('#upd-go'), t = $('#upd-t');
  $('#upd-bar').hidden = U.mode !== 'busy';
  go.hidden = $('#upd-x').hidden = U.mode === 'busy' || U.mode === 'done';
  go.disabled = !!(S.busy || S.dl);                                   // not while the installer or the clips download is running
  go.title = go.disabled ? 'Așteaptă să se termine instalarea sau descărcarea în curs.' : '';
  if (U.mode === 'offer') { t.textContent = 'Versiune nouă' + (U.tag ? ': ' + U.tag : '') + (U.size ? ' · ' + U.size : ''); go.textContent = 'Actualizează'; }
  else if (U.mode === 'busy') { t.textContent = 'Se descarcă versiunea nouă… ' + Math.round(U.pct) + '%'; $('#upd-bar i').style.width = Math.max(0, Math.min(100, U.pct)) + '%'; }
  else if (U.mode === 'done') t.textContent = 'Repornesc cu versiunea nouă…';
  else if (U.mode === 'bad') { t.textContent = 'Nu am putut actualiza'; go.textContent = 'Deschide pagina'; }
  box.title = U.mode === 'bad' ? U.err : t.textContent;
}
async function maybeCheckUpdate() {
  if (U.asked || U.checking || U.mode === 'busy' || S.info.updates === false || !TOKEN && !(window.pywebview && window.pywebview.api)) return;
  U.checking = true;
  try {
    const r = await api('update_check');
    if (r.state !== 'wait') U.asked = true;                          // 'wait' = the terms are not confirmed yet: ask again when the intro ends
    if (r.state === 'available' && !U.dismissed) { U.mode = 'offer'; U.tag = r.tag || ''; U.size = r.size_h || ''; }
    else if (U.mode === 'offer') U.mode = 'idle';
  } catch (e) { U.asked = true; }                                    // never a problem for the person: no banner
  U.checking = false;
  updRender();
}
function onUpdateEvent(e) {
  if (e.kind === 'start') { U.mode = 'busy'; U.pct = 0; }
  else if (e.kind === 'progress') { U.mode = 'busy'; U.pct = e.pct || 0; }
  else if (e.kind === 'done') {
    if (e.ok) { U.mode = 'done'; say('Versiunea nouă e pornită. Închid această fereastră.'); }
    else { U.mode = 'bad'; U.err = e.error || 'Nu am putut actualiza.'; say(U.err + ' Poți deschide pagina cu versiunile și o descarci de acolo.', 'err'); }
  }
  updRender();
}
$('#upd-x').addEventListener('click', () => { U.dismissed = true; U.mode = 'idle'; updRender(); });
$('#upd-go').addEventListener('click', async () => {
  if (U.mode === 'bad') {
    let r; try { r = await api('update_page'); } catch (e) { r = { ok: false, error: e.message }; }
    say(r && r.ok ? 'Am deschis pagina versiunilor în browser.' : ((r && r.error) || 'Nu am putut deschide pagina.'), r && r.ok ? '' : 'err');
    return;
  }
  if (U.mode !== 'offer') return;
  blip(520, 0.12, 0.05);
  $('#upd-go').disabled = true;
  let r;
  try { r = await api('update_apply'); } catch (e) { r = { started: false, error: e.message }; }
  if (r && r.started) { U.mode = 'busy'; U.pct = 0; }
  else { U.mode = r && r.page ? 'bad' : 'offer'; U.err = (r && r.error) || 'Nu am putut actualiza.'; say(U.err, 'err'); }
  updRender();
});

// ------------------------------------------------------------------ after the download the launcher starts over by itself
// A fresh start is what shows everything (the clips at the intro, the music, the artwork), so the person does not have to close the window and open it
// again. A short countdown with a way out comes first; nothing is cut short: the restart waits while the installer, the intro or a download runs.
const R = { mode: 'idle', end: 0, timer: 0, err: '', tries: 0 };
const RESTART_SECS = 6;
function rstRender() {
  const box = $('#rst');
  box.hidden = R.mode === 'idle';
  box.classList.toggle('bad', R.mode === 'bad');
  const t = $('#rst-t'), go = $('#rst-go'), x = $('#rst-x');
  go.hidden = R.mode !== 'count';
  x.hidden = R.mode === 'busy';
  x.textContent = R.mode === 'bad' ? 'Închide' : 'Anulează';
  $('#rst-bar').hidden = R.mode !== 'count';
  if (R.mode === 'wait') t.textContent = 'Descărcarea s-a terminat. Repornesc launcherul imediat ce se termină ce e în curs.';
  else if (R.mode === 'count') {
    const left = Math.max(0, Math.ceil((R.end - performance.now()) / 1000));
    t.textContent = 'Descărcarea s-a terminat. Repornesc launcherul în ' + left + ' s, ca să apară clipurile, muzica și grafica.';
    $('#rst-bar i').style.width = Math.max(0, Math.min(100, 100 * (R.end - performance.now()) / (RESTART_SECS * 1000))) + '%';
  } else if (R.mode === 'busy') t.textContent = 'Repornesc launcherul… Fereastra aceasta se închide singură.';
  else if (R.mode === 'bad') t.textContent = R.err || 'Nu am putut reporni launcherul. Închide-l și deschide-l tu.';
}
function rstFree() { return !S.busy && !S.dl && !intro.on && U.mode !== 'busy'; }
function rstTick() {
  clearTimeout(R.timer);
  if (R.mode === 'wait' && rstFree()) { R.mode = 'count'; R.end = performance.now() + RESTART_SECS * 1000; }
  if (R.mode === 'count') {
    if (!rstFree()) { R.mode = 'wait'; }                 // the person started something meanwhile: the countdown begins again afterwards
    else if (performance.now() >= R.end) { rstGo(); return; }
  }
  if (R.mode === 'wait' || R.mode === 'count') { rstRender(); R.timer = setTimeout(rstTick, R.mode === 'count' ? 200 : 500); }
}
function rstPlan() {
  if (S.info.auto_restart === false || R.mode !== 'idle' || !(TOKEN || (window.pywebview && window.pywebview.api))) return;
  R.mode = 'wait'; R.tries = 0;
  rstTick();
}
async function rstGo() {
  clearTimeout(R.timer);
  if (!rstFree()) { R.mode = 'wait'; rstTick(); return; }
  R.mode = 'busy'; rstRender();
  let r;
  try { r = await api('restart'); } catch (e) { r = { started: false, error: e.message }; }
  if (r && r.started) { stopMusic(); say('Repornesc launcherul… Fereastra aceasta se închide singură.'); return; }
  if (R.tries++ < 20) { R.mode = 'wait'; rstTick(); return; }    // the back end was still busy for a moment: try again
  R.mode = 'bad'; R.err = (r && r.error) || 'Nu am putut reporni launcherul. Închide-l și deschide-l tu.';
  rstRender(); say(R.err, 'err');
}
function onRestartEvent(e) {
  if (e.kind !== 'done') return;
  if (e.ok) { R.mode = 'busy'; }
  else { R.mode = 'bad'; R.err = e.error || 'Nu am putut reporni launcherul.'; say(R.err, 'err'); }
  rstRender();
}
$('#rst-go').addEventListener('click', () => { if (R.mode === 'count') { blip(520, 0.12, 0.05); rstGo(); } });
$('#rst-x').addEventListener('click', () => {
  if (R.mode === 'busy') return;
  const was = R.mode;
  clearTimeout(R.timer); R.mode = 'idle'; rstRender();
  if (was !== 'bad') say('Bine, rămân pornit. Clipurile, muzica și grafica apar complet la următoarea pornire.');
});

async function boot() {
  await ready();
  setInterval(() => api('ping').catch(() => {}), 4000);
  api('ping').catch(() => {});
  S.info = await api('info');
  document.title = S.info.title;
  $('#ver').textContent = S.info.version;
  S.muted = !!S.info.music_muted;
  S.closeOnPlay = S.info.close_on_play !== false;
  S.locale = S.info.locale;
  $('#opt-close').checked = S.closeOnPlay;
  S.volume = Number.isFinite(+S.info.volume) ? +S.info.volume : 100;
  S.linkArt = {}; S.artV = S.info.art_v;
  (S.info.links || []).forEach((l) => { if (l.art) S.linkArt[l.key] = l.art; });
  renderDock();
  const I = S.info.intro || {};
  const atStart = !I.notice_ok || I.media === 'ask' || I.media_missing || I.enabled !== false;   // the intro (logo first) is going to show
  applyArt(S.info.art, S.info.art_v, atStart);
  $('#opt-intro').checked = I.enabled !== false;
  // the terms always come first (until they are confirmed); then, once, the question about the promotional clips
  if (atStart) introStart(false, I.notice_ok && I.enabled === false ? 'media' : '');
  else { $('#intro').hidden = true; $('#stage').removeAttribute('inert'); }
  document.body.classList.toggle('muted', S.muted);
  S.info.options.forEach((c) => { if (pickable(c)) S.picked.add(c.id); });
  renderNotes();
  renderFolder();
  renderComps();
  renderButtons();
  say('Caut jocul tău…');
  // skip anything this process said before the page was (re)loaded
  try { (await api('events', 0)).forEach((e) => { S.last = Math.max(S.last, e.i); }); } catch (e) { /* none */ }
  poll();
  let g;
  try { g = await api('detect_game'); } catch (e) { g = { ok: false, folder: '', reason: 'Nu am găsit jocul singur.', components: [] }; }
  applyGame(g, true);
  afterLogo(initMusic);                            // decoding the track is heavy: not while the logo plays
  setTimeout(() => { if (!intro.on) maybeCheckUpdate(); }, 2500);      // after the intro (introEnd asks too)
}
boot().catch((e) => { $('#intro').hidden = true; $('#stage').removeAttribute('inert'); say('Eroare la pornire: ' + e.message, 'err'); });
setTimeout(() => { if (!S.info) $('#intro').hidden = true; }, 15000);   // never leave the intro up when the program does not answer
})();
