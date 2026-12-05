// MediProof field app: mic + camera -> WebSocket -> Gemini Live (via server); plays agent audio back.
const $ = (id) => document.getElementById(id);
let ws = null, micCtx = null, playCtx = null, player = null, micStream = null, camStream = null;
let frameTimer = null, qrTimer = null, detector = null, lastQR = '', currentBubble = null, currentRole = null;
let live = false;
let pendingText = null;
let pendingCode = null;

async function init() {
  const cfg = await (await fetch('/api/config')).json();
  for (const c of cfg.cities) $('city').add(new Option(c, c));
  if (cfg.code_required) $('code').style.display = '';
  // remember the demo code so links between the console and the field app keep working
  let saved = '';
  try { saved = localStorage.getItem('mp_code') || ''; } catch (e) { /* storage unavailable */ }
  const fromUrl = new URLSearchParams(location.search).get('code') || '';
  $('code').value = fromUrl || saved;
  if (fromUrl) { try { localStorage.setItem('mp_code', fromUrl); } catch (e) { /* ignore */ } }
  if ($('code').value) $('code').style.display = 'none';
  $('code').addEventListener('change', () => { try { localStorage.setItem('mp_code', $('code').value.trim()); } catch (e) { /* ignore */ } });
  if ('BarcodeDetector' in window) {
    try { detector = new BarcodeDetector({ formats: ['qr_code', 'data_matrix'] }); } catch (e) { detector = null; }
  }
}

function log(text, cls = '') {
  const box = $('log');
  if (box.firstChild && box.firstChild.textContent.startsWith('Waiting')) box.innerHTML = '';
  const d = document.createElement('div');
  d.textContent = `${new Date().toLocaleTimeString([], { hour12: false })}  ${text}`;
  if (cls) d.style.color = cls;
  box.prepend(d);
}

function bubble(role, text) {
  if (role !== currentRole || !currentBubble) {
    currentBubble = document.createElement('div');
    currentBubble.className = `bubble ${role}`;
    $('chat').appendChild(currentBubble);
    currentRole = role;
  }
  currentBubble.textContent += text;
  currentBubble.scrollIntoView({ block: 'nearest' });
}
function sysNote(text) {
  const d = document.createElement('div'); d.className = 'bubble sys'; d.textContent = text;
  $('chat').appendChild(d); currentBubble = null; currentRole = null;
}

function showVerdict(r) {
  const v = $('verdict');
  const suspect = r.category === 'diversion' ? '⚠ SUSPECTED DIVERSION (export lot)' : '⚠ SUSPECTED COUNTERFEIT';
  const title = { SUSPECT: suspect, CONSISTENT: '✓ MATCHES COMPANY RECORDS', UNCERTAIN: '? COULD NOT VERIFY' }[r.verdict] || r.verdict;
  v.className = `verdict ${r.verdict}`;
  v.innerHTML = `<h3>${title}</h3><ul>${(r.reasons || []).slice(0, 3).map((x) => `<li>${escapeHtml(x)}</li>`).join('')}</ul>
    <div style="font-size:11px;margin-top:6px;opacity:.85">${escapeHtml(r.brand || '')} · lot ${escapeHtml(r.lot || '-')} · SN ${escapeHtml(r.serial || '-')} · checks ${r.total_ms ?? '-'} ms${(r.engine || '').startsWith('adk') ? ' · 4 ADK agents in parallel' : ''}</div>`;
  v.style.display = 'block';
}
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function setLatency(ms) {
  const el = $('lat'); el.textContent = `${(ms / 1000).toFixed(2)} s`;
  el.className = `pill lat ${ms < 1200 ? 'good' : ms < 2500 ? 'mid' : 'bad'}`;
}

