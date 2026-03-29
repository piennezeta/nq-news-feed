/* NQ News Feed — Frontend WebSocket client */

const WS_URL = `ws://${location.host}/ws`;
const MAX_FEED_ITEMS = 300;
const HIGH_AUDIO_FREQ = 880;
const MED_AUDIO_FREQ  = 440;

let ws = null;
let reconnectDelay = 1000;
let soundEnabled = true;
let currentFilter = 'ALL';
let audioCtx = null;
let feedItems = [];     // [{id, impact, ...}]
let counterHigh = 0;
let counterMed  = 0;

// AudioContext for browser-native sound generation (fallback to WAV)
function ensureAudioCtx() {
  if (!audioCtx) {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  }
  return audioCtx;
}

function playTone(freq, duration, gain) {
  if (!soundEnabled) return;
  try {
    const ctx = ensureAudioCtx();
    const osc = ctx.createOscillator();
    const vol = ctx.createGain();
    osc.connect(vol);
    vol.connect(ctx.destination);
    osc.type = 'sine';
    osc.frequency.value = freq;
    vol.gain.setValueAtTime(gain, ctx.currentTime);
    vol.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + duration);
    osc.start(ctx.currentTime);
    osc.stop(ctx.currentTime + duration);
  } catch(e) {
    // AudioContext blocked until user interaction — silent fallback
  }
}

function playAlert(impact) {
  if (!soundEnabled) return;
  if (impact === 'HIGH') {
    playTone(HIGH_AUDIO_FREQ, 1.2, 0.8);
    // Double beep for HIGH
    setTimeout(() => playTone(HIGH_AUDIO_FREQ * 1.5, 0.6, 0.6), 400);
  } else if (impact === 'MEDIUM') {
    playTone(MED_AUDIO_FREQ, 0.6, 0.5);
  }
}

// ── WebSocket connection ────────────────────────────────

function connect() {
  ws = new WebSocket(WS_URL);

  ws.onopen = () => {
    reconnectDelay = 1000;
    setStatus('live', 'LIVE');
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      handleMessage(msg);
    } catch(e) {
      console.error('WS parse error:', e);
    }
  };

  ws.onclose = () => {
    setStatus('disconnected', 'DISCONNECTED');
    const delay = Math.min(30000, reconnectDelay);
    reconnectDelay = Math.min(30000, reconnectDelay * 2);
    setTimeout(connect, delay);
  };

  ws.onerror = () => {
    ws.close();
  };
}

function sendMsg(data) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(data));
  }
}

// ── Message handling ────────────────────────────────────

function handleMessage(msg) {
  switch(msg.type) {
    case 'news_item':
      addNewsItem(msg.data);
      break;
    case 'source_status':
      updateSourceStatus(msg.data);
      break;
    case 'calendar':
      updateCalendar(msg.data, msg.stale);
      break;
    case 'history':
      renderHistory(msg.data, msg.hours);
      break;
    case 'ping':
      sendMsg({type: 'pong'});
      break;
  }
}

// ── News feed ───────────────────────────────────────────

const alreadySeen = new Set();

function addNewsItem(item) {
  if (alreadySeen.has(item.guid || item.id)) return;
  alreadySeen.add(item.guid || item.id);

  // Update counters
  if (item.impact === 'HIGH') { counterHigh++; document.getElementById('cnt-high').textContent = counterHigh; }
  if (item.impact === 'MEDIUM') { counterMed++; document.getElementById('cnt-med').textContent = counterMed; }

  // Remove empty state
  const empty = document.getElementById('feed-empty');
  if (empty) empty.remove();

  const card = buildCard(item);
  const feed = document.getElementById('news-feed');
  feed.insertBefore(card, feed.firstChild);

  // Apply current filter
  applyFilterToCard(card, item.impact);

  // Keep DOM bounded
  const cards = feed.querySelectorAll('.news-card');
  if (cards.length > MAX_FEED_ITEMS) {
    cards[cards.length - 1].remove();
  }

  // Flash + sound for HIGH/MEDIUM
  if (item.impact === 'HIGH') {
    card.classList.add('flash-high');
    setTimeout(() => card.classList.remove('flash-high'), 900);
    playAlert('HIGH');
  } else if (item.impact === 'MEDIUM') {
    card.classList.add('flash-med');
    setTimeout(() => card.classList.remove('flash-med'), 700);
    playAlert('MEDIUM');
  }

  // Store for review
  feedItems.unshift(item);
  if (feedItems.length > MAX_FEED_ITEMS) feedItems.pop();
}

