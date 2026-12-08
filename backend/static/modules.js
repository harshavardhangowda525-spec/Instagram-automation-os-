/* Infinity Content OS · Script Studio, AI Video Studio, Planner & Review, Costs, Settings.
   Same rule as Founder Edit: the cursor only acts on real job events streamed from the local worker. */
(() => {
const I = window.ICOS, esc = I.esc, $ = s => document.querySelector(s);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const brandOpts = () => I.brands.map(b => `<option value="${esc(b.slug)}">${esc(b.name)}</option>`).join('');
const inr = n => n == null ? '—' : '₹' + Number(n).toLocaleString('en-IN', {maximumFractionDigits: 2});
const istDate = (d = new Date()) => new Intl.DateTimeFormat('en-CA', {timeZone: 'Asia/Kolkata'}).format(d);
const markSrc = t => esc(t).replace(/\[NEEDS SOURCE[^\]]*\]/g, m => `<span class="src">${m}</span>`);
const TERMINAL = ['done', 'failed', 'cancelled'];

/* ---------- shared: job follower (SSE → sequential async handlers) ---------- */
function follow(jobId, terminal, handlers, ctx){
  const q = []; let draining = false; ctx.replay = terminal;
  const es = new EventSource(`/api/jobs/${jobId}/events?after=0`);
  const drain = async () => {
    draining = true;
    while (q.length){
      const ev = q.shift(); if (ctx.dead) break;
      ctx.fast = ctx.replay || q.length > 6;
      try { if (handlers[ev.kind]) await handlers[ev.kind](ev.data || {}, ev); } catch (e){ if (e !== 'dead') console.error(e); }
    }
    draining = false;
  };
  es.onmessage = m => { q.push(JSON.parse(m.data)); if (!draining) drain(); };
  es.addEventListener('end', () => { es.close(); ctx.replay = true; if (ctx.onEnd) ctx.onEnd(); });
  return es;
}
function anim(ctx, viewKey){
  const live = () => !ctx.fast && I.view === viewKey && !ctx.dead;
  return {
    live,
    async go(el, fx, fy){ if (ctx.dead) throw 'dead'; if (live()) await I.glide(el, fx, fy); },
    async tap(){ if (live()) await I.tap(); },
    async pause(ms){ if (live()) await sleep(ms); },
    async type(el, text){
      if (!live()){ el.innerHTML = markSrc(text); return; }
      el.classList.add('caret'); const step = Math.max(2, Math.ceil(text.length / 90));
      for (let i = 0; i < text.length; i += step){ if (ctx.dead) throw 'dead'; el.textContent = text.slice(0, i + step); await sleep(14); }
      el.classList.remove('caret'); el.innerHTML = markSrc(text);
    },
    status(t, cls){ if (I.view === viewKey) I.setStatus(t, cls); I.say(t.toLowerCase().slice(0, 36)); },
  };
}
function steps(box, list){
  box.innerHTML = list.map(([k, label]) => `<div class="step" data-k="${k}"><i></i><span>${esc(label)}</span><span class="r"></span></div>`).join('');
  return (k, state, right, label) => {
    const el = box.querySelector(`[data-k="${k}"]`); if (!el) return null;
    el.className = 'step' + (state ? ' ' + state : '');
    if (right != null) el.querySelector('.r').textContent = right;
    if (label) el.querySelector('span').textContent = label;
    return el;
  };
}
function rowsFor(box, items, render, onClick, empty){
  if (!items.length){ box.innerHTML = `<div class="emptyq">${empty}</div>`; return; }
  box.innerHTML = '';
  for (const it of items){
    const row = document.createElement('div'); row.className = 'proj'; row.tabIndex = 0; row.dataset.id = it.id; row.innerHTML = render(it);
    row.addEventListener('click', e => { const a = e.target.closest('button')?.dataset.a; onClick(it, a, e.target); });
    row.addEventListener('keydown', e => { if (e.key === 'Enter') onClick(it, null); });
    box.appendChild(row);
  }
}
const bchip = slug => `<span class="bchip ${slug === 'orbit-ai' ? 'orbit' : 'iwa'}">${slug === 'orbit-ai' ? 'ORBIT' : 'IWA'}</span>`;
function pill(p){
  const st = p.job ? p.job.status : p.status;
  if (st === 'awaiting_approval') return '<span class="tag pill warn">Needs approval</span>';
  if (st === 'done' && p.result && p.result.review) return `<span class="tag pill ${p.result.review === 'approved' || p.result.review === 'posted' ? 'ok' : 'warn'}">${p.result.review === 'pending' ? 'To review' : esc(p.result.review)}</span>`;
  const label = {queued: 'Queued', running: (p.job && p.job.step) || 'Working', done: 'Done', failed: 'Failed', cancelled: 'Cancelled'}[st] || st;
  return `<span class="tag pill ${{done: 'ok', running: 'blue', cancelled: 'warn'}[st] || ''}" ${st === 'failed' ? 'style="color:var(--bad)"' : ''}>${esc(label)}</span>`;
}
async function armDelete(btn, fn){
  if (btn.dataset.armed !== '1'){ btn.dataset.armed = '1'; btn.textContent = 'Confirm'; btn.classList.add('danger'); setTimeout(() => { btn.dataset.armed = ''; btn.textContent = 'Delete'; btn.classList.remove('danger'); }, 3500); return; }
  await fn();
}

/* =====================================================================================
   Script Studio
   ===================================================================================== */
const S = {fmt: 'reel', sel: null, ctx: null, list: [], userPicked: false};
const FMT_LABEL = {reel: 'Reel', carousel: 'Carousel', caption: 'Caption', story: 'Stories', dm: 'DMs', comment: 'Comments', reply: 'Replies', repurpose: 'Repurpose', profile: 'Profile', audit: 'Audit'};
async function scriptInit(){
  $('#sBrand').innerHTML = brandOpts();
  try {
    const f = await I.api('/api/scripts/formats');
    $('#sFormats').innerHTML = f.map(x => `<button type="button" data-f="${x.key}" class="${x.key === S.fmt ? 'on' : ''}">${esc(FMT_LABEL[x.key] || x.key)}<small>/${esc(x.skill)}</small></button>`).join('');
    $('#sFormats').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; S.fmt = b.dataset.f; $('#sFormats').querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b)); });
  } catch {}
  $('#sForm').addEventListener('submit', async e => {
    e.preventDefault(); const brief = $('#sBrief').value.trim(); if (brief.length < 3) return I.toast('Write a short brief first.');
    $('#sGo').disabled = true;
    try { const r = await I.api('/api/scripts', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({brand: $('#sBrand').value, format: S.fmt, brief})});
      I.log(`Script Studio · drafting a <b>${esc(FMT_LABEL[S.fmt])}</b>`); $('#sBrief').value = ''; S.userPicked = false; await scriptRefresh(); const p = S.list.find(x => x.id === r.id); if (p) scriptOpen(p);
    } catch (err){ I.toast(esc(err.message)); }
    $('#sGo').disabled = false;
  });
  $('#sApprove').addEventListener('click', () => review(S.sel, 'approved'));
  $('#sReject').addEventListener('click', () => review(S.sel, 'rejected'));
  $('#sCopy').addEventListener('click', async () => {
    const p = S.list.find(x => x.id === S.sel); const d = p && p.result && p.result.draft; if (!d) return;
    const txt = [d.title, ...(d.sections || []).map(s => `${s.heading}\n${s.body}`), d.caption, (d.hashtags || []).join(' ')].filter(Boolean).join('\n\n');
    try { await navigator.clipboard.writeText(txt); I.toast('Copied. Paste it wherever you post.'); } catch { I.toast('Copy failed: your browser blocked clipboard access.'); }
  });
}
async function review(pid, decision){
  if (!pid) return;
  try { await I.api(`/api/review/${pid}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({decision})});
    I.toast(decision === 'approved' ? 'Approved. It is ready for you to post yourself.' : decision === 'posted' ? 'Marked as posted.' : 'Rejected.');
    I.log(`Review · <b>${esc(decision)}</b>`, decision === 'approved' ? 'ok' : '');
  } catch (e){ I.toast(esc(e.message)); }
  scriptRefresh(); if (I.view === 'planner') plannerRefresh();
}
async function scriptRefresh(){
  try { S.list = await I.api('/api/projects?kind=script'); } catch { return; }
  $('#sCount').textContent = S.list.length;
  I.liveDot('script', S.list.some(p => p.job && ['queued', 'running'].includes(p.job.status)));
  rowsFor($('#sList'), S.list, p => `<div class="row">${bchip(p.brand)}<b>${esc(p.title)}</b>${pill(p)}</div>
      <div class="sub">${esc(FMT_LABEL[p.settings.format] || p.settings.format)} · /ig-${esc(p.settings.format)}${p.result && p.result.detect && p.result.detect.human_score != null ? ` · human ${Math.round(p.result.detect.human_score)}` : ''}</div>
      ${p.job && ['queued', 'running'].includes(p.job.status) ? `<div class="bar"><i style="width:${Math.round((p.job.progress || 0) * 100)}%"></i></div>` : ''}
      <div class="acts">${p.job && p.job.status === 'failed' ? '<button type="button" data-a="retry">Retry</button>' : ''}${!p.job || p.job.status !== 'running' ? '<button type="button" data-a="delete">Delete</button>' : ''}</div>`,
    async (p, a, btn) => {
      if (a === 'retry'){ try { await I.api(`/api/projects/${p.id}/retry`, {method: 'POST'}); S.userPicked = false; } catch (e){ I.toast(esc(e.message)); } return scriptRefresh(); }
      if (a === 'delete') return armDelete(btn, async () => { await I.api(`/api/projects/${p.id}`, {method: 'DELETE'}); if (S.sel === p.id) scriptClear(); scriptRefresh(); });
      S.userPicked = true; scriptOpen(p);
    }, 'No drafts yet. Write a brief to start.');
  $('#sList').querySelectorAll('.proj').forEach(r => r.classList.toggle('sel', r.dataset.id === S.sel));
  const live = S.list.find(p => p.job && ['queued', 'running'].includes(p.job.status));
  const cur = S.list.find(p => p.id === S.sel);
  if (live && live.id !== S.sel && (!cur || TERMINAL.includes(cur.job && cur.job.status)) && !S.userPicked) scriptOpen(live);
  else if (!S.sel && S.list.length) scriptOpen(S.list[0]);
  if (cur) scriptReviewUI(cur);
}
function scriptClear(){
  if (S.ctx){ S.ctx.dead = true; if (S.ctx.es) S.ctx.es.close(); }
  S.sel = null; $('#sSteps').innerHTML = ''; $('#sDoc').innerHTML = '<div class="empty">The draft appears here, section by section.</div>';
  $('#sHooks').innerHTML = '<div class="emptyq">Scored once the draft is in.</div>'; $('#sChecks').innerHTML = ''; $('#sHumanTag').textContent = '—'; $('#sSkillTag').textContent = '—';
  $('#sRunSub').textContent = 'Pick a format and write a brief'; scriptReviewUI(null);
}
function scriptReviewUI(p){
  const ok = p && p.status === 'done'; const rv = ok && p.result ? p.result.review : null;
  $('#sApprove').disabled = !ok; $('#sReject').disabled = !ok; $('#sCopy').disabled = !ok;
  $('#sReviewTag').textContent = rv ? (rv === 'pending' ? 'Waiting for you' : rv) : '—';
  $('#sReviewTag').className = 'tag ' + (rv === 'approved' || rv === 'posted' ? 'ok' : rv === 'pending' ? 'warn' : '');
  $('#sPath').textContent = ok && p.result.export_dir ? `Saved to ${p.result.export_dir}` : '';
}
function scriptOpen(p){
  if (S.sel === p.id && S.ctx && !S.ctx.dead) return;
  scriptClear(); S.sel = p.id; if (!p.job) return;
  $('#sList').querySelectorAll('.proj').forEach(r => r.classList.toggle('sel', r.dataset.id === p.id));
  const ctx = S.ctx = {}; const A = anim(ctx, 'script'); const fmt = p.settings.format;
  const set = steps($('#sSteps'), [['brief', 'Read the brief'], ['draft', `Claude writes with /ig-${fmt}`], ['hooks', 'Score the hooks'], ...(fmt === 'reel' ? [['beats', 'Time the beats']] : []), ['human', 'Humanize · /ig-human'], ['lint', 'Lint the caption'], ['save', 'Save for review']]);
  let cur = 'brief';
  const on = (k, label) => { set(cur, 'ok'); cur = k; return set(k, 'on', null, label); };
  $('#sRunSub').textContent = `${p.title} · ${p.brand_name}`; $('#sSkillTag').textContent = '/ig-' + fmt;
  const H = {
    async job_started(d){
      A.status(`Reading the brief for a ${FMT_LABEL[d.format] || d.format}`);
      $('#sDoc').innerHTML = `<div class="dsec note"><h4>Brief</h4><p>${esc(d.brief)}</p></div>`;
      set('brief', 'on'); await A.go($('#sDoc .dsec'), .3, .5); await A.tap(); await A.pause(300);
    },
    async step(d){ const el = on('draft', d.label); A.status(d.label); await A.go(el, .2, .5); },
    async drafted(d){
      set('draft', 'ok', 'your plan'); cur = 'draft';
      A.status('Writing the draft'); const doc = $('#sDoc'); doc.innerHTML = '';
      const add = async (cls, head, body) => {
        const s = document.createElement('div'); s.className = 'dsec ' + cls; s.innerHTML = `<h4>${esc(head)}</h4><p></p>`; doc.appendChild(s);
        await A.go(s, .1, .25); await A.type(s.querySelector('p'), String(body || '')); doc.scrollTop = doc.scrollHeight;
      };
      await add('', 'Title', d.title || 'Draft');
      for (const sec of d.sections || []) await add('', sec.heading || '', sec.body);
      if (d.caption) await add('cap', 'Caption', d.caption + (d.hashtags && d.hashtags.length ? '\n\n' + d.hashtags.join(' ') : ''));
      if (d.needs_source && d.needs_source.length) await add('note', 'Needs a source before posting', d.needs_source.map(x => '• ' + x).join('\n'));
      if (d.assumptions && d.assumptions.length) await add('note', 'Assumptions Claude made', d.assumptions.map(x => '• ' + x).join('\n'));
      I.log(`Draft written · <b>${esc(d.title || '')}</b>`);
    },
    async hooks_scored(d){
      const el = on('hooks'); A.status('Scoring the hooks'); await A.go(el, .2, .5);
      const box = $('#sHooks'); box.innerHTML = '';
      for (const [i, h] of d.hooks.entries()){
        const r = document.createElement('div'); r.className = 'hk' + (i === 0 ? ' best' : '');
        r.innerHTML = `<div class="t">${esc(h.hook)}</div><div class="scoreline"><div class="bar"><i></i></div><span class="num">${Math.round(h.score)}</span></div><div class="sub" style="font-size:10.5px;color:var(--dim)">${esc(h.verdict || '')}${h.weakest ? ' · weakest: ' + esc(h.weakest) : ''}</div>`;
        box.appendChild(r); await A.go(r, .9, .6); requestAnimationFrame(() => I.setBar(r.querySelector('.bar i'), h.score)); await A.pause(180);
      }
      set('hooks', 'ok', d.hooks[0] ? 'best ' + Math.round(d.hooks[0].score) : '');
    },
    async beats(d){ const el = on('beats'); await A.go(el, .2, .5); set('beats', 'ok', `~${Math.round(d.total_seconds || 0)}s`); },
    async humanized(d){
      const el = on('human'); A.status('Removing AI tells'); await A.go(el, .2, .5);
      const secs = $('#sDoc').querySelectorAll('.dsec:not(.note):not(.cap)');
      (d.sections || []).forEach((s, i) => { const p = secs[i + 1] && secs[i + 1].querySelector('p'); if (p) p.innerHTML = markSrc(s.body); });
      const cap = $('#sDoc .dsec.cap p'); if (cap && d.caption) cap.innerHTML = markSrc(d.caption + (cap.textContent.includes('#') ? '\n\n' + cap.textContent.split('\n\n').pop() : ''));
      set('human', 'ok', `${d.changes} fixes`);
      const t = $('#sHumanTag'); t.textContent = d.human_score != null ? `human ${Math.round(d.human_score)} · ${d.verdict}` : '—'; t.className = 'tag ' + (d.verdict === 'FLAGGED' ? 'warn' : 'ok');
      $('#sChecks').innerHTML = Object.entries(d.checks || {}).map(([k, v]) => `<div class="ck"><b class="${v.score >= 70 ? 'PASS' : v.score >= 40 ? 'WARN' : 'FAIL'}">${Math.round(v.score)}</b><span>${esc(k)} · ${esc(v.detail)}</span></div>`).join('');
      await A.go($('#sChecks'), .5, .3);
    },
    async caption_lint(d){
      const el = on('lint'); await A.go(el, .2, .5);
      $('#sChecks').insertAdjacentHTML('beforeend', (d.checks || []).map(c => `<div class="ck"><b class="${esc(c.status)}">${esc(c.status)}</b><span>${esc(c.check)} · ${esc(c.detail)}</span></div>`).join(''));
      set('lint', 'ok', `${d.characters || 0} chars`);
    },
    async exported(d){
      on('save'); set('save', 'ok'); cur = 'save'; A.status('Draft saved for your review', 'done');
      await A.go($('#sApprove'), .5, .5); await A.pause(200);
      I.log(`Saved for review · <span class="mono">${esc(d.dir)}</span>`, 'ok');
    },
    async failed(d){ set(cur, 'bad'); A.status('Needs attention', 'wait'); $('#sDoc').insertAdjacentHTML('afterbegin', `<div class="dsec note"><h4>Failed</h4><p>${esc(d.error)}</p></div>`); },
    async cancelled(){ set(cur, 'bad', 'cancelled'); },
    async job_done(){ scriptRefresh(); },
  };
  ctx.onEnd = () => scriptRefresh();
  ctx.es = follow(p.job.id, TERMINAL.includes(p.job.status), H, ctx);
}

/* =====================================================================================
   AI Video Studio (Higgsfield)
   ===================================================================================== */
const V = {mode: 'ugc', file: null, sel: null, ctx: null, list: []};
const MODE_HINT = {ugc: 'Two paid requests: Higgsfield makes a photo from your image prompt, then animates it into a vertical clip.',
  image: 'One paid request: a photo from your prompt (Soul V2).', animate: 'One paid request: animate your own image, or an AI image you made earlier (Hailuo 2.3).'};
function videoMode(m){
  V.mode = m; $('#vMode').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.m === m));
  document.querySelectorAll('#vForm [data-for]').forEach(el => el.hidden = !el.dataset.for.split(' ').includes(m));
  $('#vModeHint').textContent = MODE_HINT[m];
}
async function videoInit(){
  $('#vBrand').innerHTML = brandOpts(); videoMode('ugc');
  $('#vMode').addEventListener('click', e => { const b = e.target.closest('button'); if (b) videoMode(b.dataset.m); });
  const pick = f => { if (!f) return; V.file = f; $('#vFileName').textContent = `${f.name} · ${(f.size / 1048576).toFixed(1)} MB`; $('#vSource').value = ''; };
  $('#vFile').addEventListener('change', e => pick(e.target.files[0]));
  const drop = $('#vDrop');
  ['dragenter', 'dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', e => pick(e.dataTransfer.files[0]));
  $('#vSource').addEventListener('change', () => { const ai = !!$('#vSource').value; drop.hidden = ai; $('#vPerson').closest('.chk').hidden = ai; if (ai){ $('#vPerson').checked = false; $('#vConsentBox').hidden = true; } });
  $('#vPerson').addEventListener('change', () => { $('#vConsentBox').hidden = !$('#vPerson').checked; });
  $('#vForm').addEventListener('submit', async e => {
    e.preventDefault();
    const fd = new FormData(); fd.append('brand', $('#vBrand').value); fd.append('mode', V.mode); fd.append('duration', $('#vDur').value);
    fd.append('image_prompt', V.mode === 'animate' ? '' : $('#vImgPrompt').value.trim());
    fd.append('motion_prompt', V.mode === 'image' ? '' : $('#vMotion').value.trim());
    if (V.mode === 'animate'){
      if ($('#vSource').value) fd.append('source_project', $('#vSource').value);
      else if (V.file) fd.append('image', V.file);
      fd.append('person_in_image', $('#vPerson').checked); fd.append('consent_subject', $('#vConsentName').value.trim()); fd.append('consent_ok', $('#vConsent').checked);
    }
    $('#vQuote').disabled = true; $('#vQuote').textContent = 'Asking Higgsfield…';
    try { const r = await I.api('/api/video/quote', {method: 'POST', body: fd}); await videoRefresh(); const p = V.list.find(x => x.id === r.id); if (p) videoOpen(p); I.log(`Higgsfield estimate · <b>${inr(r.estimate.total_inr)}</b>`); }
    catch (err){ I.toast(esc(err.message)); }
    $('#vQuote').disabled = false; $('#vQuote').textContent = 'Get cost estimate';
  });
  $('#vDownload').addEventListener('click', e => { if ($('#vDownload').getAttribute('aria-disabled') === 'true'){ e.preventDefault(); I.toast('The download is ready once the result is exported.'); } });
}
function quoteBox(p){
  const e = p.result && p.result.estimate; const box = $('#vQuoteBox');
  if (!e){ box.innerHTML = '<div class="empty">Get an estimate. Nothing is generated or charged until you approve it.</div>'; $('#vQuoteTag').textContent = 'No quote'; return; }
  const waiting = p.status === 'awaiting_approval';
  $('#vQuoteTag').textContent = waiting ? 'Waiting for you' : p.status === 'cancelled' && !p.job ? 'Discarded' : 'Approved'; $('#vQuoteTag').className = 'tag ' + (waiting ? 'warn' : 'ok');
  box.innerHTML = e.stages.map(s => `<div class="qrow"><span>${esc(s.label)}</span><b>${s.usd == null ? 'unknown' : '$' + s.usd.toFixed(3) + ' · ' + inr(s.inr)}</b></div>${s.error ? `<div class="qwarn">${esc(s.error)}</div>` : ''}`).join('') +
    `<div class="qrow total"><span>Total estimate</span><b>${inr(e.total_inr)}</b></div>
     <div class="sp-row"><div class="l"><span>Budget this month</span><span class="mono"><b>${inr(e.spent_inr)}</b> of ${inr(e.budget_inr)}</span></div><div class="bar ${e.fits ? 'ok' : ''}"><i style="width:${Math.min(100, (e.spent_inr + e.total_inr) / Math.max(1, e.budget_inr) * 100)}%"></i></div></div>
     <div class="sp-note">Rate ₹${e.usd_inr}/USD (change it in Settings). Failed or blocked requests are not charged by Higgsfield.</div>
     ${!e.fits ? '<div class="qwarn">This is over your monthly cap. Raise the cap in Settings to approve it.</div>' : ''}
     ${waiting ? `${e.unknown ? '<label class="chk"><input type="checkbox" id="vAcceptUnknown"> Higgsfield could not estimate part of this. Accept an unknown cost.</label>' : ''}
       <div class="acts3"><button class="btn primary" id="vApprove" type="button" ${e.fits ? '' : 'disabled'}>Approve & generate</button><button class="btn" id="vDiscard" type="button">Discard</button></div>` : ''}`;
  if (waiting){
    $('#vApprove').addEventListener('click', async () => {
      try { await I.api(`/api/video/${p.id}/approve`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({accept_unknown_cost: !!($('#vAcceptUnknown') && $('#vAcceptUnknown').checked)})});
        I.log(`Approved <b>${inr(e.total_inr)}</b> for Higgsfield`, 'ok'); V.sel = null; await videoRefresh(); const np = V.list.find(x => x.id === p.id); if (np) videoOpen(np); videoBudget();
      } catch (err){ I.toast(esc(err.message)); }
    });
    $('#vDiscard').addEventListener('click', async () => { try { await I.api(`/api/video/${p.id}/discard`, {method: 'POST'}); } catch (err){ I.toast(esc(err.message)); } V.sel = null; videoRefresh(); });
  }
}
async function videoBudget(){
  try { const c = await I.api('/api/costs');
    $('#vBudget').innerHTML = `<div class="sp-row"><div class="l"><span>Higgsfield</span><span class="mono"><b>${inr(c.spent_inr)}</b> of ${inr(c.budget_inr)}</span></div><div class="bar ${c.spent_inr <= c.budget_inr ? 'ok' : ''}"><i style="width:${Math.min(100, c.spent_inr / Math.max(1, c.budget_inr) * 100)}%"></i></div></div><div class="sp-note">${inr(c.remaining_inr)} left this month.</div>`;
  } catch {}
}
async function videoRefresh(){
  try { V.list = await I.api('/api/projects?kind=ai_video'); } catch { return; }
  $('#vCount').textContent = V.list.length;
  I.liveDot('video', V.list.some(p => p.job && ['queued', 'running'].includes(p.job.status)));
  const imgs = V.list.filter(p => p.status === 'done' && p.result && p.result.outputs && p.result.outputs['soul-image']);
  const keep = $('#vSource').value;
  $('#vSource').innerHTML = '<option value="">Upload an image…</option>' + imgs.map(p => `<option value="${p.id}">AI image · ${esc(p.title.slice(0, 50))}</option>`).join('');
  $('#vSource').value = imgs.some(p => p.id === keep) ? keep : '';
  rowsFor($('#vList'), V.list, p => `<div class="row">${bchip(p.brand)}<b>${esc(p.title)}</b>${pill(p)}</div>
      <div class="sub">${esc({ugc: 'UGC scene', image: 'Image', animate: 'Animate'}[p.settings.mode] || '')} · ${inr(p.result && p.result.estimate && p.result.estimate.total_inr)}</div>
      ${p.job && ['queued', 'running'].includes(p.job.status) ? `<div class="bar"><i style="width:${Math.round((p.job.progress || 0) * 100)}%"></i></div><div class="acts"><button type="button" data-a="cancel">Cancel</button></div>` : ''}`,
    async (p, a) => {
      if (a === 'cancel'){ try { await I.api(`/api/jobs/${p.job.id}/cancel`, {method: 'POST'}); I.toast('Cancelling. Higgsfield only refunds requests that are still queued.'); } catch (e){ I.toast(esc(e.message)); } return; }
      videoOpen(p);
    }, 'No AI requests yet.');
  $('#vList').querySelectorAll('.proj').forEach(r => r.classList.toggle('sel', r.dataset.id === V.sel));
  const cur = V.list.find(p => p.id === V.sel);
  if (cur) quoteBox(cur); else if (V.list.length && !V.sel) videoOpen(V.list[0]);
  if (cur && cur.job && !V.ctx) videoOpen(cur, true);
}
function videoOpen(p, force){
  if (V.sel === p.id && !force && (V.ctx || !p.job)) return;
  if (V.ctx){ V.ctx.dead = true; if (V.ctx.es) V.ctx.es.close(); V.ctx = null; }
  V.sel = p.id; quoteBox(p);
  $('#vList').querySelectorAll('.proj').forEach(r => r.classList.toggle('sel', r.dataset.id === p.id));
  $('#vScreen').innerHTML = '<div class="idle2"><div class="core"></div><span>' + (p.status === 'awaiting_approval' ? 'Waiting for your approval' : 'Nothing generated yet') + '</span><div class="dots"><i></i><i></i><i></i></div></div>';
  $('#vSteps').innerHTML = ''; $('#vElapsed').textContent = '0s'; $('#vGenSub').textContent = p.title;
  const dl = $('#vDownload'); dl.href = '#'; dl.setAttribute('aria-disabled', 'true'); dl.removeAttribute('download');
  if (!p.job) return;
  const ctx = V.ctx = {}; const A = anim(ctx, 'video');
  const stages = {ugc: ['soul-image', 'hailuo-i2v'], image: ['soul-image'], animate: ['hailuo-i2v']}[p.settings.mode];
  const NAMES = {'soul-image': 'image', 'hailuo-i2v': 'video'};
  const set = steps($('#vSteps'), [...(p.settings.image_file ? [['upload', 'Upload your image']] : []),
    ...stages.flatMap(s => [[`sub-${s}`, `Submit ${NAMES[s]} request`], [`gen-${s}`, `Higgsfield generates the ${NAMES[s]}`], [`dl-${s}`, `Download the ${NAMES[s]}`]]),
    ['qa', 'Quality check'], ['export', 'Export with AI label']]);
  const show = (file, kind) => {
    const src = `/files/${p.id}/${encodeURIComponent(file)}`;
    $('#vScreen').innerHTML = kind === 'video' ? `<video src="${src}" playsinline muted loop autoplay controls></video>` : `<img class="out" alt="AI image" src="${src}">`;
  };
  const H = {
    async job_started(){ A.status('Sending your approved request to Higgsfield'); await A.go($('#vSteps'), .2, .1); },
    async step(d){ if (/Upload/.test(d.label)){ set('upload', 'on'); } A.status(d.label); },
    async uploaded(){ set('upload', 'ok'); },
    async submitted(d){ const el = set(`sub-${d.stage}`, 'ok', d.request_id.slice(0, 8)); set(`gen-${d.stage}`, 'on'); await A.go(el, .2, .5); await A.tap(); I.log(`Submitted to <b>${esc(d.label)}</b>`); },
    async hf_status(d){ set(`sub-${d.stage}`, 'ok'); const el = set(`gen-${d.stage}`, d.status === 'completed' ? 'ok' : ['failed', 'nsfw', 'canceled'].includes(d.status) ? 'bad' : 'on', d.status.replace('_', ' ')); A.status(`Higgsfield: ${d.status.replace('_', ' ')}`); await A.go(el, .2, .5); },
    async tick(d){ $('#vElapsed').textContent = d.elapsed + 's'; },
    async hf_output(d){ set(`dl-${d.stage}`, 'ok'); show(d.file, d.kind); await A.go($('#vScreen'), .5, .5); await A.tap(); I.log(`Received the ${d.kind} from Higgsfield`); },
    async qa(d){ set('qa', d.passed ? 'ok' : 'bad', d.checks.map(c => c.ok ? '✓' : '✗').join(' ')); },
    async exported(d){
      set('export', 'ok'); A.status('Exported · labelled AI-generated', 'done');
      dl.href = `/files/${p.id}/${encodeURIComponent(d.final)}`; dl.setAttribute('download', d.final); dl.removeAttribute('aria-disabled');
      await A.go(dl, .5, .5); I.log(`Exported to <span class="mono">${esc(d.dir)}</span>`, 'ok'); videoBudget();
    },
    async failed(d){ A.status('Needs attention', 'wait'); $('#vSteps').insertAdjacentHTML('beforeend', `<div class="step bad"><i></i><span>${esc(d.error)}</span></div>`); videoBudget(); },
    async retrying(d){ I.log(`Retrying after: ${esc(d.error)}`, 'warn'); },
    async cancelled(){ $('#vSteps').insertAdjacentHTML('beforeend', '<div class="step bad"><i></i><span>Cancelled</span></div>'); videoBudget(); },
    async job_done(){ videoRefresh(); },
  };
  const out = p.result && p.result.outputs; if (out && ctx){ const last = out['hailuo-i2v'] || out['soul-image']; if (last) show(last.file, last.kind); }
  ctx.onEnd = () => videoRefresh();
  ctx.es = follow(p.job.id, TERMINAL.includes(p.job.status), H, ctx);
}

/* =====================================================================================
   Planner & Review
   ===================================================================================== */
const P = {start: null, items: [], ctx: null, planJob: null};
function monday(iso){ const d = new Date(iso + 'T00:00:00'); const k = (d.getDay() + 6) % 7; d.setDate(d.getDate() - k); return d.toISOString().slice(0, 10); }
function addDays(iso, n){ const d = new Date(iso + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
async function plannerInit(){
  P.start = monday(istDate());
  $('#pBrand').innerHTML = brandOpts();
  $('#pPrev').addEventListener('click', () => { P.start = addDays(P.start, -7); plannerRefresh(); });
  $('#pNext').addEventListener('click', () => { P.start = addDays(P.start, 7); plannerRefresh(); });
  $('#pToday').addEventListener('click', () => { P.start = monday(istDate()); plannerRefresh(); });
  $('#pForm').addEventListener('submit', async e => {
    e.preventDefault(); const brief = $('#pBrief').value.trim(); if (brief.length < 3) return I.toast('Tell Claude what happened this week first.');
    $('#pGo').disabled = true;
    try { const r = await I.api('/api/plans', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({brand: $('#pBrand').value, brief, start: P.start})});
      $('#pBrief').value = ''; I.log('Planner · Claude is planning the week'); const p = await I.api(`/api/projects/${r.id}`); planFollow(p);
    } catch (err){ I.toast(esc(err.message)); }
    $('#pGo').disabled = false;
  });
  $('#pAutoSave').addEventListener('click', async () => {
    try { await I.api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({automation_enabled: $('#pAutoOn').checked, automation_time: $('#pAutoTime').value})}); I.toast('Daily automation saved.'); autoUI(); } catch (e){ I.toast(esc(e.message)); }
  });
  $('#pAutoRun').addEventListener('click', async () => { try { const r = await I.api('/api/automation/run-now', {method: 'POST'}); I.toast(r.drafted.length ? `Drafting ${r.drafted.length} post(s) for today. Watch Script Studio.` : 'Nothing planned for today is still an idea.'); plannerRefresh(); } catch (e){ I.toast(esc(e.message)); } });
}
async function autoUI(){
  try { const s = await I.api('/api/settings'); $('#pAutoOn').checked = !!s.automation_enabled; $('#pAutoTime').value = s.automation_time || '09:00';
    $('#pAutoTag').textContent = s.automation_enabled ? `On · ${s.automation_time} IST` : 'Off'; $('#pAutoTag').className = 'tag ' + (s.automation_enabled ? 'ok' : ''); } catch {}
}
function planFollow(p){
  if (!p.job) return; if (P.ctx){ P.ctx.dead = true; if (P.ctx.es) P.ctx.es.close(); }
  const ctx = P.ctx = {}; const A = anim(ctx, 'planner');
  const H = {
    async job_started(d){ A.status('Claude is planning the week with /ig-plan'); $('#pPlanNote').textContent = 'Planning…'; await A.go($('#pWeek'), .5, .2); },
    async planned(d){
      if (d.day < P.start || d.day > addDays(P.start, 6)){ P.start = monday(d.day); await plannerRefresh(); }
      else { P.items.push({...d, status: 'idea', brand: p.brand}); renderWeek(); }
      const card = document.querySelector(`.pi[data-id="${d.id}"]`); if (card){ await A.go(card, .5, .5); await A.tap(); }
    },
    async exported(d){ A.status(`Planned ${d.items} posts`, 'done'); $('#pPlanNote').innerHTML = [d.assumptions && d.assumptions.length ? '<b>Assumptions:</b> ' + d.assumptions.map(esc).join(' · ') : '', d.engagement && d.engagement.length ? '<b>Engage with:</b> ' + d.engagement.map(esc).join(', ') : ''].filter(Boolean).join('<br>'); I.log(`Week planned · <b>${d.items}</b> posts`, 'ok'); plannerRefresh(); },
    async failed(d){ A.status('Needs attention', 'wait'); $('#pPlanNote').textContent = d.error; },
  };
  ctx.es = follow(p.job.id, TERMINAL.includes(p.job.status), H, ctx);
}
function renderWeek(){
  const today = istDate(); const box = $('#pWeek'); box.innerHTML = '';
  $('#pRange').textContent = `${P.start} → ${addDays(P.start, 6)}`;
  for (let i = 0; i < 7; i++){
    const day = addDays(P.start, i); const d = new Date(day + 'T00:00:00Z');
    const col = document.createElement('div'); col.className = 'day' + (day === today ? ' today' : '');
    col.innerHTML = `<h5><b>${d.toLocaleDateString('en-GB', {weekday: 'short', timeZone: 'UTC'})}</b><span>${d.getUTCDate()}</span></h5>`;
    for (const it of P.items.filter(x => x.day === day)){
      const c = document.createElement('div'); c.className = 'pi st-' + it.status; c.dataset.id = it.id; c.title = it.angle || '';
      c.innerHTML = `<div class="pt">${bchip(it.brand)}<span class="tag ${it.format === 'reel' ? 'blue' : 'violet'}">${esc(it.format)}</span><span>${esc(it.slot)}</span></div><div class="idea">${esc(it.idea)}</div><div class="pt"><span>${esc(it.status)}</span></div>
        <div class="acts">${it.status === 'idea' ? '<button type="button" data-a="draft">Draft</button>' : ''}${it.project_id ? '<button type="button" data-a="open">Open</button>' : ''}${it.status === 'approved' ? '<button type="button" data-a="posted">Posted</button>' : ''}<button type="button" data-a="delete">Delete</button></div>`;
      c.addEventListener('click', async e => {
        const a = e.target.closest('button')?.dataset.a; if (!a) return;
        try {
          if (a === 'draft'){ await I.api(`/api/plan/items/${it.id}/draft`, {method: 'POST'}); I.toast('Drafting it in Script Studio.'); }
          if (a === 'open'){ location.hash = '#script'; dispatchEvent(new HashChangeEvent('hashchange')); const p = await I.api(`/api/projects/${it.project_id}`); S.userPicked = true; scriptOpen(p); }
          if (a === 'posted'){ await I.api(`/api/plan/items/${it.id}`, {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({status: 'posted'})}); }
          if (a === 'delete') return armDelete(e.target, async () => { await I.api(`/api/plan/items/${it.id}`, {method: 'DELETE'}); plannerRefresh(); });
        } catch (err){ I.toast(esc(err.message)); }
        plannerRefresh();
      });
      col.appendChild(c);
    }
    const add = document.createElement('button'); add.type = 'button'; add.className = 'add'; add.textContent = '+ idea';
    add.addEventListener('click', async () => {
      const idea = prompt(`Post idea for ${day}:`); if (!idea || idea.trim().length < 2) return;
      try { await I.api('/api/plan/items', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({brand: $('#pBrand').value, day, idea: idea.trim(), format: 'reel', slot: '19:00'})}); plannerRefresh(); } catch (e){ I.toast(esc(e.message)); }
    });
    col.appendChild(add); box.appendChild(col);
  }
}
async function plannerRefresh(){
  try { const r = await I.api(`/api/plan?start=${P.start}&days=7`); P.items = r.items; renderWeek(); } catch {}
  try {
    const q = (await I.api('/api/review')).sort((a, b) => (a.review === 'pending') === (b.review === 'pending') ? 0 : a.review === 'pending' ? -1 : 1);
    $('#pRevCount').textContent = q.filter(x => x.review === 'pending').length;
    rowsFor($('#pReview'), q, x => `<div class="row">${bchip(x.brand)}<b>${esc(x.title)}</b><span class="tag pill ${x.review === 'pending' ? 'warn' : x.review === 'rejected' ? '' : 'ok'}">${esc(x.review === 'pending' ? 'To review' : x.review)}</span></div>
        <div class="sub">${esc(FMT_LABEL[x.format] || x.format || '')}${x.human_score != null ? ` · human ${Math.round(x.human_score)}` : ''}</div>
        <div class="acts">${x.review === 'pending' ? '<button type="button" data-a="approved">Approve</button><button type="button" data-a="rejected">Reject</button>' : ''}${x.review === 'approved' ? '<button type="button" data-a="posted">I posted it</button>' : ''}<button type="button" data-a="open">Open</button></div>`,
      async (x, a) => {
        if (a && a !== 'open') return review(x.id, a);
        location.hash = '#script'; dispatchEvent(new HashChangeEvent('hashchange'));
        const p = await I.api(`/api/projects/${x.id}`); S.userPicked = true; scriptOpen(p);
      }, 'Drafts waiting for you show up here.');
  } catch {}
}

/* =====================================================================================
   Costs + Settings
   ===================================================================================== */
async function costsRefresh(){
  try {
    const c = await I.api('/api/costs'); const pct = c.spent_inr / Math.max(1, c.budget_inr) * 100;
    $('#cTag').textContent = `${Math.round(pct)}% used`; $('#cTag').className = 'tag ' + (pct > 90 ? 'warn' : 'ok');
    $('#cGauge').innerHTML = `<div class="big">${inr(c.spent_inr)} <small>of ${inr(c.budget_inr)} this month</small></div><div class="bar ${pct <= 100 ? 'ok' : ''}"><i style="width:${Math.min(100, pct)}%"></i></div><div class="sp-note">${inr(c.remaining_inr)} left · USD rate ₹${c.usd_inr}</div>`;
    const prov = {higgsfield: 'Higgsfield', 'claude-local': 'Claude (your plan)'};
    $('#cBy').innerHTML = [['Founder Edit (local)', 0], ['Claude (your plan)', 0], ['Higgsfield', c.by_provider.higgsfield || 0]].map(([k, v]) => `<div class="sp-row"><div class="l"><span>${k}</span><span class="mono"><b>${inr(v)}</b></span></div><div class="bar ok"><i style="width:${Math.min(100, v / Math.max(1, c.budget_inr) * 100)}%"></i></div></div>`).join('');
    $('#cTable').innerHTML = '<div class="tr h"><span>When</span><span>Provider</span><span class="p">Note</span><b>INR</b></div>' + (c.entries.length ? c.entries.map(e => `<div class="tr ${e.counted ? '' : 'no'}"><span class="mono">${esc(new Date(e.ts + (e.ts.endsWith('Z') || e.ts.includes('+') ? '' : 'Z')).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit'}))}</span><span>${esc(prov[e.provider] || e.provider)}</span><span class="p">${esc(e.note)}</span><b>${inr(e.inr)}</b></div>`).join('') : '<div class="emptyq">Nothing spent yet.</div>');
  } catch {}
}
async function settingsRefresh(){
  try {
    const s = await I.api('/api/settings');
    const t = $('#tHfTag'); t.textContent = {set: 'Key saved', incomplete: 'Incomplete', missing: 'No key'}[s.higgsfield_key]; t.className = 'tag ' + (s.higgsfield_key === 'set' ? 'ok' : 'warn');
    $('#tBudget').value = s.monthly_budget_inr; $('#tRate').value = s.usd_inr;
    const c = s.claude; $('#tClaudeTag').textContent = c.available ? 'Connected' : 'Not found'; $('#tClaudeTag').className = 'tag ' + (c.available ? 'ok' : 'warn');
    $('#tClaude').innerHTML = c.available ? `<div><span>Version</span><b>${esc(c.version)}</b></div><div><span>Path</span><b>${esc(c.path)}</b></div><div><span>Billing</span><b>your Claude plan</b></div><div><span>Tools allowed</span><b>Read, Glob, Grep, Skill</b></div>`
      : `<div class="hint">${esc(c.status)}</div>`;
    $('#tPaths').innerHTML = `<div><span>Secrets file</span><b>${esc(s.env_file)}</b></div><div><span>Exports</span><b>${esc(s.export_dir)}</b></div>`;
  } catch {}
}
function settingsInit(){
  $('#tHfForm').addEventListener('submit', async e => {
    e.preventDefault();
    try { await I.api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({higgsfield_key_id: $('#tHfId').value, higgsfield_key_secret: $('#tHfSecret').value})});
      $('#tHfId').value = ''; $('#tHfSecret').value = ''; I.toast('Higgsfield key saved to your local .env.'); I.providers(); settingsRefresh();
    } catch (err){ I.toast(esc(err.message)); }
  });
  $('#tHfClear').addEventListener('click', async e => armDelete(e.target, async () => { await I.api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({clear_higgsfield: true})}); I.toast('Key removed.'); e.target.textContent = 'Remove key'; I.providers(); settingsRefresh(); }));
  $('#tBudgetForm').addEventListener('submit', async e => {
    e.preventDefault();
    try { await I.api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({monthly_budget_inr: Number($('#tBudget').value), usd_inr: Number($('#tRate').value)})}); I.toast('Budget saved.'); settingsRefresh(); } catch (err){ I.toast(esc(err.message)); }
  });
}

