/* show any script error on screen (and in the upload box), instead of failing silently */
window.addEventListener('error', e => { try { const m = `Something broke on this page: ${e.message} (${(e.filename || '').split('/').pop()}:${e.lineno}). Press Ctrl+F5; if it stays, send this message.`;
  const u = document.querySelector('#upErr'); if (u && !document.querySelector('#upOverlay').hidden){ u.textContent = m; u.hidden = false; }
  const t = document.createElement('div'); t.setAttribute('role', 'alert'); t.textContent = m;
  t.style.cssText = 'position:fixed;left:50%;bottom:20px;transform:translateX(-50%);z-index:9999;max-width:80vw;background:#7f1d1d;color:#fff;padding:10px 14px;border-radius:10px;font:13px system-ui';
  document.body.appendChild(t); setTimeout(() => t.remove(), 15000);
  const rb = document.querySelector('#upReport'); if (rb) rb.hidden = false;
  fetch('/api/client-error', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({message: String(e.message), where: `${(e.filename || '').split('/').pop()}:${e.lineno}`})}).catch(() => {}); } catch {} });
async function copyReport(btn){
  try { const t = await (await fetch('/api/diagnostics')).text();
    try { await navigator.clipboard.writeText(t); btn.textContent = 'Copied. Paste it to Claude.'; }
    catch { const w = window.open('', '_blank'); w.document.body.innerText = t; btn.textContent = 'Report opened in a new tab: copy it from there.'; }
  } catch (err){ btn.textContent = 'The app is not answering. Is the start.bat window open?'; }
}
/* Infinity Content OS · Founder Edit studio.
   The cursor is driven by real job events streamed from the local worker (SSE).
   Finished projects replay instantly; live jobs are animated step by step. */
(() => {
const $ = s => document.querySelector(s);
const app = $('#app'), cur = $('#cursor'), ghost = $('#ghost');
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const fmt = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60); return `${m}:${(t - m*60).toFixed(1).padStart(4, '0')}`; };

let view = 'founder';
let workerPaused = false, curX = 640, curY = 320, energy = 0, speed = 1, fast = false;
let gen = 0, curGen = 0;            // bumps when the user switches project, aborting stale animations
let sel = null;                      // {id, jobId, es, srcDur, outDur, segments, words}
let brands = [], projects = [], userPicked = false;
const ABORT = Symbol('abort');

/* ---------------- primitives ---------------- */
function guard(){ if (curGen !== gen) throw ABORT; }
async function wait(ms){ guard(); if (fast) return; await sleep(ms / speed); guard(); }
function posOf(el, fx = .5, fy = .5){ const r = el.getBoundingClientRect(), a = app.getBoundingClientRect(); return {x: r.left - a.left + r.width*fx, y: r.top - a.top + r.height*fy}; }
/* glide/tap move the shared Infinity cursor; they do nothing for elements in a hidden tab */
const visible = el => !!(el && el.offsetParent);
async function glide(el, fx = .5, fy = .5, spd = 1){
  if (!visible(el)) return false;
  const pnl = el.closest('.panel');
  document.querySelectorAll('.panel.focus').forEach(x => { if (x !== pnl) x.classList.remove('focus'); });
  if (pnl) pnl.classList.add('focus');
  const p = posOf(el, fx, fy), d = Math.hypot(p.x - curX, p.y - curY);
  const dur = Math.min(1000, 240 + d*.8) / spd;
  const tr = `transform ${dur}ms cubic-bezier(.45,.05,.2,1)`;
  cur.style.transition = tr; ghost.style.transition = tr;
  cur.style.transform = `translate(${p.x}px,${p.y}px)`; ghost.style.transform = `translate(${p.x+12}px,${p.y+10}px)`;
  curX = p.x; curY = p.y; await sleep(dur + 40); return true;
}
async function tap(){
  spike(1); cur.classList.add('down');
  const r = document.createElement('div'); r.className = 'ripple'; r.style.left = curX + 'px'; r.style.top = curY + 'px';
  app.appendChild(r); setTimeout(() => r.remove(), 600);
  await sleep(150); cur.classList.remove('down'); await sleep(90);
}
async function moveTo(el, fx, fy){
  guard(); if (!el) return;
  if (fast || !visible(el)){ const pnl = el.closest('.panel'); if (pnl && visible(el)) pnl.classList.add('focus'); return; }
  await glide(el, fx, fy, speed); guard();
}
async function click(){
  if (fast || view !== 'founder') return; spike(1); cur.classList.add('down');
  const r = document.createElement('div'); r.className = 'ripple'; r.style.left = curX + 'px'; r.style.top = curY + 'px';
  app.appendChild(r); setTimeout(() => r.remove(), 600);
  await wait(150); cur.classList.remove('down'); await wait(90);
}
function say(t){ $('#curTxt').textContent = '· ' + t; }
function setStatus(t, cls, force){
  if (view !== 'founder' && !force) return;
  $('#statusTxt').textContent = t;
  const p = $('#agentPill'); const c = workerPaused ? 'paused' : cls || '';
  p.className = 'agent-pill' + (c ? ' ' + c : '');
  p.querySelector('b').textContent = workerPaused ? 'Agent paused' : cls === 'done' ? (view === 'founder' ? 'Edit finished' : 'Infinity is done') : cls === 'wait' ? 'Needs attention' : cls === 'idle' ? 'Infinity is ready' : 'Infinity is working';
}
function istNow(){ return new Intl.DateTimeFormat('en-GB', {timeZone:'Asia/Kolkata', hour:'2-digit', minute:'2-digit'}).format(new Date()); }
function log(html, kind){ const l = $('#log'); const d = document.createElement('div'); d.className = 'll' + (kind ? ' ' + kind : ''); d.innerHTML = `<time>${istNow()}</time><span>${html}</span>`; l.prepend(d); while (l.children.length > 40) l.lastChild.remove(); }
function toast(html){ document.querySelectorAll('.toast').forEach(t => t.remove()); const t = document.createElement('div'); t.className = 'toast'; t.innerHTML = html; document.body.appendChild(t); setTimeout(() => t.remove(), 4200); }
function setBar(el, pct){ el.style.width = Math.max(0, Math.min(100, pct)) + '%'; }
function chip(label){ if ([...$('#skillchips').children].some(c => c.textContent === label)) return; const c = document.createElement('span'); c.className = 'skillchip'; c.textContent = label; $('#skillchips').appendChild(c); }
function file(name){ return `/files/${sel.id}/${encodeURIComponent(name)}`; }
async function api(path, opts){ const r = await fetch(path, opts); if (!r.ok){ let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); } return r.json(); }

