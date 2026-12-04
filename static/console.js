const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const get = async (u) => {
  const r = await fetch(u, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${u} returned ${r.status}`);
  return r.json();
};
const post = async (u, body = {}) => {
  const r = await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return r.json();
};
let selectedCase = null;
let lastEvents = [];
let scope = 'india';
const REGS = { CDSCO: 'CDSCO (India)', US_FDA: 'US FDA MedWatch', WHO_GSMS: 'WHO GSMS' };
const regChoice = {};

// ------------------------------------------------------------------ map
// Stylised outline of India (lon, lat), simplified for display only.
const OUTLINE = [[68.2,23.5],[70.0,20.8],[72.6,21.3],[72.8,19.0],[73.7,15.5],[74.8,12.8],[76.2,10.0],[77.5,8.1],[78.2,9.2],[79.8,10.3],
  [80.3,13.1],[80.1,15.6],[82.3,16.8],[83.3,17.7],[85.8,19.8],[86.9,21.0],[88.2,21.7],[89.0,21.9],[88.8,22.9],[88.6,24.3],[88.1,25.6],
  [89.9,26.0],[91.9,26.6],[95.0,27.6],[97.2,28.2],[96.0,26.6],[94.6,24.8],[93.4,22.6],[92.4,23.6],[92.0,24.9],[90.0,25.2],[89.7,26.6],
  [88.1,27.9],[85.9,26.6],[84.0,27.4],[81.0,28.8],[80.1,30.2],[79.0,31.0],[78.7,32.5],[79.4,33.3],[78.9,34.4],[77.8,35.5],[76.0,36.0],
  [74.4,35.6],[73.8,34.3],[74.5,32.8],[75.1,32.2],[74.6,31.0],[73.9,30.0],[72.0,28.3],[70.5,27.8],[69.6,26.5],[70.0,25.4],[68.8,24.3]];
const proj = ([lon, lat]) => [20 + (lon - 67.5) * 12.1, 15 + (37.0 - lat) * 13.2];
const COLORS = { counterfeit: '#c5221f', diversion: '#e37400', verified: '#1e8e3e', uncertain: '#9aa0a6' };

function drawMap(points) {
  const svg = $('map');
  svg.setAttribute('viewBox', '0 0 400 430');
  const outline = OUTLINE.map(proj).map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  let grid = '';
  for (let lat = 10; lat <= 35; lat += 5) { const [, y] = proj([0, lat]); grid += `<line x1="0" x2="400" y1="${y}" y2="${y}" class="gl"/>`; }
  for (let lon = 70; lon <= 95; lon += 5) { const [x] = proj([lon, 0]); grid += `<line y1="0" y2="430" x1="${x}" x2="${x}" class="gl"/>`; }
  const xy = points.map((p) => proj([p.lon, p.lat]));
  const pins = points.map((p, i) => {
    const [x, y] = xy[i];
    // keep labels of nearby pins apart: push the label outwards, away from the neighbour
    const near = xy.findIndex(([x2, y2], j) => j !== i && Math.abs(x2 - x) < 60 && Math.abs(y2 - y) < 40);
    let lx = x, anchor = 'middle', ly;
    const total = p.counterfeit + p.diversion + p.verified + p.uncertain;
    const kind = p.counterfeit ? 'counterfeit' : p.diversion ? 'diversion' : p.verified ? 'verified' : 'uncertain';
    const r = 7 + 5 * Math.sqrt(total);
    ly = y + r + 14;
    if (near !== -1) { anchor = xy[near][0] > x ? 'end' : 'start'; lx = anchor === 'end' ? x - r - 4 : x + r + 4; ly = y + 4; }
    const tip = `${p.city}: ${p.counterfeit} suspected counterfeit, ${p.diversion} diversion, ${p.verified} matched, ${p.uncertain} uncertain`;
    return `<g class="pin"><title>${esc(tip)}</title>
      <circle cx="${x}" cy="${y}" r="${r + 5}" fill="${COLORS[kind]}" opacity=".18"/>
      <circle cx="${x}" cy="${y}" r="${r}" fill="${COLORS[kind]}" stroke="#fff" stroke-width="2"/>
      <text x="${x}" y="${y + 4}" class="cnt">${total}</text>
      <text x="${lx}" y="${ly}" class="city" style="text-anchor:${anchor}">${esc(p.city)}</text></g>`;
  }).join('');
  svg.innerHTML = `${grid}<polygon points="${outline}" class="india"/>${pins}` +
    (points.length ? '' : '<text x="200" y="215" class="empty">No scans yet</text>');
}

// Stylised world (lon, lat) for the global view: where suspect packs were found and where diverted lots were meant to go.
const WORLD = [
  [[-168,66],[-140,70],[-95,73],[-62,66],[-55,52],[-66,45],[-75,35],[-81,25],[-90,30],[-97,26],[-97,20],[-87,21],[-83,10],[-78,8],[-90,14],[-105,20],[-112,30],[-118,34],[-124,40],[-125,49],[-135,58],[-150,60],[-165,62]],
  [[-50,60],[-42,60],[-20,70],[-20,82],[-60,82],[-70,77],[-55,68]],
  [[-78,8],[-60,10],[-50,0],[-35,-6],[-40,-22],[-48,-28],[-58,-38],[-65,-55],[-72,-50],[-74,-40],[-71,-18],[-81,-5],[-80,2]],
  [[-10,36],[-9,43],[-2,44],[-5,48],[2,51],[8,54],[10,58],[5,62],[15,69],[28,71],[40,67],[45,60],[40,48],[30,45],[28,41],[22,37],[15,38],[12,44],[8,44],[3,43],[-2,37]],
  [[-5,50],[1,51],[0,53],[-3,56],[-6,58],[-5,55],[-3,54],[-5,52]],
  [[-17,15],[-17,21],[-10,30],[-6,36],[10,37],[20,32],[32,31],[35,28],[43,12],[51,12],[42,-2],[40,-15],[35,-25],[20,-35],[18,-30],[12,-18],[13,-8],[9,4],[-8,4],[-15,10]],
  [[44,-25],[47,-25],[50,-15],[49,-12],[44,-17]],
  [[28,41],[36,36],[35,30],[43,12],[52,16],[57,23],[60,25],[67,25],[72,21],[77,8],[80,14],[87,22],[92,22],[98,16],[100,6],[104,1],[106,10],[109,12],[108,21],[117,24],[122,30],[121,39],[127,38],[130,43],[140,48],[142,55],[155,59],[163,60],[180,66],[180,70],[140,73],[110,77],[80,73],[68,69],[45,68],[40,67],[45,60],[40,48],[50,45],[47,42],[40,41]],
  [[95,5],[106,-6],[115,-8],[125,-8],[119,-4],[118,1],[110,2],[104,-1],[98,2]],
  [[130,31],[135,34],[140,36],[142,40],[141,43],[145,44],[140,41],[136,37],[131,34]],
  [[114,-22],[115,-34],[130,-32],[138,-35],[146,-39],[150,-37],[153,-28],[146,-19],[142,-11],[136,-12],[130,-12],[122,-17]]];
const wproj = ([lon, lat]) => [300 + lon * 1.6, 215 - (lat - 15) * 1.6];

function drawWorld(view) {
  const svg = $('map');
  const land = WORLD.map((poly) => `<polygon class="land" points="${poly.map(wproj).map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ')}"/>`).join('');
  const flows = (view.flows || []).map((f) => {
    const [x1, y1] = wproj([f.from_lon, f.from_lat]); const [x2, y2] = wproj([f.to_lon, f.to_lat]);
    const cx = (x1 + x2) / 2, cy = Math.min(y1, y2) - 40;
    return `<g><title>${esc(`Lot ${f.lots.join(', ')}: released for ${f.from}, found in ${f.to} (${f.count} scan${f.count > 1 ? 's' : ''})`)}</title>
      <path class="flow" d="M${x1},${y1} Q${cx},${cy} ${x2},${y2}"/><circle cx="${x1}" cy="${y1}" r="5" fill="#e37400"/>
      <text x="${x1 + 7}" y="${y1 + 14}" class="mkt">${esc(f.from)} · lot ${esc(f.lots.join(', '))}</text></g>`;
  }).join('');
  const pins = (view.points || []).map((p) => {
    const [x, y] = wproj([p.lon, p.lat]);
    const kind = p.counterfeit ? 'counterfeit' : p.diversion ? 'diversion' : p.verified ? 'verified' : 'uncertain';
    const total = p.counterfeit + p.diversion + p.verified + p.uncertain;
    return `<g><title>${esc(`${p.city}: ${p.counterfeit} suspected counterfeit, ${p.diversion} diversion, ${p.verified} matched`)}</title>
      <circle cx="${x}" cy="${y}" r="${3 + 1.5 * Math.sqrt(total)}" fill="${COLORS[kind]}" stroke="#fff" stroke-width="1"/></g>`;
  }).join('');
  svg.setAttribute('viewBox', '0 0 600 430');
  svg.innerHTML = `${land}${flows}${pins}` + ((view.points || []).length ? '' : '<text x="300" y="215" class="empty">No scans yet</text>');
}

function setScope(s) {
  scope = s;
  $('vIndia').classList.toggle('on', s === 'india'); $('vGlobal').classList.toggle('on', s === 'global');
  $('flowLegend').style.display = s === 'global' ? 'inline' : 'none';
  tick();
}

// ------------------------------------------------------------------ case panel
function reportPill(c) {
  const rr = c.regulator_report.status;
  const map = { awaiting_approval: ['Report awaiting approval', 'var(--amber-l)', 'var(--amber)'], approved: ['Report approved', 'var(--green-l)', 'var(--green)'],
    rejected: ['Report rejected', 'var(--light)', 'var(--grey)'], withdrawn: ['Withdrawn from field', 'var(--light)', 'var(--grey)'] };
  const [t, bg, fg] = map[rr] || [rr, 'var(--light)', 'var(--navy)'];
  return `<span class="pill" style="background:${bg};color:${fg}">${t}</span>`;
}

function renderCase(cases) {
  const panel = $('casePanel');
  if (!cases.length) { panel.dataset.html = ''; panel.innerHTML = '<h2>Case</h2><div class="status">No cases yet. Scan a suspect pack in the field app.</div>'; return; }
  const c = cases.find((x) => x.case_id === selectedCase) || cases[0];
  selectedCase = c.case_id;
  const reasons = c.reasons || [];
  const onlyDiversion = reasons.some((r) => /diversion/i.test(r)) && !reasons.some((r) => /copied|never issued|check digit|fake variant|belongs to lot/i.test(r));
  const kind = onlyDiversion ? 'Suspected diversion' : 'Suspected counterfeit';
  const evs = lastEvents.filter((e) => (e.data && e.data.case_id === c.case_id) || (c.session_id && c.session_id !== 'REST' && e.session_id === c.session_id))
    .slice().reverse().slice(-8);
  const timeline = evs.length ? evs.map((e) => `<li class="${e.level}"><span>${esc(e.message)}</span><time>${esc(e.at.slice(11, 19))}</time></li>`).join('')
    : '<li><span>Opened from the field app</span></li>';
  const rr = c.regulator_report;
  const reg = regChoice[c.case_id] || rr.regulator || 'CDSCO';
  const drafts = rr.drafts || { [reg]: rr.draft };
  const scan = c._scan || {};
  const ev = scan.evidence || c.evidence || [];
  const photo = ev.find((e) => e.kind === 'photo'); const audio = ev.find((e) => e.kind === 'audio');
  const evHtml = ev.length ? `<div class="evidence">${photo ? `<a href="${photo.url}" target="_blank"><img src="${photo.url}" alt="Pack photo saved as evidence"></a>` : ''}
      ${audio ? `<audio controls preload="metadata" src="${audio.url}"></audio>` : ''}<span class="status" style="font-size:11px">Evidence · ${esc((photo || audio).uri.split('://')[0] === 'gs' ? 'Cloud Storage' : 'stored')}</span></div>` : '';
  const sr = scan.second_read;
  const seen = sr ? Object.values(sr.agrees || {}).filter((v) => v !== null && v !== undefined) : [];
  const srState = !sr ? '' : !seen.length ? 'none' : seen.every(Boolean) ? 'ok' : 'bad';
  const srText = { none: 'no lot or serial visible in the saved photo (point the camera at the label)', ok: 'matches the spoken read', bad: 'differs from the spoken read, check the photo' }[srState];
  const srHtml = sr ? `<div class="second ${srState === 'bad' ? 'bad' : ''}">Extraction agent (photo)${srState === 'none' ? '' : `: lot ${esc(sr.lot || '?')}, SN ${esc(sr.serial || '?')}${sr.expiry ? ', exp ' + esc(sr.expiry) : ''}`} · ${srText}${(sr.observations || []).length ? ' · ' + esc(sr.observations.slice(0, 2).join('; ')) : ''}</div>` : '';
  const triage = c.triage_minutes != null ? `<span class="pill" style="background:var(--light);color:var(--navy)">Triaged in ${c.triage_minutes < 1 ? Math.round(c.triage_minutes * 60) + ' s' : c.triage_minutes.toFixed(1) + ' min'}</span>` : '';
  const lab = c.status === 'sent_to_lab' ? '<span class="pill" style="background:var(--light);color:var(--navy)">Sample at lab</span>' : '';
  const html = `
    <div class="row" style="gap:8px;flex-wrap:wrap"><span class="pill big" style="background:var(--navy);color:#fff">${esc(c.case_id)}</span>
      <span class="pill big" style="background:var(--red-l);color:var(--red)">${kind}</span>${reportPill(c)}${lab}${triage}</div>
    <div class="status" style="margin:8px 0 4px">${esc(c.brand)} · lot ${esc(c.lot)} · SN ${esc(c.serial)} · ${esc(c.city)} · ${esc(c.created_at.slice(0, 16).replace('T', ' '))}</div>
    <ul class="reasons">${reasons.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
    ${evHtml}${srHtml}
    <h3>Agent action log</h3>
    <ol class="timeline">${timeline}</ol>
    <div class="row" style="gap:8px;margin-top:10px;flex-wrap:wrap">
      ${rr.status === 'awaiting_approval' ? `<select class="regsel" onchange="chooseReg('${c.case_id}', this.value)">${Object.keys(REGS).filter((k) => drafts[k]).map((k) => `<option value="${k}" ${k === reg ? 'selected' : ''}>${REGS[k]}</option>`).join('')}</select>
        <button class="btn-maroon" onclick="act('${c.case_id}','approve')">Approve report</button>` : ''}
      ${c.status !== 'sent_to_lab' && c.status !== 'cancelled' ? `<button class="btn-navy" onclick="act('${c.case_id}','lab')">Send to lab</button>` : ''}
      ${c.regulator_report.status === 'awaiting_approval' ? `<button class="btn-ghost" onclick="act('${c.case_id}','reject')">Reject</button>` : ''}
      <button class="btn-ghost" onclick="document.getElementById('draft').style.display='block'">View draft report</button>
    </div>
    <pre id="draft" class="draft">${esc(drafts[reg] || rr.draft)}

— drafted by ${esc(rr.drafted_by || 'template')}</pre>`;
  // Re-render only when something changed and no evidence audio is playing, so the player is not reset.
  const playing = [...panel.querySelectorAll('audio')].some((a) => !a.paused && !a.ended);
  if (html === panel.dataset.html || playing) return;
  panel.dataset.html = html;
  panel.innerHTML = html;
}

// ------------------------------------------------------------------ refresh
async function refresh() {
  const [m, cases, events, reviews, sessions, hot, scans] = await Promise.all([
    get('/api/metrics'), get('/api/cases'), get('/api/events?limit=60'), get('/api/reviews'), get('/api/sessions'),
    get(`/api/hotspots?scope=${scope}`), get('/api/scans')]);
  lastEvents = events;
  const byScan = Object.fromEntries(scans.map((s) => [s.scan_id, s]));
  cases.forEach((c) => { c._scan = byScan[c.scan_id]; });
  $('kTriage').textContent = m.avg_triage_minutes == null ? '–' : (m.avg_triage_minutes < 1 ? `${Math.round(m.avg_triage_minutes * 60)} s` : `${m.avg_triage_minutes} min`);
  $('kScans').textContent = m.scans;
  $('kSuspect').textContent = m.counterfeit ?? m.by_verdict.SUSPECT;
  $('kDiv').textContent = m.diversion ?? 0;
  $('kAuto').textContent = m.automation_rate == null ? '–' : `${m.automation_rate}%`;
  $('kLat').textContent = m.avg_voice_latency_ms == null ? '–' : `${(m.avg_voice_latency_ms / 1000).toFixed(2)} s`;
  $('kCost').textContent = m.est_cost_per_scan_usd == null ? '–' : `$${m.est_cost_per_scan_usd}`;
  $('awaiting').textContent = m.awaiting_approval ? `${m.awaiting_approval} awaiting approval` : '';
  if (scope === 'global') drawWorld(hot); else drawMap(hot);
  const draft = document.getElementById('draft');
  if (!draft || draft.style.display !== 'block') renderCase(cases);

  $('caseList').innerHTML = cases.length ? cases.map((c) => `
    <div class="caserow ${c.case_id === selectedCase ? 'sel' : ''}" onclick="selectCase('${c.case_id}')">
      <b>${esc(c.case_id)}</b><span>${esc(c.brand)} · ${esc(c.lot)} · ${esc(c.city)}</span>${reportPill(c)}</div>`).join('')
    : '<div class="status">No cases yet.</div>';

  $('reviews').innerHTML = reviews.length ? reviews.map((r) => `
    <div class="caserow"><b style="color:var(--amber)">${esc(r.review_id)}</b><span>${esc(r.reason)}</span>
    ${r.status === 'queued' ? `<button class="btn-ghost" onclick="resolve('${r.review_id}')">Resolve</button>` : '<span class="pill" style="background:var(--green-l);color:var(--green)">resolved</span>'}</div>`).join('')
    : '<div class="status">Empty.</div>';

  $('events').innerHTML = events.slice(0, 25).map((e) => `<div class="ev ${e.level}"><time>${esc(e.at.slice(11, 19))}</time><span>${esc(e.message)}</span></div>`).join('') || '<div class="status">Nothing yet.</div>';

  $('sessions').innerHTML = sessions.slice(-8).reverse().map((s) => `<tr><td>${esc(s.session_id)}</td><td>${esc(s.city || '')}</td><td>${s.scans ?? 0}</td>
    <td>${s.avg_latency_ms ? (s.avg_latency_ms / 1000).toFixed(2) + ' s' : '–'}</td><td>${s.audio_in_s ?? 0}s / ${s.audio_out_s ?? 0}s</td>
    <td>${s.est_cost_usd != null ? '$' + s.est_cost_usd : '–'}</td></tr>`).join('');
}

function closeDraft() { const d = document.getElementById('draft'); if (d) d.style.display = 'none'; }
function selectCase(id) { selectedCase = id; closeDraft(); tick(); }
async function act(id, what) {
  await post(`/api/cases/${id}/${what}`, { by: 'investigator (demo)', regulator: regChoice[id] });
  closeDraft(); tick();
}
function chooseReg(id, reg) { regChoice[id] = reg; const d = document.getElementById('draft'); const open = d && d.style.display === 'block'; closeDraft(); tick().then(() => { if (open) document.getElementById('draft').style.display = 'block'; }); }
async function resolve(id) { await post(`/api/reviews/${id}/resolve`, { note: 'checked by reviewer' }); tick(); }

$('askForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const q = $('askInput').value.trim(); if (!q) return;
  const box = $('answer'); box.style.display = 'block'; box.innerHTML = '<span class="status">Gemini is reading the cases…</span>';
  $('askBtn').disabled = true;
  try {
    const r = await post('/api/ask', { question: q });
    box.innerHTML = `<div class="row" style="justify-content:space-between"><b>&#10022; ${esc(q)}</b><button class="btn-ghost" onclick="this.closest('.answer').style.display='none'">Close</button></div>
      <div class="ans">${esc(r.answer || r.detail || 'No answer')}</div><div class="status" style="font-size:11px">Answered by ${esc(r.model || '')}</div>`;
  } catch (err) { box.innerHTML = `<span style="color:var(--red)">Ask failed: ${esc(err.message)}</span>`; }
  $('askBtn').disabled = false;
});

document.querySelectorAll('[data-p]').forEach((b) => b.addEventListener('click', async () => {
  const r = await post('/api/verify', JSON.parse(b.dataset.p));
  $('quickResult').innerHTML = `<b>${esc(r.verdict)}</b> (${r.total_ms} ms): ${r.reasons.map(esc).join('; ')}`;
  tick();
}));

async function loadAgents() {
  try {
    const a = await get('/api/agents');
    $('adkPill').textContent = a.adk ? 'Google ADK' : 'ADK off';
    $('agents').innerHTML = a.agents.map((x) => `<div class="agent"><b>${esc(x.name)}</b><i>${esc(x.kind)}</i><span>${esc(x.role)}</span></div>`).join('') +
      `<div class="sinks">${[['Gemini agents', a.gemini_agents ? a.agent_model : null], ['Firestore', a.cloud.store === 'firestore' ? 'on' : null],
        ['Evidence bucket', a.cloud.evidence_bucket], ['BigQuery', a.cloud.bigquery], ['Pub/Sub', a.cloud.pubsub],
        ['Vertex AI Search', a.cloud.vertex_search_engine], ['GS1 live API', a.cloud.gs1_live_api ? 'on' : null]]
        .map(([k, v]) => `<span class="pill" style="background:${v ? 'var(--green-l)' : 'var(--light)'};color:${v ? 'var(--green)' : 'var(--grey)'}" title="${esc(v || 'not configured: in-memory / fallback')}">${k}${v ? ' ✓' : ' · off'}</span>`).join('')}</div>`;
  } catch (e) { /* optional panel */ }
}
loadAgents();
setInterval(loadAgents, 15000);

async function tick() {
  try {
    await refresh();
    const u = $('updated'); u.textContent = `Live · updated ${new Date().toLocaleTimeString([], { hour12: false })}`; u.style.color = 'var(--green)';
  } catch (e) {
    const u = $('updated'); u.textContent = `Connection problem, retrying… (${e.message || e})`; u.style.color = 'var(--red)';
  }
}
tick();
setInterval(tick, 2000);