/* ---------- review alerts (popup + Sarvam phone call) ---------- */
const SV_IDS = {SARVAM_ORG_ID: 'Org id', SARVAM_WORKSPACE_ID: 'Workspace id', SARVAM_APP_ID: 'Agent (app) id', SARVAM_APP_VERSION: 'Agent version', SARVAM_CONNECTION_ID: 'Connection id', SARVAM_AGENT_PHONE_NUMBER: 'Agent phone number'};
async function alertsRefresh(){
  try {
    const a = await I.api('/api/alerts');
    $('#tAlertTag').textContent = a.ready ? 'Calls ready' : 'Popup only'; $('#tAlertTag').className = 'tag ' + (a.ready ? 'ok' : 'warn');
    $('#tPopup').checked = a.popup; $('#tAfter').value = a.call_after_min; $('#tQuiet').value = a.quiet_hours; $('#tMax').value = a.max_calls;
    $('#tPhone').placeholder = a.my_phone || '+91…'; $('#tMyName').value = a.my_name || '';
    $('#tSvKey').placeholder = a.api_key === 'set' ? 'saved · leave empty to keep it' : 'paste your Sarvam API key';
    $('#tSvSecret').placeholder = a.webhook_secret === 'set' ? 'saved · leave empty to keep it' : 'optional';
    $('#tSvIds').innerHTML = Object.entries(SV_IDS).map(([k, l]) => `<label class="field grow">${l}<input type="text" data-id="${k}" value="${esc(a.ids[k] || '')}" spellcheck="false"></label>`).join('');
    $('#tSvHeader').value = a.auth_header; $('#tSvUrl').value = a.public_url || '';
    $('#tAlertState').innerHTML = (a.missing.length ? `<div class="hint">Still needed for calls: <b>${esc(a.missing.join(', '))}</b></div>` : '<div><span>Phone calls</span><b>ready</b></div>')
      + (a.key_hint && a.key_hint.from ? `<div><span>Key in use</span><b>${esc(a.key_hint.shows)} · ${a.key_hint.length} chars · ${esc(a.key_hint.kind)}</b></div>` : '')
      + (a.tunnel ? `<div><span>Call report link</span><b>${esc(a.tunnel)}</b></div>` : '') + (a.tunnel_error ? `<div class="hint"><b>${esc(a.tunnel_error)}</b></div>` : '');
  } catch {}
}
function alertsInit(){
  $('#tAlertForm').addEventListener('submit', async e => {
    e.preventDefault();
    const ids = {}; document.querySelectorAll('#tSvIds [data-id]').forEach(i => ids[i.dataset.id] = i.value.trim());
    const body = {popup: $('#tPopup').checked, call_after_min: Number($('#tAfter').value) || 10, quiet_hours: $('#tQuiet').value.trim(), max_calls: Number($('#tMax').value) || 3,
      my_name: $('#tMyName').value, ids, auth_header: $('#tSvHeader').value.trim(), public_url: $('#tSvUrl').value.trim()};
    if ($('#tPhone').value.trim()) body.my_phone = $('#tPhone').value.trim();
    if ($('#tSvKey').value.trim()) body.api_key = $('#tSvKey').value.trim();
    if ($('#tSvSecret').value.trim()) body.webhook_secret = $('#tSvSecret').value.trim();
    if ($('#tSvPaste').value.trim()) body.paste = $('#tSvPaste').value;
    try { const r = await I.api('/api/alerts', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      $('#tSvKey').value = ''; $('#tSvSecret').value = ''; $('#tPhone').value = ''; $('#tSvPaste').value = '';
      const left = r.missing.length ? ` Still needed: ${esc(r.missing.join(', '))}.` : ' Phone calls are ready. Press Test call.';
      I.toast((r.filled && r.filled.length ? `Filled ${esc(r.filled.join(', '))}.` : 'Review alerts saved to your local .env.') + left); alertsRefresh();
    } catch (err){ I.toast(esc(err.message)); }
  });
  $('#tTestCall').addEventListener('click', async e => {
    e.target.disabled = true; I.toast('Calling your phone…');
    try { await I.api('/api/alerts/test-call', {method: 'POST'}); I.toast('Call placed. Your phone should ring in a few seconds.'); }
    catch (err){ I.toast(esc(err.message)); }
    e.target.disabled = false; alertsRefresh();
  });
  $('#tSvClear').addEventListener('click', async e => armDelete(e.target, async () => { await I.api('/api/alerts', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({clear_keys: true})}); I.toast('Sarvam keys removed.'); e.target.textContent = 'Remove keys'; alertsRefresh(); }));
}