async function start() {
  $('micBtn').disabled = true; $('status').textContent = 'Connecting…';
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
  } catch (e) { micStream = null; log('microphone not available: text mode (type below)', '#b05a00'); }

  playCtx = new AudioContext({ sampleRate: 24000 });
  await playCtx.audioWorklet.addModule('/static/pcm-player.js');
  player = new AudioWorkletNode(playCtx, 'pcm-player');
  player.connect(playCtx.destination);

  let rec = null;
  if (micStream) {
    micCtx = new AudioContext();
    await micCtx.audioWorklet.addModule('/static/pcm-recorder.js');
    const src = micCtx.createMediaStreamSource(micStream);
    rec = new AudioWorkletNode(micCtx, 'pcm-recorder');
    src.connect(rec);
  }

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const q = new URLSearchParams({ city: $('city').value, code: $('code').value });
  ws = new WebSocket(`${proto}://${location.host}/ws/live?${q}`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => { $('status').textContent = 'Connected, starting agent…'; };
  ws.onmessage = (ev) => {
    if (typeof ev.data !== 'string') { player.port.postMessage(ev.data, [ev.data]); return; }
    handle(JSON.parse(ev.data));
  };
  ws.onclose = () => stop(true);
  if (rec) rec.port.onmessage = (e) => { if (live && ws && ws.readyState === 1) ws.send(e.data); };

  if (!camStream) await toggleCam();
}

function handle(m) {
  switch (m.type) {
    case 'ready':
      live = true; $('micBtn').disabled = false; $('micBtn').textContent = 'Stop'; $('micBtn').classList.add('live');
      $('status').textContent = `${micStream ? 'Listening' : 'Text mode'} · ${m.model}`; log(`session ${m.session_id} ready`);
      sysNote(micStream ? 'Speak in Hindi, Hinglish, Tamil or English. You can interrupt any time, or type below.'
                        : 'Type in Hindi, Hinglish, Tamil or English. Replies are spoken and shown here.');
      if (pendingText) { sendTyped(pendingText); pendingText = null; }
      if (pendingCode) { sendCode(pendingCode); pendingCode = null; }
      break;
    case 'transcript': bubble(m.role, m.text); break;
    case 'interrupted': player.port.postMessage('clear'); log('barge-in: agent stopped speaking', '#b05a00'); currentRole = null; break;
    case 'turn_complete': currentRole = null; break;
    case 'latency': setLatency(m.ms); log(`voice response ${m.ms} ms`); break;
    case 'qr_parsed': {
      const p = m.parsed;
      const t = $('qrToast'); t.style.display = 'block';
      t.textContent = `Code read (${p.source_format}): GTIN ${p.gtin || '-'} · lot ${p.lot || '-'} · SN ${p.serial || '-'} · exp ${p.expiry || '-'}${p.gtin_valid === false ? ' · BAD CHECK DIGIT' : ''}`;
      setTimeout(() => (t.style.display = 'none'), 6000);
      log(`qr parsed: ${p.source_format}, gtin_ok=${p.gtin_valid}`);
      break;
    }
    case 'verdict': showVerdict(m.result); break;
    case 'tool': {
      const ok = m.result && (m.result.ok !== false);
      const extra = m.name === 'verify_pack' ? ` → ${m.result.verdict}` : m.result.case_id ? ` → ${m.result.case_id}` : '';
      log(`${ok ? '✓' : '✕'} ${m.name}${extra} (${m.ms} ms)`, ok ? '#1e8e3e' : '#c5221f');
      if (m.name === 'create_case' && ok) log(`⏸ regulator report awaiting human approval`, '#b05a00');
      break;
    }
    case 'error': $('status').textContent = m.message; log(`error: ${m.message}`, '#c5221f'); break;
  }
}

function stop(fromClose = false) {
  live = false;
  if (ws && !fromClose) { try { ws.send(JSON.stringify({ type: 'stop' })); ws.close(); } catch (e) {} }
  ws = null;
  micStream && micStream.getTracks().forEach((t) => t.stop()); micStream = null;
  micCtx && micCtx.close(); micCtx = null;
  playCtx && playCtx.close(); playCtx = null;
  $('micBtn').textContent = 'Start'; $('micBtn').classList.remove('live'); $('micBtn').disabled = false;
  if (/^(Listening|Text mode)/.test($('status').textContent)) $('status').textContent = 'Session ended';
}

async function toggleCam() {
  if (camStream) {
    camStream.getTracks().forEach((t) => t.stop()); camStream = null;
    clearInterval(frameTimer); clearInterval(qrTimer);
    $('camBtn').textContent = 'Camera off'; $('camHint').style.display = 'flex'; return;
  }
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 960 } } });
  } catch (e) { log('camera not available'); return; }
  const v = $('video'); v.srcObject = camStream; await v.play();
  $('camHint').style.display = 'none'; $('camBtn').textContent = 'Camera on';
  const canvas = document.createElement('canvas');
  frameTimer = setInterval(() => {
    if (!live || !ws || ws.readyState !== 1 || !v.videoWidth) return;
    const w = 768, h = Math.round((v.videoHeight / v.videoWidth) * w);
    canvas.width = w; canvas.height = h;
    canvas.getContext('2d').drawImage(v, 0, 0, w, h);
    const data = canvas.toDataURL('image/jpeg', 0.7).split(',')[1];
    ws.send(JSON.stringify({ type: 'image', data }));
  }, 1000);
  startQrLoop(v);
}

