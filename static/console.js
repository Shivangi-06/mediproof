const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const get = async (u) => {
  const r = await fetch(u, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${u} returned ${r.status}`);
  return r.json();
};
const post = async (u, body = {}) => (await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();

function statusPill(c) {
  const rr = c.regulator_report.status;
  const map = { awaiting_approval: ['Report awaiting approval', 'var(--amber-l)', 'var(--amber)'], approved: ['Report approved', 'var(--green-l)', 'var(--green)'],
    rejected: ['Report rejected', 'var(--light)', 'var(--grey)'], withdrawn: ['Withdrawn from field', 'var(--light)', 'var(--grey)'] };
  const [t, bg, fg] = map[rr] || [rr, 'var(--light)', 'var(--navy)'];
  return `<span class="pill" style="background:${bg};color:${fg}">${t}</span>`;
}

async function refresh() {
  const [m, cases, events, reviews, sessions, cfg] = await Promise.all([
    get('/api/metrics'), get('/api/cases'), get('/api/events?limit=40'), get('/api/reviews'), get('/api/sessions'), get('/api/health')]);
  $('modelPill').textContent = cfg.model;
  $('kScans').textContent = m.scans;
  $('kSuspect').textContent = m.by_verdict.SUSPECT;
  $('kAuto').textContent = m.automation_rate == null ? '–' : `${m.automation_rate}%`;
  $('kLat').textContent = m.avg_voice_latency_ms == null ? '–' : `${(m.avg_voice_latency_ms / 1000).toFixed(2)} s`;
  $('kVerify').textContent = m.avg_verify_ms == null ? '–' : `${m.avg_verify_ms} ms`;
  $('kCost').textContent = m.est_cost_per_scan_usd == null ? '–' : `$${m.est_cost_per_scan_usd}`;
  $('awaiting').textContent = m.awaiting_approval ? `${m.awaiting_approval} awaiting approval` : '';

  $('cases').innerHTML = cases.length ? cases.map((c) => `
    <div class="case">
      <div class="row"><span class="pill" style="background:var(--navy);color:#fff">${esc(c.case_id)}</span>
        <span class="pill" style="background:var(--red-l);color:var(--red)">${esc(c.verdict)}</span>${statusPill(c)}
        <span class="status">${esc(c.brand)} · lot ${esc(c.lot)} · SN ${esc(c.serial)} · ${esc(c.city)}</span></div>
      <ul>${c.reasons.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
      <div class="row">
        ${c.regulator_report.status === 'awaiting_approval' ? `<button class="btn-maroon" onclick="act('${c.case_id}','approve')">Approve report</button>
        <button class="btn-ghost" onclick="act('${c.case_id}','reject')">Reject</button>` : ''}
        <button class="btn-ghost" onclick="this.closest('.case').querySelector('pre').style.display='block'">View draft</button>
      </div>
      <pre>${esc(c.regulator_report.draft)}</pre>
    </div>`).join('') : '<div class="status">No cases yet.</div>';

  $('reviews').innerHTML = reviews.length ? reviews.map((r) => `
    <div class="case"><div class="row"><span class="pill" style="background:var(--amber-l);color:var(--amber)">${esc(r.review_id)}</span>
    <span class="status">${esc(r.reason)}</span>
    ${r.status === 'queued' ? `<button class="btn-ghost" onclick="resolve('${r.review_id}')">Resolve</button>` : '<span class="pill" style="background:var(--green-l);color:var(--green)">resolved</span>'}</div></div>`).join('')
    : '<div class="status">Empty.</div>';

  const cities = Object.entries(m.by_city).sort((a, b) => (b[1].SUSPECT - a[1].SUSPECT));
  const max = Math.max(1, ...cities.map(([, v]) => v.SUSPECT + v.CONSISTENT + v.UNCERTAIN));
  $('cities').innerHTML = cities.length ? cities.map(([city, v]) => `
    <div class="bar"><span style="min-width:90px">${esc(city)}</span><div class="track">
      <div class="s" style="width:${(v.SUSPECT / max) * 100}%"></div><div class="u" style="width:${(v.UNCERTAIN / max) * 100}%"></div><div class="c" style="width:${(v.CONSISTENT / max) * 100}%"></div></div>
      <span style="min-width:70px;text-align:right">${v.SUSPECT} suspect</span></div>`).join('')
    + '<div class="status" style="font-size:11px">Red: suspect · Amber: uncertain · Green: matches records</div>'
    : '<div class="status">No scans yet.</div>';

  $('events').innerHTML = events.map((e) => `<div class="ev ${e.level}"><time>${esc(e.at.slice(11, 19))}</time><span>${esc(e.message)}</span></div>`).join('') || '<div class="status">Nothing yet.</div>';

  $('sessions').innerHTML = sessions.slice(-8).reverse().map((s) => `<tr><td>${esc(s.session_id)}</td><td>${esc(s.city || '')}</td><td>${s.scans ?? 0}</td>
    <td>${s.avg_latency_ms ? (s.avg_latency_ms / 1000).toFixed(2) + ' s' : '–'}</td><td>${s.audio_in_s ?? 0}s / ${s.audio_out_s ?? 0}s</td>
    <td>${s.est_cost_usd != null ? '$' + s.est_cost_usd : '–'}</td></tr>`).join('');
}

async function act(id, what) { await post(`/api/cases/${id}/${what}`, { by: 'investigator (demo)' }); refresh(); }
async function resolve(id) { await post(`/api/reviews/${id}/resolve`, { note: 'checked by reviewer' }); refresh(); }

document.querySelectorAll('[data-p]').forEach((b) => b.addEventListener('click', async () => {
  const r = await post('/api/verify', JSON.parse(b.dataset.p));
  $('quickResult').innerHTML = `<b>${esc(r.verdict)}</b> (${r.total_ms} ms): ${r.reasons.map(esc).join('; ')}`;
  refresh();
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