/* ---------- wiring ---------- */
let started = false;
async function start(){
  if (started) return; started = true;
  for (let i = 0; i < 40 && !I.brands.length; i++) await sleep(100);
  scriptInit(); videoInit(); plannerInit(); settingsInit(); alertsInit();
  try { const c = await I.api('/api/claude'); $('#sClaudeTag').textContent = c.available ? 'Claude connected' : 'Claude not found'; $('#sClaudeTag').className = 'tag ' + (c.available ? 'violet' : 'warn'); } catch {}
  onView(I.view);
  setInterval(() => { const v = I.view; if (v === 'script') scriptRefresh(); if (v === 'video') videoRefresh(); if (v === 'planner') plannerRefresh(); if (v === 'costs') costsRefresh(); }, 3000);
  setInterval(() => { if (I.view !== 'script') scriptRefresh(); if (I.view !== 'video') videoRefresh(); }, 10000);
}
async function keyTag(){
  try { const v = await I.api('/api/video/models'); $('#vKeyTag').textContent = v.provider.configured ? 'Key set' : 'No key · add it in Settings'; $('#vKeyTag').className = 'tag ' + (v.provider.configured ? 'ok' : 'warn'); } catch {}
}
function onView(v){
  if (!started) return;
  const idle = {script: 'Write a brief to draft with Claude', video: 'Describe a scene to get a Higgsfield estimate', planner: 'Plan the week or review drafts', costs: 'Spend this month', settings: 'Keys, budget and Claude'}[v];
  if (idle) I.setStatus(idle, 'idle');
  if (v === 'script') scriptRefresh();
  if (v === 'video'){ videoRefresh(); videoBudget(); keyTag(); }
  if (v === 'planner'){ plannerRefresh(); autoUI(); }
  if (v === 'costs') costsRefresh();
  if (v === 'settings') { settingsRefresh(); alertsRefresh(); }
}
addEventListener('icos:view', e => onView(e.detail));
addEventListener('hashchange', () => { const k = location.hash.slice(1); const b = document.querySelector(`#nav button[data-view="${k}"]`); if (b && I.view !== k) b.click(); });
start();
})();