/* ---------------- ambient motion (same as the approved prototype) ---------------- */
function spike(a){ energy = Math.min(1.4, energy + a); }
function bgfx(){
  const c = $('#bgfx'), x = c.getContext('2d'); let w, h; const dpr = Math.min(2, devicePixelRatio || 1);
  const P = Array.from({length:80}, () => ({x:Math.random(), y:Math.random(), v:.00012 + Math.random()*.00035, r:Math.random()*1.3 + .3, t:Math.random()*6}));
  const rs = () => { w = innerWidth; h = innerHeight; c.width = w*dpr; c.height = h*dpr; x.setTransform(dpr,0,0,dpr,0,0); };
  rs(); addEventListener('resize', rs);
  const fr = ts => {
    const t = ts/1000; x.clearRect(0,0,w,h);
    for (const [bx, by, col, a] of [[.2 + .07*Math.sin(t*.07), .28 + .06*Math.cos(t*.05), '77,141,255', .11], [.8 + .05*Math.cos(t*.06), .72 + .07*Math.sin(t*.08), '143,118,255', .12], [.55 + .1*Math.sin(t*.045), .05, '98,227,232', .05]]){
      const g = x.createRadialGradient(bx*w, by*h, 0, bx*w, by*h, Math.max(w,h)*.45); g.addColorStop(0, `rgba(${col},${a})`); g.addColorStop(1, `rgba(${col},0)`); x.fillStyle = g; x.fillRect(0,0,w,h);
    }
    for (const p of P){ p.y -= p.v; if (p.y < -.02){ p.y = 1.02; p.x = Math.random(); } x.fillStyle = `rgba(190,200,255,${.2 + .25*Math.sin(t*1.3 + p.t)})`; x.beginPath(); x.arc(p.x*w, p.y*h, p.r, 0, 7); x.fill(); }
    if (!reduceMotion) requestAnimationFrame(fr);
  };
  requestAnimationFrame(fr);
}
function trail(){
  const c = $('#trail'), x = c.getContext('2d'), pts = []; const dpr = Math.min(2, devicePixelRatio || 1);
  new ResizeObserver(() => { c.width = app.clientWidth*dpr; c.height = app.clientHeight*dpr; c.style.width = app.clientWidth + 'px'; c.style.height = app.clientHeight + 'px'; x.setTransform(dpr,0,0,dpr,0,0); }).observe(app);
  const fr = () => {
    const r = cur.getBoundingClientRect(), a = app.getBoundingClientRect(); const px = r.left - a.left + 3, py = r.top - a.top + 3;
    pts.push([px, py]); if (pts.length > 24) pts.shift();
    x.clearRect(0, 0, c.width, c.height);
    for (let i = 1; i < pts.length; i++){ const k = i/pts.length; x.strokeStyle = `rgba(150,128,255,${k*.6})`; x.lineWidth = k*5; x.lineCap = 'round'; x.beginPath(); x.moveTo(...pts[i-1]); x.lineTo(...pts[i]); x.stroke(); }
    const g = x.createRadialGradient(px, py, 0, px, py, 80); g.addColorStop(0, 'rgba(143,118,255,.2)'); g.addColorStop(1, 'rgba(143,118,255,0)'); x.fillStyle = g; x.fillRect(px-80, py-80, 160, 160);
    requestAnimationFrame(fr);
  };
  if (!reduceMotion) requestAnimationFrame(fr);
}
function pulse(){
  const c = $('#pulse'), x = c.getContext('2d'), W = 120, H = 28; c.width = W*2; c.height = H*2; x.scale(2,2);
  const vals = new Array(64).fill(0); let ph = 0;
  setInterval(() => {
    const busy = sel && sel.live && !workerPaused;
    ph += .35; energy *= .9; const base = busy ? .14 : .02;
    vals.push(Math.max(-1, Math.min(1, Math.sin(ph)*base*.6 + (Math.random() - .5)*base + (Math.random() > .5 ? 1 : -1)*energy*.85))); vals.shift();
    x.clearRect(0,0,W,H); const g = x.createLinearGradient(0,0,W,0); g.addColorStop(0, 'rgba(77,141,255,0)'); g.addColorStop(.55, '#4D8DFF'); g.addColorStop(1, '#C9BBFF');
    x.strokeStyle = g; x.lineWidth = 1.5; x.shadowColor = '#8F76FF'; x.shadowBlur = 6; x.beginPath();
    vals.forEach((y, i) => { const px = i/(vals.length-1)*W, py = H/2 - y*H*.42; i ? x.lineTo(px, py) : x.moveTo(px, py); }); x.stroke();
  }, 40);
}
function setMeters(on){ const l = on ? .35 + Math.random()*.5 : 0, r = on ? .3 + Math.random()*.5 : 0; $('#mL').style.height = (100 - l*100) + '%'; $('#mR').style.height = (100 - r*100) + '%'; }

