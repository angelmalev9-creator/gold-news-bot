{
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (x, d = 2) => x == null || isNaN(x) ? '—' : Number(x).toLocaleString('bg-BG', {minimumFractionDigits: d, maximumFractionDigits: d});
const sgn = (x, d = 2) => x == null ? '—' : (x > 0 ? '+' : '') + fmt(x, d);
const big = x => { if (x == null) return '—'; const a = Math.abs(x); return a >= 1e12 ? fmt(x/1e12) + ' трлн' : a >= 1e9 ? fmt(x/1e9) + ' млрд' : a >= 1e6 ? fmt(x/1e6) + ' млн' : fmt(x, 0); };
const store = {get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
               set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} }};
const api = async (path) => { const r = await fetch(path); const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.status); return j; };

const S = {sym: null, tf: store.get('tf', '3m'), cm: 'tf', an: null, bars: [], interval: '1d', lastPrice: null, timer: null, quoteAt: 0};

/* ---------------- търсачка ---------------- */
const q = $('q'), sugg = $('sugg');
let sTimer, sItems = [], sAct = -1;
q.addEventListener('input', () => {
  clearTimeout(sTimer);
  const v = q.value.trim();
  if (!v) { sugg.style.display = 'none'; return; }
  sTimer = setTimeout(async () => {
    try { sItems = await api('/api/search?q=' + encodeURIComponent(v)); } catch { sItems = []; }
    sAct = -1; drawSugg();
  }, 250);
});
q.addEventListener('keydown', e => {
  if (e.key === 'ArrowDown') { sAct = Math.min(sItems.length - 1, sAct + 1); drawSugg(); e.preventDefault(); }
  else if (e.key === 'ArrowUp') { sAct = Math.max(0, sAct - 1); drawSugg(); e.preventDefault(); }
  else if (e.key === 'Enter') { const it = sItems[sAct] || sItems[0]; pick(it ? it.symbol : q.value.trim().toUpperCase()); }
  else if (e.key === 'Escape') sugg.style.display = 'none';
});
document.addEventListener('click', e => { if (!e.target.closest('.sbox')) sugg.style.display = 'none'; });
function drawSugg() {
  if (!sItems.length) { sugg.innerHTML = '<button disabled>Няма намерени акции</button>'; sugg.style.display = 'block'; return; }
  sugg.innerHTML = sItems.map((it, i) => `<button role="option" class="${i === sAct ? 'act' : ''}" data-s="${esc(it.symbol)}"><b>${esc(it.symbol)}</b><span>${esc(it.name)}</span><small>${esc(it.exchange)}${it.type === 'ETF' ? ' · ETF' : ''}</small></button>`).join('');
  sugg.style.display = 'block';
}
sugg.addEventListener('click', e => { const b = e.target.closest('button[data-s]'); if (b) pick(b.dataset.s); });

function pick(sym) {
  if (!sym) return;
  sugg.style.display = 'none'; q.value = ''; q.blur();
  location.hash = encodeURIComponent(sym);
  store.set('lastSym', sym);
  load(sym);
}

/* ---------------- списък за следене ---------------- */
const watch = () => store.get('watch', []);
function drawWatch() {
  $('watch').innerHTML = watch().map(s => `<button class="chip" data-s="${esc(s)}">${esc(s)}</button>`).join('');
  const on = S.sym && watch().includes(S.sym);
  $('star').textContent = on ? '★ Следя я' : '☆ Следи';
}
$('watch').addEventListener('click', e => { const b = e.target.closest('[data-s]'); if (b) pick(b.dataset.s); });
$('star').addEventListener('click', () => {
  let w = watch();
  w = w.includes(S.sym) ? w.filter(x => x !== S.sym) : [...w, S.sym].slice(-10);
  store.set('watch', w); drawWatch();
});
$('pop').innerHTML = ['AAPL', 'MSFT', 'NVDA', 'TSLA', 'AMZN', 'GOOGL', 'META', 'SAP.DE'].map(s => `<button class="btn" data-s="${s}">${s}</button>`).join('');
$('pop').addEventListener('click', e => { const b = e.target.closest('[data-s]'); if (b) pick(b.dataset.s); });