function buildCard(item) {
  const card = document.createElement('div');
  card.className = `news-card impact-${item.impact || 'PENDING'}`;
  card.dataset.impact = item.impact || 'PENDING';
  card.dataset.guid = item.guid || item.id;

  const time = formatTime(item.published_at);
  const source = escHtml(item.source || '');
  const title = escHtml(item.title || '');
  const impact = item.impact || 'PENDING';

  let directionHtml = '';
  if (item.impact === 'HIGH' && item.direction) {
    const arrow = item.direction === 'BULLISH' ? '▲' : item.direction === 'BEARISH' ? '▼' : '●';
    const exp = item.explanation ? `<span class="card-explanation">${escHtml(item.explanation)}</span>` : '';
    directionHtml = `
      <div class="card-direction">
        <span class="direction-tag ${item.direction}">${arrow} ${item.direction}</span>
        ${exp}
      </div>`;
  }

  const urlAttr = item.url ? `href="${escHtml(item.url)}" target="_blank"` : '';
  const titleEl = item.url
    ? `<a ${urlAttr} style="color:inherit;text-decoration:none;">${title}</a>`
    : title;

  card.innerHTML = `
    <div class="card-meta">
      <span class="impact-badge ${impact}">${impact}</span>
      <span class="card-source">${source}</span>
      <span class="card-time">${time}</span>
    </div>
    <div class="card-title">${titleEl}</div>
    ${directionHtml}
  `;

  return card;
}

// ── Filter ─────────────────────────────────────────────

function setFilter(filter) {
  currentFilter = filter;

  // Update button styles
  document.querySelectorAll('.filter-btn').forEach(btn => {
    btn.classList.remove('active-all', 'active-high', 'active-med');
  });
  const active = document.querySelector(`.filter-btn[data-filter="${filter}"]`);
  if (active) {
    if (filter === 'ALL') active.classList.add('active-all');
    else if (filter === 'HIGH') active.classList.add('active-high');
    else active.classList.add('active-med');
  }

  // Apply to all cards
  document.querySelectorAll('.news-card').forEach(card => {
    applyFilterToCard(card, card.dataset.impact);
  });
}

function applyFilterToCard(card, impact) {
  const show =
    currentFilter === 'ALL' ||
    (currentFilter === 'HIGH' && impact === 'HIGH') ||
    (currentFilter === 'MEDIUM' && (impact === 'HIGH' || impact === 'MEDIUM'));
  card.classList.toggle('hidden', !show);
}

// ── Sound toggle ────────────────────────────────────────

function toggleSound() {
  soundEnabled = !soundEnabled;
  const btn = document.getElementById('sound-toggle');
  btn.textContent = soundEnabled ? 'SND ON' : 'SND OFF';
  btn.classList.toggle('on', soundEnabled);
  // Init AudioContext on user gesture
  if (soundEnabled) ensureAudioCtx();
}

// ── Source status ───────────────────────────────────────

function updateSourceStatus(data) {
  const list = document.getElementById('source-status-list');
  list.innerHTML = '';

  const sorted = Object.values(data).sort((a, b) => {
    const order = {OK:0, DEGRADED:1, RATE_LIMITED:2, ERROR:3, STARTING:4};
    return (order[a.status]||9) - (order[b.status]||9);
  });

  sorted.forEach(src => {
    const row = document.createElement('div');
    row.className = 'source-row';
    const dotClass = src.status || 'STARTING';
    const tooltip = src.last_error ? src.last_error : src.status;
    const timeStr = (src.last_fetch && src.last_fetch !== 'never') ? src.last_fetch : '';
    const isClaude = src.name === 'Claude API (Haiku)';
    const nameStyle = isClaude ? 'font-weight:bold;color:#ccc' : '';
    const nameEl = src.url
      ? `<a href="${escHtml(src.url)}" target="_blank" class="source-name" style="${nameStyle};text-decoration:none;" title="${escHtml(tooltip)}">${escHtml(src.name)}</a>`
      : `<span class="source-name" style="${nameStyle}" title="${escHtml(tooltip)}">${escHtml(src.name)}</span>`;
    row.innerHTML = `
      <div class="source-dot ${dotClass}" title="${escHtml(tooltip)}"></div>
      ${nameEl}
      <span class="source-time">${escHtml(timeStr)}</span>
    `;
    list.appendChild(row);
  });
}

// ── Economic calendar ───────────────────────────────────

