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
  if (!cases.length) { panel.innerHTML = '<h2>Case</h2><div class="status">No cases yet. Scan a suspect pack in the field app.</div>'; return; }
  const c = cases.find((x) => x.case_id === selectedCase) || cases[0];
  selectedCase = c.case_id;
  const reasons = c.reasons || [];
  const onlyDiversion = reasons.some((r) => /diversion/i.test(r)) && !reasons.some((r) => /copied|never issued|check digit|fake variant|belongs to lot/i.test(r));
  const kind = onlyDiversion ? 'Suspected diversion' : 'Suspected counterfeit';
  const evs = lastEvents.filter((e) => (e.data && e.data.case_id === c.case_id) || (c.session_id && c.session_id !== 'REST' && e.session_id === c.session_id))
    .slice().reverse().slice(-8);
  const timeline = evs.length ? evs.map((e) => `<li class="${e.level}"><span>${esc(e.message)}</span><time>${esc(e.at.slice(11, 19))}</time></li>`).join('')
    : '<li><span>Opened from the field app</span></li>';
  const lab = c.status === 'sent_to_lab' ? '<span class="pill" style="background:var(--light);color:var(--navy)">Sample at lab</span>' : '';
  panel.innerHTML = `
    <div class="row" style="gap:8px;flex-wrap:wrap"><span class="pill big" style="background:var(--navy);color:#fff">${esc(c.case_id)}</span>
      <span class="pill big" style="background:var(--red-l);color:var(--red)">${kind}</span>${reportPill(c)}${lab}</div>
    <div class="status" style="margin:8px 0 4px">${esc(c.brand)} · lot ${esc(c.lot)} · SN ${esc(c.serial)} · ${esc(c.city)} · ${esc(c.created_at.slice(0, 16).replace('T', ' '))}</div>
    <ul class="reasons">${reasons.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
    <h3>Agent action log</h3>
    <ol class="timeline">${timeline}</ol>
    <div class="row" style="gap:8px;margin-top:10px;flex-wrap:wrap">
      ${c.regulator_report.status === 'awaiting_approval' ? `<button class="btn-maroon" onclick="act('${c.case_id}','approve')">Approve report</button>` : ''}
      ${c.status !== 'sent_to_lab' && c.status !== 'cancelled' ? `<button class="btn-navy" onclick="act('${c.case_id}','lab')">Send to lab</button>` : ''}
      ${c.regulator_report.status === 'awaiting_approval' ? `<button class="btn-ghost" onclick="act('${c.case_id}','reject')">Reject</button>` : ''}
      <button class="btn-ghost" onclick="document.getElementById('draft').style.display='block'">View draft report</button>
    </div>
    <pre id="draft" class="draft">${esc(c.regulator_report.draft)}</pre>`;
}

// ------------------------------------------------------------------ refresh
async function refresh() {
  const [m, cases, events, reviews, sessions, hot] = await Promise.all([
    get('/api/metrics'), get('/api/cases'), get('/api/events?limit=60'), get('/api/reviews'), get('/api/sessions'), get('/api/hotspots')]);
  lastEvents = events;
  $('kScans').textContent = m.scans;
  $('kSuspect').textContent = m.counterfeit ?? m.by_verdict.SUSPECT;
  $('kDiv').textContent = m.diversion ?? 0;
  $('kAuto').textContent = m.automation_rate == null ? '–' : `${m.automation_rate}%`;
  $('kLat').textContent = m.avg_voice_latency_ms == null ? '–' : `${(m.avg_voice_latency_ms / 1000).toFixed(2)} s`;
  $('kCost').textContent = m.est_cost_per_scan_usd == null ? '–' : `$${m.est_cost_per_scan_usd}`;
  $('awaiting').textContent = m.awaiting_approval ? `${m.awaiting_approval} awaiting approval` : '';
  drawMap(hot);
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
async function act(id, what) { await post(`/api/cases/${id}/${what}`, { by: 'investigator (demo)' }); closeDraft(); tick(); }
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