/* ---------------- бутони таймфрейм ---------------- */
document.querySelectorAll('[data-tf]').forEach(b => b.addEventListener('click', () => { S.tf = b.dataset.tf; store.set('tf', S.tf); S.cm = 'tf'; marks(); loadAnalysis(); loadChart(); }));
document.querySelectorAll('[data-cm]').forEach(b => b.addEventListener('click', () => { S.cm = b.dataset.cm; marks(); loadChart(); }));
function marks() {
  document.querySelectorAll('[data-tf]').forEach(b => b.setAttribute('aria-pressed', b.dataset.tf === S.tf));
  document.querySelectorAll('[data-cm]').forEach(b => b.setAttribute('aria-pressed', b.dataset.cm === S.cm));
}

/* ---------------- графика ---------------- */
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
let chart, candle, volS, sma50S, sma200S, cC, c1u, c1d, c2u, c2d;
function makeChart() {
  const el = $('chart');
  const dark = matchMedia('(prefers-color-scheme: dark)').matches && document.documentElement.dataset.theme !== 'light' || document.documentElement.dataset.theme === 'dark';
  const txt = dark ? '#94a0c2' : '#5a6482', grid = dark ? '#1c2338' : '#dfe5f7';
  chart = LightweightCharts.createChart(el, {autoSize: true, layout: {background: {color: 'transparent'}, textColor: txt, fontFamily: 'Inter'},
    grid: {vertLines: {color: grid}, horzLines: {color: grid}}, rightPriceScale: {borderColor: grid}, timeScale: {borderColor: grid, rightOffset: 4},
    crosshair: {mode: 0}, localization: {locale: 'bg-BG'}});
  const up = dark ? '#34d17f' : '#0a8a4a', dn = dark ? '#ff6b6b' : '#d02a2a';
  candle = chart.addCandlestickSeries({upColor: up, downColor: dn, borderUpColor: up, borderDownColor: dn, wickUpColor: up, wickDownColor: dn});
  volS = chart.addHistogramSeries({priceScaleId: 'v', priceFormat: {type: 'volume'}, color: dark ? '#2a3456' : '#c9d3f3'});
  chart.priceScale('v').applyOptions({scaleMargins: {top: 0.82, bottom: 0}});
  sma50S = chart.addLineSeries({color: '#f59e0b', lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false});
  sma200S = chart.addLineSeries({color: '#8b5cf6', lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false});
  const ln = (c, w, st) => chart.addLineSeries({color: c, lineWidth: w, lineStyle: st, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false});
  cC = ln('#1240e0', 2, 2); c1u = ln('#1240e0aa', 1, 0); c1d = ln('#1240e0aa', 1, 0); c2u = ln('#1240e055', 1, 1); c2d = ln('#1240e055', 1, 1);
}

async function loadChart() {
  if (!S.sym) return;
  const key = S.cm === 'tf' ? S.tf : S.cm;
  try {
    const h = await api(`/api/history?s=${encodeURIComponent(S.sym)}&tf=${key}`);
    S.bars = h.bars; S.interval = h.interval;
    drawChart();
  } catch (e) { showErr('Графиката не се зареди: ' + e.message); }
}

function smaLine(bars, n) {
  const out = []; let sum = 0;
  bars.forEach((b, i) => { sum += b.close; if (i >= n) sum -= bars[i - n].close; if (i >= n - 1) out.push({time: b.time, value: sum / n}); });
  return out;
}

function drawChart() {
  if (!chart) makeChart();
  const b = S.bars;
  candle.setData(b.map(x => ({time: x.time, open: x.open, high: x.high, low: x.low, close: x.close})));
  volS.setData(b.map(x => ({time: x.time, value: x.volume})));
  const daily = S.interval === '1d', weekly = S.interval === '1wk';
  sma50S.setData(daily ? smaLine(b, 50) : weekly ? smaLine(b, 10) : []);
  sma200S.setData(daily ? smaLine(b, 200) : weekly ? smaLine(b, 40) : []);
  drawCone();
  chart.timeScale().fitContent();
}