function updateCalendar(events, stale) {
  const list = document.getElementById('calendar-list');
  list.innerHTML = '';

  if (stale) {
    const w = document.createElement('div');
    w.className = 'cal-stale-warning';
    w.textContent = '⚠ Calendar data may be stale';
    list.appendChild(w);
  }

  if (!events || events.length === 0) {
    list.innerHTML = '<div id="calendar-empty">No upcoming USD events</div>';
    return;
  }

  const upcoming = events.filter(e => e.minutes_until > -30).slice(0, 12);
  if (upcoming.length === 0) {
    list.innerHTML = '<div id="calendar-empty">No upcoming USD events</div>';
    return;
  }

  upcoming.forEach(ev => {
    const row = document.createElement('div');
    row.className = 'cal-event';
    const stars = ev.impact === 'High' ? '★★★' : '★★';
    const countdown = formatCountdown(ev.minutes_until);
    const cdClass = ev.minutes_until <= 5 ? 'imminent' : ev.minutes_until <= 30 ? 'soon' : 'normal';
    const forecast = ev.forecast ? ` (exp: ${escHtml(ev.forecast)})` : '';
    row.innerHTML = `
      <span class="cal-impact-stars ${ev.impact}">${stars}</span>
      <span class="cal-name" title="${escHtml(ev.event)}${forecast}">${escHtml(ev.event)}</span>
      <span class="cal-countdown ${cdClass}">${countdown}</span>
    `;
    list.appendChild(row);
  });
}

// ── Session review ──────────────────────────────────────

function openReview() {
  sendMsg({type: 'get_history', hours: 8});
  document.getElementById('modal-overlay').classList.add('visible');
  document.getElementById('review-content').innerHTML = 'Loading session data...';
}

function closeReview() {
  document.getElementById('modal-overlay').classList.remove('visible');
}

function closeReviewOnOverlay(e) {
  if (e.target === document.getElementById('modal-overlay')) closeReview();
}

function renderHistory(items, hours) {
  const container = document.getElementById('review-content');
  if (!items || items.length === 0) {
    container.innerHTML = '<div style="color:#555;padding:20px;text-align:center">No classified items in the last ' + hours + ' hours.</div>';
    return;
  }

  const high   = items.filter(i => i.impact === 'HIGH');
  const medium = items.filter(i => i.impact === 'MEDIUM');
  const low    = items.filter(i => i.impact === 'LOW');

  let html = `
    <div class="review-stats">
      <div class="stat-box"><div class="stat-num high">${high.length}</div><div class="stat-label">HIGH</div></div>
      <div class="stat-box"><div class="stat-num med">${medium.length}</div><div class="stat-label">MEDIUM</div></div>
      <div class="stat-box"><div class="stat-num low">${low.length}</div><div class="stat-label">LOW</div></div>
      <div class="stat-box"><div class="stat-num" style="color:#888">${items.length}</div><div class="stat-label">TOTAL</div></div>
    </div>
  `;

  if (high.length > 0) {
    html += '<div class="review-section-title">HIGH IMPACT</div>';
    high.forEach(item => { html += buildReviewRow(item); });
  }
  if (medium.length > 0) {
    html += '<div class="review-section-title">MEDIUM IMPACT</div>';
    medium.slice(0, 30).forEach(item => { html += buildReviewRow(item); });
  }

  document.getElementById('modal-title').textContent = `SESSION REVIEW — LAST ${hours}H`;
  container.innerHTML = html;
}

function buildReviewRow(item) {
  const time = formatTime(item.published_at);
  const dir = item.direction ? ` <span class="direction-tag ${item.direction}" style="font-size:10px">${item.direction}</span>` : '';
  return `
    <div class="review-item">
      <span class="review-time">${time}</span>
      <span class="review-impact ${item.impact}">${item.impact}${dir}</span>
      <span class="review-source" title="${escHtml(item.source_name||'')}"> ${escHtml((item.source_name||'').substring(0,15))}</span>
      <span class="review-title">${escHtml(item.title||'')}</span>
    </div>
  `;
}

// ── Status bar ──────────────────────────────────────────

function setStatus(cls, text) {
  const dot = document.getElementById('status-dot');
  const label = document.getElementById('status-text');
  dot.className = cls;
  label.textContent = text;
}

// ── Helpers ─────────────────────────────────────────────

function formatTime(isoStr) {
  if (!isoStr) return '';
  try {
    const d = new Date(isoStr);
    return d.toLocaleTimeString('en-US', {hour:'2-digit', minute:'2-digit', hour12:false});
  } catch(e) { return isoStr.substring(11, 16); }
}

function formatCountdown(minutes) {
  if (minutes < 0) return `${Math.abs(minutes)}m ago`;
  if (minutes === 0) return 'NOW';
  if (minutes < 60) return `${minutes}m →`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m > 0 ? `${h}h ${m}m →` : `${h}h →`;
}

function escHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// ── Init ─────────────────────────────────────────────────

// Refresh calendar countdown every 60 seconds (server also sends updates)
setInterval(() => {
  // Calendar ticks are pushed from server; this is just a fallback visual refresh
}, 60000);

// Keyboard shortcut: Escape closes modal
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeReview();
});

// Start WebSocket connection
connect();