/* ---------------- static UI ---------------- */
const ICONS = {
  founder: '<path d="M2.5 4.5h7v7h-7zM9.5 7l4-2v6l-4-2"/>',
  script: '<path d="M3 2.5h7l3 3v8H3zM5.5 7h5M5.5 9.5h5M5.5 12h3"/>',
  video: '<path d="M8 1.8l1.5 3.6 3.7.4-2.8 2.5.8 3.7L8 10.1 4.8 12l.8-3.7L2.8 5.8l3.7-.4z"/>',
  planner: '<rect x="2.5" y="3.5" width="11" height="10" rx="1.5"/><path d="M2.5 6.5h11M5.5 2v3M10.5 2v3"/>',
  costs: '<circle cx="8" cy="8" r="5.5"/><path d="M6 6h4M6 8h4M8 8l-2 3"/>',
  settings: '<circle cx="8" cy="8" r="2"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4"/>',
};
const NAV = [
  ['Create', [['Founder Edit', 'founder'], ['Script Studio', 'script'], ['AI Video Studio', 'video']]],
  ['Plan', [['Planner & Review', 'planner']]],
  ['System', [['Costs & Budget', 'costs'], ['Settings', 'settings']]],
];
const TITLES = {founder:'Founder Edit', script:'Script Studio', video:'AI Video Studio', planner:'Planner & Review', costs:'Costs & Budget', settings:'Settings'};
function buildNav(){
  const nav = $('#nav');
  for (const [grp, items] of NAV){
    const l = document.createElement('div'); l.className = 'nav-label'; l.textContent = grp; nav.appendChild(l);
    for (const [name, key] of items){
      const b = document.createElement('button'); b.type = 'button'; b.dataset.view = key;
      b.innerHTML = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round">${ICONS[key]}</svg><span>${name}</span><i class="live-dot" hidden></i>`;
      b.addEventListener('click', () => showView(key));
      nav.appendChild(b);
    }
  }
}
function showView(key){
  if (!TITLES[key]) key = 'founder';
  view = key;
  document.querySelectorAll('.view').forEach(v => v.hidden = v.dataset.view !== key);
  document.querySelectorAll('#nav button').forEach(b => b.classList.toggle('on', b.dataset.view === key));
  $('#crumbTitle').textContent = TITLES[key];
  document.querySelectorAll('.only-founder').forEach(x => x.hidden = key !== 'founder');
  document.querySelectorAll('.panel.focus').forEach(x => x.classList.remove('focus'));
  if (location.hash !== '#' + key) history.replaceState(null, '', '#' + key);
  if (key === 'founder') setStatus(sel ? (sel.live ? 'Following the live edit' : 'Showing an edit') : 'Upload founder footage to start', sel && sel.live ? '' : 'idle');
  dispatchEvent(new CustomEvent('icos:view', {detail: key}));
}
function liveDot(key, on){ const d = document.querySelector(`#nav button[data-view="${key}"] .live-dot`); if (d) d.hidden = !on; }
function idleScreen(msg){ $('#screen').innerHTML = `<div class="idle2"><div class="core"></div><span>${esc(msg)}</span><div class="dots"><i></i><i></i><i></i></div></div>`; $('#segs').innerHTML = ''; }
function ruler(total){
  const t = $('#ticks'); t.innerHTML = ''; if (!total) return;
  const step = total > 90 ? 15 : total > 40 ? 10 : 5;
  for (let s = 0; s <= total + .01; s += step){ const k = document.createElement('span'); k.className = 'tk'; k.style.left = (s/total*100) + '%'; k.style.transform = s === 0 ? 'none' : 'translateX(-50%)'; k.textContent = s + 's'; t.appendChild(k); }
}
function resetPanels(p){
  $('#scriptSub').textContent = p ? `${p.title} · ${p.brand_name}` : 'No project selected';
  $('#brief').innerHTML = ''; $('#words').innerHTML = ''; $('#wordLbl').textContent = '0 words'; $('#beatLbl').textContent = '';
  $('#hookbox').innerHTML = '<span class="note">The first sentence you say is scored as the hook once the transcript is ready.</span>';
  $('#skillchips').innerHTML = ''; $('#segsum').innerHTML = ''; $('#savedTag').textContent = '—';
  $('#scenes').innerHTML = '<div class="empty">Segments appear after the cut plan.</div>';
  ['lSRC','lV1','lZM','lCC','lA1','lEND'].forEach(id => $('#'+id).innerHTML = '');
  $('#ticks').innerHTML = ''; $('#playhead').style.display = 'none'; $('#tc').textContent = '00:00.0 / 00:00.0';
  idleScreen(p ? 'Waiting for the worker' : 'Upload founder footage to start');
  $('#pvScene').textContent = '—'; $('#pvTime').textContent = '0.0 s';
  $('#rLbl').textContent = 'Render idle'; $('#rPct').textContent = '0%'; setBar($('#rBar'), 0); $('#rBar').parentElement.classList.remove('ok');
  $('#qa').innerHTML = ''; $('#qaTag').textContent = 'Pending'; $('#qaTag').className = 'tag';
  $('#btnPlay').disabled = true; for (const dl of [$('#btnExport'), $('#btnExportAll')]){ dl.href = '#'; dl.removeAttribute('download'); dl.setAttribute('aria-disabled', 'true'); }
  $('#btnRender').disabled = !(p && p.job && ['done','failed','cancelled'].includes(p.job.status));
}
function addClip(lane, start, dur, total, cls, html){ const c = document.createElement('div'); c.className = 'clip ' + cls; c.style.left = (start/total*100) + '%'; c.style.width = `calc(${dur/total*100}% - 2px)`; c.innerHTML = html; lane.appendChild(c); return c; }
function wave(n, seed, amp){ let x = seed, d = ''; for (let i = 0; i < n; i++){ x = (x*9301 + 49297) % 233280; const h = (x/233280)*amp + 2; d += `M${i*2+1} ${13-h/2}v${h}`; } return `<svg viewBox="0 0 ${n*2} 26" preserveAspectRatio="none"><path d="${d}" stroke="currentColor" stroke-width="1.1"/></svg>`; }