function futureDates(last, n, weekly) {
  const out = []; const d = new Date(last + 'T12:00:00Z');
  while (out.length < n) {
    d.setUTCDate(d.getUTCDate() + (weekly ? 7 : 1));
    if (!weekly && (d.getUTCDay() === 0 || d.getUTCDay() === 6)) continue;
    out.push(d.toISOString().slice(0, 10));
  }
  return out;
}

function drawCone() {
  [cC, c1u, c1d, c2u, c2d].forEach(s => s.setData([]));
  const a = S.an, b = S.bars;
  if (!a || !b.length || S.cm !== 'tf' || typeof b[b.length - 1].time !== 'string') return;
  const weekly = S.interval === '1wk';
  const n = weekly ? Math.max(1, Math.round(a.days / 5)) : a.days;
  const last = b[b.length - 1], p0 = S.lastPrice || last.close;
  const dates = futureDates(last.time, n, weekly);
  const pt = (f, k) => p0 * Math.exp(a.expLog * f + k * a.sd * Math.sqrt(f));
  const mk = k => [{time: last.time, value: p0}, ...dates.map((t, i) => ({time: t, value: pt((i + 1) / n, k)}))];
  cC.setData(mk(0)); c1u.setData(mk(1)); c1d.setData(mk(-1)); c2u.setData(mk(2)); c2d.setData(mk(-2));
}

/* ---------------- цена на живо ---------------- */
async function tick() {
  if (!S.sym || document.hidden) return;
  const sym = S.sym;
  try {
    const qd = await api('/api/quote?s=' + encodeURIComponent(sym));
    if (sym !== S.sym) return;
    drawQuote(qd);
  } catch (e) { $('upd').textContent = 'Връзката с данните прекъсна – опитвам отново…'; }
}
function drawQuote(qd) {
  const p = qd.price, el = $('price');
  if (S.lastPrice != null && p != null && p !== S.lastPrice) {
    el.classList.remove('flash-up', 'flash-down'); void el.offsetWidth;
    el.classList.add(p > S.lastPrice ? 'flash-up' : 'flash-down');
    setTimeout(() => el.classList.remove('flash-up', 'flash-down'), 700);
  }
  S.lastPrice = p; S.quoteAt = Date.now();
  el.textContent = fmt(p) + ' ' + (qd.currency || '');
  const cls = qd.change > 0 ? 'up' : qd.change < 0 ? 'down' : 'flat';
  $('chg').className = 'chg ' + cls;
  $('chg').textContent = `${sgn(qd.change)} (${sgn(qd.changePct)}%)`;
  const st = {REGULAR: 'Пазарът е отворен', PRE: 'Пре-маркет', PREPRE: 'Пре-маркет', POST: 'След затваряне', POSTPOST: 'След затваряне', CLOSED: 'Пазарът е затворен'}[qd.marketState] || 'Статус неизвестен';
  $('state').textContent = st; $('state').className = 'badge' + (qd.marketState === 'REGULAR' ? ' live' : '');
  $('ext').textContent = qd.extended ? ` ${qd.extended.label}: ${fmt(qd.extended.price)}` : '';
  const delay = qd.delayMin ? ` · закъснение на борсата ~${qd.delayMin} мин` : '';
  $('upd').textContent = `Ден: ${fmt(qd.dayLow)} – ${fmt(qd.dayHigh)} · обем ${big(qd.volume)}${delay}`;
  // обновява последната свещ
  const b = S.bars[S.bars.length - 1];
  if (b && p != null && candle) {
    b.close = p; b.high = Math.max(b.high, p); b.low = Math.min(b.low, p);
    candle.update({time: b.time, open: b.open, high: b.high, low: b.low, close: b.close});
  }
}
setInterval(tick, 5000);
setInterval(() => { if (S.cm === 'day' && !document.hidden) loadChart(); }, 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });

/* ---------------- анализ ---------------- */
async function loadAnalysis() {
  if (!S.sym) return;
  const sym = S.sym, tf = S.tf;
  $('fc').classList.add('loading');
  try {
    const a = await api(`/api/analysis?s=${encodeURIComponent(sym)}&tf=${tf}`);
    if (sym !== S.sym || tf !== S.tf) return;
    if (a.error) throw new Error(a.error);
    S.an = a; drawAnalysis(a); drawCone();
  } catch (e) { showErr('Анализът не се зареди: ' + e.message); }
  $('fc').classList.remove('loading');
}

function drawAnalysis(a) {
  const pr = a.profile || {};
  $('qname').textContent = [pr.name, pr.exchange, pr.sector].filter(Boolean).join(' · ');
  const ex = a.expectedReturn;
  const fair = a.fair || {};
  $('fc').innerHTML = `
  <div class="verdict">
    <div class="vbox ${a.verdictKey}">
      <div class="s">Прогноза за ${esc(a.label)}</div>
      <div class="big">${esc(a.verdict)}</div>
      <div class="s">Увереност: ${esc(a.confidence)} · оценка ${sgn(a.composite)}</div>
    </div>
    <div>
      <div style="font-size:17px">${esc(a.summary)}</div>
      <div class="meta" style="margin-top:8px">Вероятност цената да е по-висока след ${esc(a.label)}: <b>${Math.round(a.probUp * 100)}%</b></div>
      <div class="prob" aria-hidden="true"><div style="width:${(a.probUp * 100).toFixed(1)}%"></div></div>
    </div>
  </div>
  <div class="kv">
    <div><span>Централна цел</span><b>${fmt(a.center)}</b> <small class="${ex >= 0 ? 'up' : 'down'}">${sgn(ex * 100, 1)}%</small></div>
    <div><span>68% диапазон</span><b>${fmt(a.range1[0])} – ${fmt(a.range1[1])}</b></div>
    <div><span>95% диапазон</span><b>${fmt(a.range2[0])} – ${fmt(a.range2[1])}</b></div>
    <div><span>Годишна волатилност</span><b>${fmt(a.vol * 100, 0)}%</b></div>
    <div><span>Анализатори (12 мес.)</span><b>${fmt(fair.analystMean)}</b> <small>${fair.analysts ? esc(fair.analysts) + ' бр.' : ''}</small></div>
    <div><span>Груба справедлива ст.</span><b>${fmt(fair.graham)}</b></div>
  </div>
  <div class="args">
    <div class="card"><h3 class="up">Аргументи за РЪСТ</h3><ul>${a.pros.map(x => `<li><b>${esc(x.name)} <span class="up">${esc(x.value)}</span></b>${esc(x.text)}<br><small>${esc(x.group)}</small></li>`).join('') || '<li>Няма силни аргументи за ръст.</li>'}</ul></div>
    <div class="card"><h3 class="down">Аргументи за СПАД</h3><ul>${a.cons.map(x => `<li><b>${esc(x.name)} <span class="down">${esc(x.value)}</span></b>${esc(x.text)}<br><small>${esc(x.group)}</small></li>`).join('') || '<li>Няма силни аргументи за спад.</li>'}</ul></div>
  </div>
  ${a.risks.length ? `<div class="card" style="margin-top:18px"><h3>Рискове и на какво да внимаваш</h3><ul class="risk">${a.risks.map(r => `<li>${esc(r)}</li>`).join('')}</ul></div>` : ''}`;

  $('groups').innerHTML = a.groups.map(g => {
    const s = g.score, w = Math.round(g.weight * 100);
    const bar = s == null ? '' : `<i style="left:${s >= 0 ? 50 : 50 + s * 50}%;width:${Math.abs(s) * 50}%;background:var(--${s >= 0 ? 'up' : 'down'})"></i>`;
    return `<details class="grp"><summary><span><b>${esc(g.name)}</b> <span class="meta">· тегло ${w}%</span></span>
      <span class="${s == null ? '' : s > 0.1 ? 'up' : s < -0.1 ? 'down' : 'flat'}" style="text-align:right;font-weight:600">${s == null ? 'няма данни' : sgn(s)}</span>
      <span class="bar">${bar}</span></summary>
      ${g.factors.map(f => `<div class="fac"><b>${esc(f.name)}</b><span class="${f.score > 0.1 ? 'up' : f.score < -0.1 ? 'down' : 'flat'}">${esc(f.value)} (${sgn(f.score)})</span><small>${esc(f.text)}</small></div>`).join('') || '<div class="fac"><small>Няма налични данни за тази група.</small></div>'}
    </details>`;
  }).join('');

  $('news').innerHTML = (a.news || []).map(n => {
    const d = n.time ? new Date(n.time) : null;
    const when = d && !isNaN(d) ? d.toLocaleString('bg-BG', {day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit'}) : '';
    const href = /^https?:\/\//.test(n.url || '') ? n.url : '#';
    return `<a href="${esc(href)}" target="_blank" rel="noopener"><div class="t"><span class="dot ${n.sentiment > 0 ? 'p' : n.sentiment < 0 ? 'n' : ''}"></span>${esc(n.title)}</div><div class="m">${esc(n.publisher)} · ${esc(when)}</div></a>`;
  }).join('') || '<div class="meta">Няма скорошни новини.</div>';

  $('metrics').innerHTML = (pr.metrics || []).map(m => `<div><span>${esc(m.label)}</span><b>${esc(m.value)}</b><small>${esc(m.explain)}</small></div>`).join('');
  const ann = pr.annual || [];
  const mx = Math.max(1, ...ann.map(r => Math.abs(r.revenue || 0)));
  $('ann').innerHTML = ann.length ? ann.map(r => `
    <div class="r"><span>${esc(r.year)}</span><i style="width:${Math.abs(r.revenue || 0) / mx * 100}%"></i><span>${big(r.revenue)}</span></div>
    <div class="r"><span class="meta">печалба</span><i class="${(r.netIncome || 0) >= 0 ? 'n' : 'neg'}" style="width:${Math.abs(r.netIncome || 0) / mx * 100}%"></i><span>${big(r.netIncome)}</span></div>`).join('')
    + '<div class="meta">Синьо: приходи · зелено/червено: нетна печалба/загуба</div>' : '<div class="meta">Няма годишни отчети.</div>';
  const ne = pr.nextEarnings ? ` Следващ отчет: ${esc(String(pr.nextEarnings).slice(0, 10))}.` : '';
  $('about').innerHTML = esc((pr.summary || '').slice(0, 900)) + (pr.summary && pr.summary.length > 900 ? '…' : '') + ne;
}

/* ---------------- зареждане ---------------- */
function showErr(m) { $('err').innerHTML = m ? `<div class="err">${esc(m)}</div>` : ''; }
async function load(sym) {
  S.sym = sym; S.an = null; S.lastPrice = null; S.bars = [];
  showErr('');
  $('empty').hidden = true; $('view').hidden = false;
  $('qsym').textContent = sym; $('qname').textContent = ''; $('price').textContent = '…'; $('chg').textContent = '';
  $('fc').innerHTML = '<div class="card meta">Изчислявам анализа… (първото зареждане на акция отнема няколко секунди)</div>';
  $('news').innerHTML = ''; $('groups').innerHTML = ''; $('metrics').innerHTML = ''; $('ann').innerHTML = ''; $('about').textContent = '';
  document.title = sym + ' · Анализатор на акции';
  marks(); drawWatch();
  await tick();
  loadChart(); loadAnalysis();
}

marks(); drawWatch();
const start = decodeURIComponent(location.hash.slice(1)) || store.get('lastSym', null);
if (start) load(start.toUpperCase());
}