// QR / DataMatrix reading: native BarcodeDetector where available (Chrome on Android / macOS),
// otherwise the bundled jsQR decoder (works in any browser, including Chrome on Windows).
function startQrLoop(v) {
  const qc = document.createElement('canvas');
  const qctx = qc.getContext('2d', { willReadFrequently: true });
  let busy = false;
  log(`QR reader: ${detector ? 'native' : (window.jsQR ? 'jsQR' : 'unavailable')}`);
  qrTimer = setInterval(async () => {
    if (busy || !v.videoWidth) return;
    busy = true;
    try {
      let raw = null;
      if (detector) {
        const codes = await detector.detect(v);
        if (codes.length) raw = codes[0].rawValue;
      }
      if (!raw && window.jsQR) {
        const w = Math.min(1024, v.videoWidth), h = Math.round((v.videoHeight / v.videoWidth) * w);
        qc.width = w; qc.height = h;
        qctx.drawImage(v, 0, 0, w, h);
        const img = qctx.getImageData(0, 0, w, h);
        const res = window.jsQR(img.data, w, h, { inversionAttempts: 'attemptBoth' });
        if (res && res.data) raw = res.data;
      }
      if (raw) onCodeSeen(raw);
    } catch (e) { /* keep scanning */ } finally { busy = false; }
  }, 400);
}

function onCodeSeen(raw) {
  const t = $('qrToast');
  if (!live || !ws) {
    t.style.display = 'block'; t.textContent = 'QR code seen. Press Start to check it.';
    setTimeout(() => (t.style.display = 'none'), 3000);
    return;
  }
  if (raw === lastQR) return;
  lastQR = raw;
  t.style.display = 'block'; t.textContent = 'QR code read, checking…';
  sendCode(raw);
  setTimeout(() => { if (lastQR === raw) lastQR = ''; }, 20000); // allow re-scan of the same pack later
}

function sendCode(raw) {
  if (!live || !ws) { log('start a session first'); return; }
  ws.send(JSON.stringify({ type: 'qr', raw }));
}

$('micBtn').onclick = () => (live ? stop() : start());
$('camBtn').onclick = toggleCam;
$('pasteBtn').onclick = () => { const raw = prompt('Paste QR / DataMatrix text'); if (raw) sendCode(raw.trim()); };
// Sample packs: the same GS1 Digital Link codes printed on demo/labels.pdf, so anyone can try the flow without a printer.
const SAMPLES = {
  A: 'https://id.mediproof.example/01/08901234567012/10/OX2291/21/A7K9P2M4?17=270930',
  B: 'https://id.mediproof.example/01/08901234567012/10/OX2291/21/5H7Q88K2?17=270930',
  C: 'https://id.mediproof.example/01/08901234567012/10/OX2219/21/B3N8Q1R6?17=270731',
};
document.querySelectorAll('.samples button').forEach((b) => {
  b.onclick = () => {
    const raw = SAMPLES[b.dataset.pack];
    log(`sample pack ${b.dataset.pack} scanned`);
    if (ws && live) { sendCode(raw); return; }
    pendingCode = raw; if (!ws) start();
  };
});
function sendTyped(t) {
  ws.send(JSON.stringify({ type: 'text', text: t })); bubble('user', t); currentRole = null;
}
$('sendBtn').onclick = () => {
  const t = $('typed').value.trim(); if (!t) return;
  $('typed').value = '';
  if (ws && live) { sendTyped(t); return; }
  pendingText = t; log('starting session to send your message…');
  if (!ws) start();
};
$('typed').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('sendBtn').click(); });
init();

// PWA: installable on the rep's phone; the shell loads offline, checks need a connection.
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
window.addEventListener('offline', () => { const s = document.getElementById('status'); if (s) s.textContent = 'Offline: checks need a connection. Keep the pack aside and retry.'; });