/* ---------------- event handlers ---------------- */
const H = {
  async job_started(d){ setStatus('Starting the edit'); say('starting'); log(`Started editing <b>${esc(d.title)}</b> for ${esc(d.brand)}`); },
  async recovered(d){ log(esc(d.message), 'warn'); },
  async probed(d){
    sel.srcDur = d.duration; say('reading footage');
    await moveTo($('#brief'), .3, .5);
    const items = [['File', d.file], ['Length', fmt(d.duration)], ['Source', `${d.width}×${d.height} · ${Math.round(d.fps)} fps`], ['Output', '1080×1920 · 9:16']];
    for (const [k, v] of items){ const s = document.createElement('span'); s.className = 'kv'; s.innerHTML = `<i>${k}</i>${esc(v)}`; $('#brief').appendChild(s); await wait(120); }
    log(`Read ${esc(d.file)} · ${fmt(d.duration)} · ${d.width}×${d.height}`);
  },
  async step(d){ if (!$('#vid') && !sel.scan) idleScreen(d.label); setStatus(d.label); say(d.label.split('·')[0].trim().toLowerCase()); log(esc(d.label)); },
  async warning(d){ log(esc(d.message), 'warn'); if (!fast) toast(esc(d.message)); },
  async transcribed(d){
    sel.words = d.words; $('#modelTag').textContent = d.model ? `Whisper ${d.model}` : 'No transcript';
    setStatus('Transcript ready'); say('writing transcript');
    const box = $('#words'); await moveTo(box, .3, .2);
    const per = Math.max(1, Math.ceil(d.words.length / 60));
    for (let i = 0; i < d.words.length; i++){
      const sp = document.createElement('span'); sp.className = 'wd'; sp.dataset.i = i; sp.textContent = d.words[i].w;
      box.append(sp, ' ');
      if (i % per === 0){ $('#wordLbl').textContent = `${i+1} words`; box.scrollTop = box.scrollHeight; if (i % 3 === 0) spike(.1); await wait(28); }
    }
    $('#wordLbl').textContent = `${d.words.length} words`;
    log(`Transcribed <b>${d.words.length}</b> words locally${d.model ? ' · ' + esc(d.model) : ''}`);
  },
  async cuts(d){
    sel.segments = d.segments; sel.srcDur = d.source_duration || sel.srcDur;
    setStatus('Cutting pauses and fillers'); say('cutting'); if (!$('#vid')) idleScreen('Planning the cut');
    const box = $('#words');
    for (const [n, i] of d.cut_words.entries()){
      const sp = box.querySelector(`[data-i="${i}"]`); if (!sp) continue;
      if (n < 14){ sp.scrollIntoView({block:'nearest'}); await moveTo(sp, .5, .5); await click(); }
      sp.classList.add('cut');
    }
    const sum = $('#segsum');
    for (const t of [`${d.fillers} filler${d.fillers === 1 ? '' : 's'} removed`, `${d.pauses} pause${d.pauses === 1 ? '' : 's'} removed`, `${d.segments.length} segments kept`]){
      const s = document.createElement('span'); s.className = 'kv'; s.textContent = t; sum.appendChild(s);
    }
    $('#savedTag').textContent = `−${d.saved.toFixed(1)} s`; $('#savedTag').className = 'tag ok';
    const src = $('#lSRC');
    for (const sg of d.segments){ const k = document.createElement('i'); k.className = 'kp'; k.style.left = (sg.s/sel.srcDur*100) + '%'; k.style.width = ((sg.e - sg.s)/sel.srcDur*100) + '%'; src.appendChild(k); }
    for (const r of d.removed){ const k = document.createElement('i'); k.className = 'rm'; k.title = r.reason + (r.text ? ': ' + r.text : ''); k.style.left = (r.s/sel.srcDur*100) + '%'; k.style.width = `max(2px, ${(r.e - r.s)/sel.srcDur*100}%)`; src.appendChild(k); }
    const list = $('#scenes'); list.innerHTML = '';
    await moveTo(list, .5, .15);
    for (const sg of d.segments){
      const c = document.createElement('div'); c.className = 'scard'; c.id = 'sc' + sg.i;
      c.innerHTML = `<div class="thumb"><img alt="" src="${file(sg.thumb)}"></div><div class="meta"><div class="t1">S${sg.i+1}<span class="mono">${fmt(sg.s)}–${fmt(sg.e)}</span></div><div class="t2">${esc(sg.text || '(no words)')}</div><div class="gen"><span>${sg.zoom > 1 ? 'Punch-in ' + sg.zoom.toFixed(2) + '×' : 'Wide'}</span><div class="bar ok"><i style="width:100%"></i></div></div></div>`;
      list.appendChild(c); await wait(110);
    }
    log(`Cut plan · ${d.fillers} fillers, ${d.pauses} pauses · saved <b>${d.saved.toFixed(1)} s</b>`, 'ok');
  },
  async hook(d){
    setStatus('Scoring the opening hook'); say('scoring hook');
    const hb = $('#hookbox'); await moveTo(hb, .4, .4);
    const v = d.verdict || '—', cls = v === 'STRONG' ? 'ok' : v === 'OK' ? 'warn' : 'bad';
    hb.innerHTML = `<span class="ht">“${esc(d.text)}”</span>
      <div class="scoreline"><span>Hook score</span><div class="bar"><i id="hkBar"></i></div><span class="num">${d.score != null ? d.score.toFixed(0) : '—'}</span><span class="tag ${cls === 'bad' ? '' : cls}" style="${cls === 'bad' ? 'color:var(--bad)' : ''}">${esc(v)}</span></div>
      ${d.weakest ? `<span class="note">Weakest: ${esc(d.weakest)}${d.checks && d.checks[d.weakest] ? ' · ' + esc(d.checks[d.weakest].detail) : ''}</span>` : ''}
      ${(d.flags || []).map(f => `<span class="note" style="color:var(--warn)">${esc(f)}</span>`).join('')}
      ${d.suggestion ? `<span class="sugg">Stronger opener later in your take (${d.suggestion.score.toFixed(0)} ${esc(d.suggestion.verdict)}): “${esc(d.suggestion.text)}”. Consider starting there.</span>` : ''}`;
    requestAnimationFrame(() => setBar($('#hkBar'), d.score || 0));
    if (d.beats){ $('#beatLbl').textContent = `~${(d.beats.total || 0).toFixed(1)} s spoken`; }
    chip('/ig-reel · hookscore'); chip('/ig-reel · beats');
    await click();
    log(`Hook scored <b>${d.score != null ? d.score.toFixed(0) : '—'}</b> ${esc(v)}${d.suggestion ? ' · found a stronger opener' : ''}`, d.verdict === 'WEAK' ? 'warn' : 'ok');
  },
  async timeline(d){
    sel.outDur = d.duration; sel.speech = d.speech_duration; sel.segments = d.segments; sel.endCard = d.end_card;
    setStatus('Assembling the timeline'); say('editing timeline'); if (!$('#vid')) idleScreen('Assembling the timeline');
    ruler(d.duration); $('#tc').textContent = `00:00.0 / ${fmt(d.duration)}`;
    const V1 = $('#lV1');
    for (const sg of d.segments){
      const card = $('#sc' + sg.i);
      if (!fast && card && sg.i < 6){
        await moveTo(card, .5, .5); await click();
        ghost.innerHTML = card.outerHTML; ghost.firstChild.removeAttribute('id'); ghost.hidden = false; card.classList.add('grabbed');
        V1.classList.add('hot'); await moveTo(V1, (sg.out_s + sg.dur/2)/d.duration, .5); V1.classList.remove('hot');
        ghost.hidden = true; card.classList.remove('grabbed');
      }
      if (card) card.classList.add('placed');
      const n = Math.min(4, Math.max(1, Math.round(sg.dur / 2.5)));
      addClip(V1, sg.out_s, sg.dur, d.duration, 'v', `<span class="strip">${`<img alt="" src="${file(sg.thumb)}">`.repeat(n)}</span>S${sg.i+1}`);
      if (sg.zoom > 1){ const z = document.createElement('i'); z.className = 'zm'; z.style.left = (sg.out_s/d.duration*100) + '%'; z.style.width = `calc(${sg.dur/d.duration*100}% - 2px)`; z.textContent = sg.zoom.toFixed(2) + '×'; $('#lZM').appendChild(z); }
    }
    for (const c of d.captions) addClip($('#lCC'), c.s, Math.max(.05, c.e - c.s), d.duration, 'c', esc(c.text));
    const vo = addClip($('#lA1'), 0, d.speech_duration, d.duration, 'a', wave(140, 11, 20) + '<span>Your voice · denoised · −14 LUFS</span>');
    requestAnimationFrame(() => vo.classList.add('in'));
    if (d.end_card) addClip($('#lEND'), d.end_card.s, d.end_card.dur, d.duration, 'v2', esc(d.end_card.cta));
    chip('captions · faster-whisper');
    await wait(500);
    log(`Timeline · ${d.segments.length} cuts, ${d.captions.length} captions, ${fmt(d.duration)} total`);
    const mo = d.motion && d.motion.summary ? Object.entries(d.motion.summary) : [];
    if (mo.length){ chip('motion graphics · director'); log(`Motion graphics picked from your words · ${mo.map(([k, v]) => `${v} ${esc(k)}`).join(', ')}`, 'ok'); }
  },
  async render_progress(d){
    if (!sel.scan){
      setStatus('Rendering the MP4'); say('rendering');
      await moveTo($('#rLbl'), .3, .5);
      $('#screen').innerHTML = ''; const scan = document.createElement('div'); scan.className = 'scanfx';
      const sc = sel.segments && sel.segments[0];
      if (sc) $('#screen').innerHTML = `<img class="poster" alt="" src="${file(sc.thumb)}">`;
      $('#screen').appendChild(scan); sel.scan = scan;
    }
    sel.scan.style.setProperty('--p', d.pct + '%'); spike(.12);
    $('#rLbl').textContent = 'FFmpeg · ' + d.phase; $('#rPct').textContent = d.pct + '%'; setBar($('#rBar'), d.pct);
  },
  async rendered(d){
    sel.scan = null; $('#rBar').parentElement.classList.add('ok'); setBar($('#rBar'), 100); $('#rPct').textContent = '100%';
    $('#rLbl').textContent = `Rendered · ${fmt(d.duration)} · H.264 / AAC`;
    mountVideo(d);
    log(`Rendered ${fmt(d.duration)} · 1080×1920`, 'ok');
    if (!fast){ say('previewing'); await moveTo($('#btnPlay')); await click(); const v = $('#vid'); if (v){ v.muted = true; v.play().catch(() => {}); } await wait(1200); }
  },
  async qa(d){
    setStatus('Running quality checks'); say('quality check');
    const q = $('#qa'); q.innerHTML = d.checks.map((c, i) => `<div class="qi" id="qa${i}" title="${esc(c.detail)}"><span class="dot"><svg viewBox="0 0 14 14"><path pathLength="14" d="M3 7.4l2.6 2.6L11 4.4"/></svg></span><span>${esc(c.name)}</span></div>`).join('');
    $('#qaTag').textContent = 'Running'; $('#qaTag').className = 'tag blue';
    for (const [i, c] of d.checks.entries()){
      const el = $('#qa' + i); await moveTo(el, .15, .5); el.classList.add('run'); await wait(140); el.classList.remove('run');
      if (c.status === 'pass' || c.status === 'info') el.classList.add('pass');
      else { el.querySelector('.dot').style.cssText = `border-color:var(--${c.status === 'fail' ? 'bad' : 'warn'});color:var(--${c.status === 'fail' ? 'bad' : 'warn'})`; el.querySelector('.dot').textContent = c.status === 'fail' ? '✕' : '!'; el.style.color = `var(--${c.status === 'fail' ? 'bad' : 'warn'})`; }
    }
    const nPass = d.checks.filter(c => c.status === 'pass' || c.status === 'info').length;
    $('#qaTag').textContent = d.passed ? `${nPass} / ${d.checks.length} passed` : 'Failed'; $('#qaTag').className = 'tag ' + (d.passed ? 'ok' : '');
    if (!d.passed) $('#qaTag').style.color = 'var(--bad)';
    log(d.passed ? `QA passed · ${nPass}/${d.checks.length}` : 'QA failed · video marked failed, not exported', d.passed ? 'ok' : 'warn');
  },
  async exported(d){
    setStatus('Exporting'); say('exporting');
    await moveTo($('#btnExport')); await click();
    const dl = $('#btnExport'); dl.href = `/api/projects/${sel.id}/download`; dl.setAttribute('download', ''); dl.removeAttribute('aria-disabled');
    const all = $('#btnExportAll'); all.href = `/api/projects/${sel.id}/download?all=1`; all.setAttribute('download', ''); all.removeAttribute('aria-disabled');
    if (!fast) dl.click();  // the finished MP4 goes straight to the browser's Downloads folder
    chip('/ig-human · humanize'); chip('/ig-caption · lint');
    const warns = (d.caption_lint || []).filter(c => c.status !== 'PASS').map(c => c.check);
    log(`Exported to <b>${esc(d.dir)}</b> · ${d.files.length} files · not published`, 'ok');
    if (warns.length) log(`Caption lint notes: ${esc(warns.join(', '))}`, 'warn');
    if (!fast){ toast(`Downloading your MP4 now (check your browser's Downloads). A copy of everything is also saved in<br><span class="mono">${esc(d.dir)}</span>`); await flyToQueue(); }
  },
  async review(d){
    const how = {app: 'opened in its own window', browser: 'opened in your browser', off: 'popup is off in Settings', failed: "couldn't open a window"}[d.popup] || '';
    const at = d.next_call_at ? new Date(d.next_call_at).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) : '';
    log(`Review alert ${esc(how)} · <a href="/review/${sel.id}" target="_blank" rel="noopener">open review</a>${at ? ` · phone call at ${esc(at)} if unanswered` : ''}`, 'ok');
  },
  async failed(d){ setStatus('Edit failed', 'wait'); say('stopped'); log(`Failed: ${esc(d.error)}`, 'warn'); if (!fast) toast(`<b>Edit failed.</b> ${esc(d.error).slice(0, 300)}`); },
  async retrying(d){ log(`Attempt ${d.attempt}/${d.max_attempts} failed, retrying: ${esc(d.error).slice(0, 200)}`, 'warn'); },
  async cancelled(d){ setStatus('Cancelled', 'wait'); log(esc(d.message || 'Cancelled'), 'warn'); },
  async job_done(){ setStatus('Edit finished · ready for your review', 'done'); say('done'); document.querySelectorAll('.panel.focus').forEach(x => x.classList.remove('focus')); refreshProjects(); },
};

function mountVideo(d){
  $('#screen').innerHTML = `<video id="vid" playsinline preload="metadata" poster="${file(d.thumbnail)}" src="${file(d.video)}?v=${Date.now()}"></video>`;
  const segs = sel.segments || []; const total = d.duration;
  const bounds = segs.map(s => [s.out_s, s.dur, `S${s.i+1}`]); if (sel.endCard) bounds.push([sel.endCard.s, sel.endCard.dur, 'End card']);
  $('#segs').innerHTML = bounds.map(b => `<i style="flex:${b[1]}"><b></b></i>`).join('');
  $('#btnPlay').disabled = false; $('#playhead').style.display = 'block';
  const v = $('#vid'); let meterT = null;
  v.addEventListener('timeupdate', () => {
    const t = v.currentTime; $('#pvTime').textContent = t.toFixed(1) + ' s'; $('#tc').textContent = `${fmt(t)} / ${fmt(total)}`;
    const laneW = $('#tlInner').clientWidth - 54; $('#playhead').style.left = (54 + laneW * Math.min(1, t/total)) + 'px';
    [...$('#segs').children].forEach((el, i) => { const [s, du] = bounds[i]; el.firstChild.style.width = (Math.max(0, Math.min(1, (t - s)/du))*100) + '%'; });
    const cur = bounds.find(b => t >= b[0] && t < b[0] + b[1]); if (cur) $('#pvScene').textContent = cur[2];
  });
  v.addEventListener('play', () => { $('#btnPlay span').textContent = 'Pause'; $('#tlInner').parentElement.classList.add('playing'); clearInterval(meterT); meterT = setInterval(() => setMeters(!v.muted || true), 90); });
  v.addEventListener('pause', () => { $('#btnPlay span').textContent = 'Play'; $('#tlInner').parentElement.classList.remove('playing'); clearInterval(meterT); setMeters(false); });
  v.addEventListener('ended', () => v.dispatchEvent(new Event('pause')));
}
async function flyToQueue(){
  const src = $('#screen'), dst = document.querySelector(`.proj[data-id="${sel.id}"]`); if (!dst || reduceMotion) return;
  const a = src.getBoundingClientRect(), b = dst.getBoundingClientRect();
  const fl = document.createElement('div'); fl.className = 'flyer';
  const poster = src.querySelector('video')?.getAttribute('poster');
  fl.innerHTML = poster ? `<img alt="" src="${poster}" style="display:block;width:100%;aspect-ratio:9/16;object-fit:cover">` : '';
  Object.assign(fl.style, {left: a.left + 'px', top: a.top + 'px', width: a.width + 'px'}); document.body.appendChild(fl);
  const tx = b.left + 14 - a.left, ty = b.top + b.height/2 - a.top - 18;
  await fl.animate([{transform:'translate(0,0) scale(1)', opacity:1}, {transform:`translate(${tx*.5}px,${ty*.5 - 90}px) scale(.45) rotate(-8deg)`, offset:.55}, {transform:`translate(${tx}px,${ty}px) scale(${22/a.width})`, opacity:.3}], {duration:950, easing:'cubic-bezier(.5,0,.3,1)'}).finished;
  fl.remove();
  const cx = b.left + 24, cy = b.top + b.height/2;
  for (let k = 0; k < 16; k++){ const sp = document.createElement('i'); sp.className = 'spark'; sp.style.left = cx + 'px'; sp.style.top = cy + 'px'; document.body.appendChild(sp); const ang = k/16*Math.PI*2, r = 26 + Math.random()*34; sp.animate([{transform:'translate(-50%,-50%)', opacity:1}, {transform:`translate(calc(-50% + ${Math.cos(ang)*r}px),calc(-50% + ${Math.sin(ang)*r}px)) scale(.2)`, opacity:0}], {duration:750}).finished.then(() => sp.remove()); }
  spike(1.2); dst.classList.add('flash2');
}

/* ---------------- event queue ---------------- */
const queue = []; let draining = false;
function enqueue(ev){ queue.push(ev); if (!draining) drain(); }
async function drain(){
  draining = true;
  while (queue.length){
    const ev = queue.shift(); curGen = ev.g;
    if (ev.g !== gen) continue;
    speed = queue.length > 10 ? 4 : queue.length > 4 ? 2 : 1;
    fast = ev.replay || reduceMotion;
    try { await (H[ev.kind] || (async () => {}))(ev.data || {}); }
    catch (e){ if (e !== ABORT) console.error(ev.kind, e); }
  }
  fast = false; draining = false;
}
function subscribe(p){
  if (sel && sel.es) sel.es.close();
  gen++; queue.length = 0;
  const g = gen;
  sel = {id: p.id, jobId: p.job && p.job.id, live: false};
  resetPanels(p);
  if (!sel.jobId) return;
  const terminal = ['done','failed','cancelled'].includes(p.job.status);
  sel.live = !terminal;
  setStatus(terminal ? (p.job.status === 'done' ? 'Showing a finished edit' : `This edit ${p.job.status}`) : 'Following the live edit', terminal ? (p.job.status === 'done' ? 'done' : 'wait') : '');
  const es = new EventSource(`/api/jobs/${sel.jobId}/events?after=0`); sel.es = es;
  es.onmessage = m => { const ev = JSON.parse(m.data); enqueue({...ev, g, replay: terminal}); };
  es.addEventListener('end', () => { es.close(); if (sel && sel.id === p.id) sel.live = false; refreshProjects(); });
  es.onerror = () => { /* the browser reconnects automatically */ };
}

/* ---------------- projects ---------------- */
async function refreshProjects(){
  try { projects = await api('/api/projects?kind=founder_edit'); } catch { return; }
  liveDot('founder', projects.some(p => p.job && ['queued','running'].includes(p.job.status)));
  $('#dayCount').textContent = projects.length;
  const box = $('#jobs');
  if (!projects.length){ box.innerHTML = '<div class="emptyq">No projects yet. Upload founder footage to start.</div>'; return; }
  box.innerHTML = '';
  for (const p of projects){
    const st = p.job ? p.job.status : p.status;
    const label = {queued:'Queued', running: (p.job.step || 'Working'), done:'Exported', failed:'Failed', cancelled:'Cancelled'}[st] || st;
    const cls = {done:'ok', failed:'', running:'blue', queued:'', cancelled:'warn'}[st] || '';
    const row = document.createElement('div'); row.className = 'proj' + (sel && sel.id === p.id ? ' sel' : ''); row.dataset.id = p.id; row.tabIndex = 0;
    row.innerHTML = `<div class="row"><span class="bchip ${p.brand === 'orbit-ai' ? 'orbit' : 'iwa'}">${p.brand === 'orbit-ai' ? 'ORBIT' : 'IWA'}</span><b>${esc(p.title)}</b><span class="tag pill ${cls}" ${st === 'failed' ? 'style="color:var(--bad)"' : ''}>${esc(label)}</span></div>
      <div class="sub">Founder Edit · ${p.source ? fmt(p.source.duration) : ''}${p.result && p.result.duration ? ' → ' + fmt(p.result.duration) : ''}</div>
      ${st === 'running' || st === 'queued' ? `<div class="bar"><i style="width:${Math.round((p.job.progress || 0)*100)}%"></i></div>` : ''}
      <div class="acts">${st === 'running' || st === 'queued' ? '<button type="button" data-a="cancel">Cancel</button>' : ''}${['failed','cancelled','done'].includes(st) ? '<button type="button" data-a="retry">Re-run</button>' : ''}${st !== 'running' ? '<button type="button" data-a="delete" title="Deletes the upload and working files. Exports are kept.">Delete</button>' : ''}</div>`;
    row.addEventListener('click', e => { const a = e.target.closest('button')?.dataset.a; if (a) return action(a, p, e.target); userPicked = true; subscribe(p); refreshProjects(); });
    row.addEventListener('keydown', e => { if (e.key === 'Enter'){ userPicked = true; subscribe(p); } });
    box.appendChild(row);
  }
  // follow the live job unless the user is looking at something else that is still running
  const live = projects.find(p => p.job && (p.job.status === 'running' || p.job.status === 'queued'));
  const viewing = sel && projects.find(p => p.id === sel.id);
  const viewingIdle = !viewing || !viewing.job || ['done','failed','cancelled'].includes(viewing.job.status);
  if (live && (!sel || (viewingIdle && !userPicked) || (viewingIdle && live.id !== sel.id && live.job.status === 'running' && !sel.live && !userPicked))) subscribe(live);
  else if (!sel) subscribe(projects[0]);
}
async function action(a, p, btn){
  try {
    if (a === 'cancel'){ await api(`/api/jobs/${p.job.id}/cancel`, {method:'POST'}); toast('Cancelling at the next safe point.'); }
    if (a === 'retry'){ const np = await api(`/api/projects/${p.id}/retry`, {method:'POST'}); userPicked = false; subscribe(np); }
    if (a === 'delete'){
      if (btn.dataset.armed !== '1'){ btn.dataset.armed = '1'; btn.textContent = 'Confirm delete'; btn.classList.add('danger'); setTimeout(() => { btn.dataset.armed = ''; btn.textContent = 'Delete'; btn.classList.remove('danger'); }, 3500); return; }
      await api(`/api/projects/${p.id}`, {method:'DELETE'}); toast('Project files deleted. Exports were kept.');
      if (sel && sel.id === p.id){ if (sel.es) sel.es.close(); sel = null; resetPanels(null); setStatus('Upload founder footage to start', 'idle'); }
    }
  } catch (e){ toast(esc(e.message)); }
  refreshProjects();
}

/* ---------------- upload ---------------- */
let upFile = null;
function openUpload(){ $('#upOverlay').hidden = false; $('#upErr').hidden = true; }
function closeUpload(){ $('#upOverlay').hidden = true; upFile = null; $('#upFile').value = ''; $('#upName').textContent = 'MP4, MOV, M4V, MKV or WEBM'; $('#upGo').disabled = true; $('#upBarWrap').hidden = true; }
function pick(f){ if (!f) return; upFile = f; $('#upName').textContent = `${f.name} · ${(f.size/1048576).toFixed(1)} MB`; $('#upGo').disabled = false; if (!$('#upTitle').value) $('#upTitle').value = f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '); }
function wireUpload(){
  $('#uploadBtn').addEventListener('click', openUpload);
  $('#upCancel').addEventListener('click', closeUpload);
  $('#upReport').addEventListener('click', e => copyReport(e.target));
  $('#upOverlay').addEventListener('click', e => { if (e.target.id === 'upOverlay') closeUpload(); });
  $('#upFile').addEventListener('change', e => pick(e.target.files[0]));
  const drop = $('#drop');
  ['dragenter','dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave','drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', e => pick(e.dataTransfer.files[0]));
  $('#upForm').addEventListener('submit', e => {
    e.preventDefault(); if (!upFile) return;
    const fd = new FormData(); fd.append('file', upFile); fd.append('brand', $('#upBrand').value); fd.append('title', $('#upTitle').value.trim());
    fd.append('settings', JSON.stringify({remove_fillers: $('#optFillers').checked, remove_pauses: $('#optPauses').checked, punch_in: $('#optZoom').checked, captions: $('#optCaps').checked, end_card: $('#optCard').checked, denoise: $('#optDenoise').value, motion: $('#optMotion').checked, sfx: $('#optSfx').checked, founder_name: (($('#upFounder') || {}).value || '').trim()}));
    const xhr = new XMLHttpRequest(); xhr.open('POST', '/api/projects');
    $('#upBarWrap').hidden = false; $('#upGo').disabled = true; $('#upErr').hidden = true;
    xhr.upload.onprogress = ev => { if (ev.lengthComputable) setBar($('#upBar'), ev.loaded/ev.total*100); };
    xhr.onload = () => {
      let body = {}; try { body = JSON.parse(xhr.responseText); } catch {}
      if (xhr.status >= 200 && xhr.status < 300){
        if (body.duplicate) toast('This exact file is already being edited. Showing that job.');
        closeUpload(); $('#upTitle').value = ''; userPicked = false; subscribe(body); refreshProjects(); log(`Uploaded <b>${esc(body.title)}</b>`);
      } else { $('#upErr').textContent = body.detail || `Upload failed (${xhr.status}): ${xhr.responseText.slice(0, 300)}`; $('#upErr').hidden = false; $('#upGo').disabled = false; $('#upReport').hidden = false; }
    };
    xhr.onerror = () => { $('#upErr').textContent = 'Upload failed: the app on this computer did not answer. Is the black start.bat window still open?'; $('#upErr').hidden = false; $('#upGo').disabled = false; $('#upReport').hidden = false; };
    xhr.send(fd);
  });
}

/* ---------------- controls + health ---------------- */
$('#pauseBtn').addEventListener('click', async () => {
  try { const r = await api(`/api/worker/${workerPaused ? 'resume' : 'pause'}`, {method:'POST'}); workerPaused = r.paused; } catch (e){ return toast(esc(e.message)); }
  $('#pauseBtn span').textContent = workerPaused ? 'Resume agent' : 'Pause agent'; cur.classList.toggle('paused', workerPaused);
  setStatus(workerPaused ? 'Paused. The worker stops at the next step.' : 'Resumed'); toast(workerPaused ? 'Agent paused. Nothing new starts until you resume.' : 'Agent resumed.');
});
$('#btnPlay').addEventListener('click', () => { const v = $('#vid'); if (!v) return; if (v.paused){ v.muted = false; v.play().catch(() => {}); } else v.pause(); });
$('#btnRender').addEventListener('click', () => { const p = sel && projects.find(x => x.id === sel.id); if (p) action('retry', p); });
for (const b of [$('#btnExport'), $('#btnExportAll')]) b.addEventListener('click', e => { if (b.getAttribute('aria-disabled') === 'true'){ e.preventDefault(); toast('The download is ready once the edit is exported.'); } });

async function health(){
  try {
    const h = await api('/api/health');
    $('#hfFfmpeg').textContent = h.tools.ffmpeg && h.tools.ffprobe ? 'FFmpeg ready' : 'FFmpeg missing'; $('#hfFfmpeg').style.color = h.tools.ffmpeg ? '' : 'var(--bad)';
    $('#hfWhisper').textContent = h.whisper_model + (h.whisper_loaded ? ' · loaded' : '');
    workerPaused = h.worker.paused; $('#hfWorker').textContent = workerPaused ? 'Paused' : 'Running'; $('#hfWorker').style.color = workerPaused ? 'var(--warn)' : 'var(--ok)';
    $('#pauseBtn span').textContent = workerPaused ? 'Resume agent' : 'Pause agent';
    $('#hfClaude').textContent = h.claude.available ? 'Connected' : 'Not found'; $('#hfClaude').style.color = h.claude.available ? 'var(--ok)' : 'var(--warn)';
  } catch { $('#hfWorker').textContent = 'Offline'; $('#hfWorker').style.color = 'var(--bad)'; }
}
async function providers(){
  try { const pv = await api('/api/providers'); const hg = pv.find(p => p.key === 'higgsfield'); const ok = hg && hg.configured;
    $('#hfHiggs').textContent = ok ? 'Key set' : hg && hg.key_state === 'incomplete' ? 'Key incomplete' : 'No key'; $('#hfHiggs').style.color = ok ? 'var(--ok)' : 'var(--warn)'; } catch {}
}
async function init(){
  buildNav(); wireUpload(); bgfx(); trail(); pulse(); resetPanels(null);
  setInterval(() => { $('#clock').textContent = istNow() + ' IST'; }, 1000); $('#clock').textContent = istNow() + ' IST';
  $('#dateLbl').textContent = new Intl.DateTimeFormat('en-GB', {timeZone:'Asia/Kolkata', weekday:'short', day:'numeric', month:'short'}).format(new Date()) + ' · Asia/Kolkata';
  try { brands = await api('/api/brands'); $('#upBrand').innerHTML = brands.map(b => `<option value="${esc(b.slug)}">${esc(b.name)}</option>`).join(''); } catch {}
  health(); setInterval(health, 5000); providers(); setInterval(providers, 15000);
  showView((location.hash || '#founder').slice(1));
  await refreshProjects(); setInterval(refreshProjects, 2500);
  if (!projects.length) setStatus('Upload founder footage to start', 'idle');
}
window.ICOS = {glide, tap, say, setStatus: (t, cls) => setStatus(t, cls, true), log, toast, api, esc, sleep, spike, setBar, istNow, liveDot, providers,
  get view(){ return view; }, get brands(){ return brands; }, get paused(){ return workerPaused; }};
init();
})();
