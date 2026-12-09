/* ====================== уеб платформа: допълнителни страници (вмъква се от build_web.py) ====================== */
const WEB_TITLES = {sim: "PAPER симулатор", live: "Пазар на живо", forward: "Forward test", agents: "Агенти", news: "Новини и макро", infra: "Източници и разходи"};
const API = path => fetch(path, {cache: "no-store"}).then(r => r.ok ? r.json() : Promise.reject(new Error(path + ": HTTP " + r.status)));
const DEC = s => /JPY|XAU|NAS|XAG/.test(s) ? (/XAG/.test(s) ? 3 : 2) : 5;
const FWN = D.forward || {}, FWS = FWN.summary || [];
const ENG = "ДВИГАТЕЛ", BH = "КУПИ И ДРЪЖ";
const HFMT = t => new Date(t).toLocaleString("bg-BG", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone: "UTC"}) + " UTC";
const segInit = (host, vals, cur, cb) => { host.innerHTML = vals.map(v => `<button data-v="${esc(v[0])}" class="${v[0] == cur ? "on" : ""}">${esc(v[1])}</button>`).join("");
  host.querySelectorAll("button").forEach(b => b.onclick = () => { host.querySelectorAll("button").forEach(x => x.classList.toggle("on", x == b)); cb(b.dataset.v); }); };

/* ---------- свещна графика с ховър ---------- */
function candleChart(host, bars, o = {}) {
  const draw = () => {
    const W = Math.max(host.clientWidth, 320), H = o.h || 360, m = {l: 74, r: 14, t: 10, b: 28};
    if (!bars || bars.length < 2) { host.innerHTML = '<div class="empty">Няма свещи.</div>'; return; }
    let lo = Infinity, hi = -Infinity; bars.forEach(b => { lo = Math.min(lo, b[3]); hi = Math.max(hi, b[2]); });
    const pad = (hi - lo) * .05 || hi * .001; lo -= pad; hi += pad;
    const ticks = niceTicks(lo, hi, 5), n = bars.length, bw = (W - m.l - m.r) / n;
    const X = i => m.l + bw * (i + .5), Y = v => m.t + (H - m.t - m.b) * (1 - (v - lo) / (hi - lo)), dec = o.dec || 5;
    let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(o.label || "свещи")}">`;
    ticks.forEach(v => { if (v < lo || v > hi) return; s += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}" style="stroke:var(--grid)"/><text x="${m.l - 8}" y="${Y(v) + 4}" text-anchor="end" font-size="11" style="fill:var(--text-3)">${num(v, dec > 3 ? 4 : 2)}</text>`; });
    const k = Math.max(1, Math.ceil(n / 6));
    for (let i = 0; i < n; i += k) s += `<text x="${X(i)}" y="${H - 8}" text-anchor="middle" font-size="11" style="fill:var(--text-3)">${esc(o.tf == "H1" ? bars[i][0].slice(5, 10).split("-").reverse().join(".") + " " + bars[i][0].slice(11, 16) : bars[i][0].slice(0, 10).split("-").reverse().join("."))}</text>`;
    const cw = Math.max(1, Math.min(9, bw * .7));
    bars.forEach((b, i) => { const up = b[4] >= b[1], c = up ? "--pos" : "--neg", y1 = Y(Math.max(b[1], b[4])), y2 = Y(Math.min(b[1], b[4]));
      s += `<line x1="${X(i)}" x2="${X(i)}" y1="${Y(b[2])}" y2="${Y(b[3])}" style="stroke:var(${c})" stroke-width="1"/>` +
        (bw >= 2.2 ? `<rect x="${X(i) - cw / 2}" y="${y1}" width="${cw}" height="${Math.max(1, y2 - y1)}" rx="${Math.min(2, cw / 3)}" style="fill:var(${c})"/>` : ""); });
    const last = bars[n - 1][4];
    s += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(last)}" y2="${Y(last)}" style="stroke:var(--text-3)" stroke-dasharray="3 3"/><line x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}" style="stroke:var(--axis)"/>`;
    s += `<line id="cx" y1="${m.t}" y2="${H - m.b}" style="stroke:var(--axis);display:none"/><rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg><div class="tip"></div>`;
    host.innerHTML = s;
    const svg = host.querySelector("svg"), tip = host.querySelector(".tip"), cx = svg.querySelector("#cx");
    svg.addEventListener("mousemove", e => { const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * W / r.width;
      const i = Math.max(0, Math.min(n - 1, Math.floor((px - m.l) / bw))), b = bars[i], ch = i ? b[4] / bars[i - 1][4] - 1 : null;
      cx.setAttribute("x1", X(i)); cx.setAttribute("x2", X(i)); cx.style.display = "";
      tip.innerHTML = `<b>${esc(b[0].replace("T", " "))}${o.tf == "H1" ? " UTC" : ""}</b>` + [["Отваряне", b[1]], ["Най-висока", b[2]], ["Най-ниска", b[3]], ["Затваряне", b[4]]].map(x => `<div class="row"><span>${x[0]}</span><b>${num(x[1], dec)}</b></div>`).join("") +
        (ch != null ? `<div class="row"><span>Промяна</span><b class="${cls(ch)}">${pct(ch, 2)}</b></div>` : "");
      tip.style.display = "block"; const hx = X(i) * r.width / W, tw = tip.offsetWidth; tip.style.left = (hx + 14 + tw > r.width ? hx - tw - 14 : hx + 14) + "px"; tip.style.top = "8px"; });
    svg.addEventListener("mouseleave", () => { tip.style.display = "none"; cx.style.display = "none"; });
  };
  draw(); RENDER.push([host, draw]);
}


/* ---------- PAPER СИМУЛАТОР ---------- */
const SIMST = {cap: 10000, lev: 1, grp: "all", sel: null, sym: "all", q: null, qt: 0, timer: null};
const VERB = {потвърдена: ["good", "✓"], опровергана: ["bad", "✕"], шум: ["neu", "~"], "без прогноза": ["neu", "–"]};
const vPill = v => { const x = VERB[v] || ["neu", "•"]; return `<span class="pill ${x[0]}"><span class="ic">${x[1]}</span>${esc(v)}</span>`; };
const dirW = d => d > 0 ? "ръст" : "спад";
const moveW = r => r > 0 ? "се покачи" : "се понижи";
function simVerdict(d, ret, typ, hrs) {
  if (!d) return "без прогноза";
  if (Math.abs(ret) < 0.25 * typ * Math.sqrt(Math.max(hrs, 1))) return "шум";
  return d * ret > 0 ? "потвърдена" : "опровергана";
}
function simWhy(S, src, it) {
  const d = (it.dirs || {})[src] || 0, ret = it.ret_bps, hrs = (ts(it.t1) - ts(it.t0)) / 3.6e6, typ = (S.typ || {})[it.sym] || 5;
  const r = Math.abs(ret) / (typ * Math.sqrt(Math.max(hrs, 1))), v = simVerdict(d, ret, typ, hrs), m = (S.meta || {})[src] || {}, out = [];
  const mv = `${moveW(ret)} с ${nf(Math.abs(ret), 1)} б.т. (${nf(r, 1)}× обичайното за ${hrs > 1.5 ? nf(hrs, 0) + " ч" : "час"})`;
  if (v == "без прогноза") out.push(`Агентът беше неутрален, а цената ${mv}.`);
  else if (v == "шум") out.push(`Агентът очакваше ${dirW(d)}, но цената почти не помръдна: ${mv}. Това е твърде малко, за да се прецени прогнозата.`);
  else if (v == "потвърдена") out.push(`Агентът очакваше ${dirW(d)} и цената ${mv}.`);
  else out.push(`Агентът очакваше ${dirW(d)}, но цената ${mv}.`);
  if (d && r > 2.5) out.push("Движението е необичайно силно.");
  if ((it.ev || []).length) out.push(`В периода излязоха силни новини (${it.ev.slice(0, 2).map(esc).join("; ")}) – те обикновено движат цената повече от техническия сигнал.`);
  const br = (m.by_regime || {})[it.regime];
  if (d && br != null && it.regime) out.push(`В режим „${esc(it.regime)}“ този агент е ${br >= 0 ? "печелил" : "губил"} в проверката върху данните от 2022–2026 г.`);
  if (hrs > 1.5) out.push(`Оценката обхваща ${nf(hrs, 0)} часа (пазарът е бил затворен или данните са закъснели).`);
  return {v, d, txt: out.join(" ")};
}
function tradeWhy(t) {
  const [sym, d, tin, pin, tout, pout, h, gross, cost, net, mfe, mae, reg, why, ev] = t, out = [];
  out.push(`${d > 0 ? "Купува" : "Продава"} ${esc(INAME(sym))} на ${num(pin, DEC(sym))} и затваря на ${num(pout, DEC(sym))}, защото ${esc(why || "сигналът се смени")}.`);
  out.push(`Държана ${nf(h, 0)} ч. Цената се движи ${gross >= 0 ? "в полза на" : "срещу"} позицията с ${nf(Math.abs(gross), 1)} б.т. (най-добро ${nf(mfe, 1)}, най-лошо ${nf(mae, 1)}).`);
  if (net < 0 && gross > 0) out.push("Печелеше преди разходите, но спредът и приплъзването изядоха печалбата.");
  else if (net < 0 && mfe > Math.max(2, Math.abs(net))) out.push(`Беше на печалба (+${nf(mfe, 1)} б.т.), но я върна, преди агентът да излезе.`);
  else if (net > 0) out.push("Сделката е потвърдила прогнозата след разходите.");
  if ((ev || []).length) out.push(`По време на сделката: ${ev.slice(0, 2).map(esc).join("; ")}.`);
  if (reg) out.push(`Режим при входа: ${esc(reg)}.`);
  return out.join(" ");
}
function simLive(S) { // корекция с котировките на живо: цената на Dukascopy × (Yahoo сега / Yahoo при затварянето на свещта)
  const q = (SIMST.q || {}).quotes || {}, out = {};
  Object.entries(((P.analysis) || {})).forEach(([sym, a]) => {
    const x = q[sym]; if (!x || !x.price || !x.series || !x.series.length) return;
    const tc = ts(a.t) + 3.6e6, pts = x.series.filter(p => ts(p[0]) <= tc);
    if (!pts.length || tc - ts(pts[pts.length - 1][0]) > 9e5) return;
    out[sym] = {px: a.close * x.price / pts[pts.length - 1][1], t: x.time};
  });
  return out;
}
async function sim() {
  let S;
  try { S = await FX_SIM(); } catch (e) { $("#sm-kpis").innerHTML = ""; $("#sm-acc").innerHTML = '<div class="empty">Данните на симулатора още не са готови. Появяват се след следващото часово обновяване.</div>'; return; }
  const A = S.accounts || {}, M = S.meta || {}, NS = S.n_sym || 8, CH = FWN.curve_h || {};
  const kindOrd = {engine: 0, bench: 1, control: 2, module: 3};
  const grpOf = src => { const m = M[src] || {}; return m.kind == "module" ? (m.in_model ? "appr" : "rej") : "ctrl"; };
  const nowSig = src => { let b = 0, s = 0; Object.values(P.analysis || {}).forEach(a => { const v = src == ENG ? a.target : src == BH ? 1 : ((a.votes || []).find(x => x.module + " " + x.tf == src) || {}).vote; if (v > 0) b++; else if (v < 0) s++; }); return [b, s]; };
  const eqBps = (src, live) => { const a = A[src]; let e = a.equity_bps; if (live) Object.entries(a.open || {}).forEach(([sym, p]) => { const L = live[sym]; if (L) e += p.dir * (L.px / p.px_now - 1) * 1e4 / NS; }); return e; };
  const $usd = bps => SIMST.cap * SIMST.lev * bps / 1e4, $sl = bps => SIMST.cap / NS * SIMST.lev * bps / 1e4;
  segInit($("#sm-lev"), [["1", "1×"], ["10", "10×"], ["30", "30×"]], String(SIMST.lev), v => { SIMST.lev = +v; draw(); });
  segInit($("#sm-grp"), [["all", "Всички"], ["ctrl", "Двигател и контроли"], ["appr", "Одобрени от Скептика"], ["rej", "Отхвърлени"]], SIMST.grp, v => { SIMST.grp = v; draw(); });
  $("#sm-cap").value = SIMST.cap; $("#sm-cap").onchange = e => { SIMST.cap = Math.max(100, +e.target.value || 10000); draw(); };
  const srcs = Object.keys(A).sort((a, b) => (kindOrd[(M[a] || {}).kind] ?? 9) - (kindOrd[(M[b] || {}).kind] ?? 9) || A[b].equity_bps - A[a].equity_bps);
  if (!SIMST.sel || !A[SIMST.sel]) SIMST.sel = (A[ENG] && (A[ENG].n || Object.keys(A[ENG].open || {}).length)) ? ENG : srcs.filter(s => (M[s] || {}).kind == "module").sort((a, b) => A[b].equity_bps - A[a].equity_bps)[0] || srcs[0];
  const fwHours = (FWS.find(x => x.source == ENG) || FWS[0] || {}).hours || 0;

  function draw() {
    const live = simLive(S), hasLive = Object.keys(live).length > 0;
    const mods = srcs.filter(s => (M[s] || {}).kind == "module"), lead = mods.slice().sort((a, b) => eqBps(b, live) - eqBps(a, live))[0];
    const blocked = []; Object.entries(P.analysis || {}).forEach(([sym, a]) => (a.votes || []).forEach(v => { if (v.vote && !v.in_model) blocked.push({sym, src: v.module + " " + v.tf, vote: v.vote}); }));
    $("#sm-kpis").innerHTML =
      kpi("Сметки", nf(srcs.length, 0), `${mods.length} модула + двигател, „купи и дръж“ и случайна контрола · от ${S.start ? dstr(ts(S.start)) : "–"}`) +
      kpi("Двигател", A[ENG] ? usd(SIMST.cap + $usd(eqBps(ENG, live)), 2) : "–", A[ENG] && !A[ENG].n && !Object.keys(A[ENG].open || {}).length ? "не търгува: Скептикът не е одобрил модул" : `${nf((A[ENG] || {}).n || 0, 0)} сделки`) +
      kpi("Водеща сметка засега", lead ? esc(lead) : "–", lead ? `<span class="${cls(eqBps(lead, live))}">${susd($usd(eqBps(lead, live)))}</span>` + (fwHours < 50 ? ` · твърде рано (${nf(fwHours, 0)} от 50 часа)` : "") : "") +
      kpi("Блокирани сигнали сега", nf(blocked.length, 0), "от модули, които Скептикът не допуска до двигателя");
    $("#sm-asub").innerHTML = `Кликнете върху сметка за подробности. Капитал ${usd(SIMST.cap, 0)} на сметка, разделен поравно между ${NS} инструмента${SIMST.lev > 1 ? `, ливъридж ${SIMST.lev}× (печалбите и загубите се умножават)` : ", без ливъридж"}. ${hasLive ? "Отворените позиции са оценени с котировките на живо." : "Отворените позиции са оценени по последната затворена свещ."}`;
    const rows = srcs.filter(s => SIMST.grp == "all" || grpOf(s) == SIMST.grp).map(src => { const a = A[src], m = M[src] || {}, e = eqBps(src, live), sg = nowSig(src);
      return {src, m, a, e, pl: $usd(e), win: a.n ? a.wins / a.n : null, open: Object.keys(a.open || {}).length, sg}; });
    table($("#sm-acc"), [
      {k: "src", l: "Сметка", f: r => `<b>${esc(r.m.kind == "engine" ? "Двигател" : r.m.kind == "bench" ? "Купи и дръж" : r.src)}</b><div class="xs">${esc(r.m.kind == "module" ? r.m.name : r.m.kind == "control" ? "случайни сделки (контрола)" : r.m.kind == "engine" ? "само одобрени модули" : "винаги купува")}</div>`},
      {k: "st", l: "Скептик", v: r => r.m.status, f: r => r.m.kind == "module" || r.m.kind == "control" ? stPill(r.m.status) + (r.m.in_model ? ' <span class="pill good">в двигателя</span>' : "") : '<span class="pill neu">сравнение</span>'},
      {k: "e", l: "Капитал", r: 1, f: r => usd(SIMST.cap + r.pl, 2)},
      {k: "pl", l: "Печалба/загуба", r: 1, f: r => `<b class="${cls(r.pl)}">${susd(r.pl, 2)}</b><div class="xs">${pct(r.pl / SIMST.cap, 2)}</div>`},
      {k: "n", l: "Сделки", r: 1, v: r => r.a.n, f: r => nf(r.a.n, 0)},
      {k: "win", l: "Печеливши", r: 1, f: r => r.win == null ? "–" : Math.round(r.win * 100) + "%"},
      {k: "open", l: "Отворени", r: 1},
      {k: "sg", l: "Сигнал сега", nosort: 1, f: r => `<span class="up">▲${r.sg[0]}</span> <span class="dn">▼${r.sg[1]}</span>`}], rows,
      {sort: null, maxh: 520, click: r => { SIMST.sel = r.src; draw(); $("#sm-detail").scrollIntoView({behavior: "smooth", block: "start"}); }});
    $("#sm-acc").querySelectorAll("tr.click").forEach(tr => { const r = rows[+tr.dataset.i]; if (r && r.src == SIMST.sel) tr.classList.add("sel"); });
    detail(live);
    skeptic(blocked);
  }

  function detail(live) {
    const src = SIMST.sel, a = A[src], m = M[src] || {}, e = eqBps(src, live), title = m.kind == "engine" ? "Двигател" : m.kind == "bench" ? "Купи и дръж" : src;
    const realized = $sl(a.net), openBps = e * NS - a.net, syms = Object.keys(P.analysis || {});
    const desc = m.kind == "module" || m.kind == "control" ? (PLAIN[m.module] || "") : m.kind == "engine" ? "Търгува само с модулите, одобрени от Скептика, с тегла според пазарния режим. Ако няма одобрени модули, стои извън пазара." : "Бенчмарк: купува всичките 8 инструмента и ги държи. Агент без предимство обикновено не го бие.";
    let h = `<div class="acc-h"><h3>${esc(title)}</h3>${m.kind == "module" || m.kind == "control" ? stPill(m.status) : ""}${m.in_model ? '<span class="pill good">в двигателя</span>' : ""}</div>
      <p class="sub">${esc(desc)}${m.why ? `<br><b>Скептикът:</b> ${esc(m.why)}` : ""}${m.oos_sharpe != null ? ` · проверка 2022–2026: Sharpe ${num(m.oos_sharpe, 2)}, t ${num(m.oos_t, 2)}` : ""}</p>
      <div class="grid g4">` +
      kpi("Капитал", usd(SIMST.cap + $usd(e), 2), `<span class="${cls(e)}">${susd($usd(e))} (${pct($usd(e) / SIMST.cap, 2)})</span>`) +
      kpi("Реализирана печалба/загуба", `<span class="${cls(realized)}">${susd(realized)}</span>`, `${nf(a.n, 0)} затворени сделки · разходи ${susd(-$sl(a.cost))}`) +
      kpi("Отворени позиции", `<span class="${cls(openBps)}">${susd($sl(openBps))}</span>`, `${Object.keys(a.open || {}).length} позиции${Object.keys(live).length ? " · на живо" : ""}`) +
      kpi("Печеливши сделки", a.n ? Math.round(a.wins / a.n * 100) + "%" : "–", a.n ? `най-добра ${susd($sl(a.best))} · най-лоша ${susd($sl(a.worst))}` : "още няма затворени") + `</div>
      <h3 class="mt">Капитал във времето</h3><div id="sm-legend" class="legend"></div><div id="sm-chart" class="chart"></div>
      <div class="ctl mt"><label>Инструмент <span class="seg" id="sm-sym"></span></label></div>
      <h3>Отворени позиции</h3><div id="sm-open"></div>
      <h3 class="mt">Прогнози и какво последва</h3><p class="sub">Последните оценени часове, в които агентът е имал позиция. „Шум“ означава, че движението е под ¼ от обичайното за периода, т.е. твърде малко за присъда.</p><div id="sm-fc"></div>
      <h3 class="mt">Затворени сделки</h3><p class="sub">Последните до 100 сделки на сметката (броячите горе са за целия период).</p><div id="sm-tr"></div>`;
    $("#sm-detail").innerHTML = h;
    // графика: сметката + „купи и дръж“ + случайната контрола
    const toUsd = pts => pts.map(p => [ts(p[0]), SIMST.cap + $usd(p[1])]);
    const ser = [[src, "--s1", false], [BH, "--s4", true], ["random H1", "--axis", true]].filter((x, i, arr) => A[x[0]] && arr.findIndex(y => y[0] == x[0]) == i).map(([s, c, dash]) => {
      const pts = toUsd(CH[s] || []); pts.push([Date.now(), SIMST.cap + $usd(eqBps(s, live))]);
      return {name: s == ENG ? "Двигател" : s == BH ? "Купи и дръж" : s, color: c, dash, pts}; });
    $("#sm-legend").innerHTML = legend(ser.map(x => ({n: x.name, c: x.color, v: usd(x.pts[x.pts.length - 1][1], 0)})));
    if (ser.some(x => x.pts.length > 2)) lineChart($("#sm-chart"), ser, {h: 260, yfmt: v => usd(v, 0), tfmt: v => usd(v, 2), dfmt: HFMT, label: "Капитал на сметката"});
    else $("#sm-chart").innerHTML = '<div class="empty">Графиката се появява след първите няколко оценени часа.</div>';
    segInit($("#sm-sym"), [["all", "Всички"], ...syms.map(s => [s, s])], SIMST.sym, v => { SIMST.sym = v; lists(live); });
    lists(live);
  }

  function lists(live) {
    const src = SIMST.sel, a = A[src], f = s => SIMST.sym == "all" || s == SIMST.sym;
    const op = Object.entries(a.open || {}).filter(([s]) => f(s)).map(([sym, p]) => { const L = live[sym]; const lb = L ? p.gross + p.dir * (L.px / p.px_now - 1) * 1e4 : p.gross; return {sym, ...p, L, lb, net: lb - p.cost_in}; });
    table($("#sm-open"), [
      {k: "sym", l: "Инструмент", f: r => `<b>${esc(INAME(r.sym))}</b>`}, {k: "dir", l: "Посока", f: r => DIR(r.dir)},
      {k: "t_in", l: "Вход", f: r => `${dtime(r.t_in)}<div class="xs">${num(r.px_in, DEC(r.sym))}</div>`},
      {k: "px_now", l: "Последна свещ", r: 1, f: r => `${num(r.px_now, DEC(r.sym))}<div class="xs">${dtime(r.t_now)}</div>`},
      {k: "L", l: "На живо", r: 1, nosort: 1, f: r => r.L ? `${num(r.L.px, DEC(r.sym))}<div class="xs">Yahoo, коригирано</div>` : '<span class="xs">–</span>'},
      {k: "net", l: "Печалба/загуба", r: 1, f: r => `<b class="${cls(r.net)}">${susd($sl(r.net))}</b><div class="xs">${num(r.net, 1)} б.т. след разходи</div>`},
      {k: "hours", l: "Часове", r: 1, f: r => nf(r.hours, 0)},
      {k: "mfe", l: "Най-добро / най-лошо", r: 1, f: r => `<span class="up">${num(r.mfe, 1)}</span> / <span class="dn">${num(r.mae, 1)}</span> б.т.`},
      {k: "events", l: "Новини по време на позицията", nosort: 1, f: r => `<span class="xs">${(r.events || []).slice(0, 2).map(esc).join("; ") || "–"}</span>`}],
      op, {sort: null, empty: "Няма отворени позиции."});
    const fc = [];
    (FWN.recent || []).slice().reverse().forEach(row => (row.items || []).forEach(it => { if (!f(it.sym) || it.skipped || !(it.dirs || {})[src]) return; const w = simWhy(S, src, it); fc.push({...it, ...w}); }));
    table($("#sm-fc"), [
      {k: "t0", l: "Прогноза към", f: r => `${dtime(r.t0)}<div class="xs">оценена при свещ ${esc(String(r.t1).slice(11, 16))} UTC</div>`},
      {k: "sym", l: "Инструмент", f: r => esc(INAME(r.sym))}, {k: "d", l: "Прогноза", f: r => DIR(r.d)},
      {k: "ret_bps", l: "Движение", r: 1, f: r => `<span class="${cls(r.ret_bps)}">${num(r.ret_bps, 1)} б.т.</span>`},
      {k: "v", l: "Оценка", f: r => vPill(r.v)}, {k: "txt", l: "Защо", nosort: 1, f: r => `<div class="why">${r.txt}</div>`}],
      fc, {sort: null, maxh: 520, empty: src == ENG ? "Двигателят не е давал прогноза: няма одобрен модул." : "Още няма оценени прогнози с позиция."});
    const tr = (a.trades || []).filter(t => f(t[0])).slice().reverse();
    table($("#sm-tr"), [
      {k: 4, l: "Затворена", v: t => t[4], f: t => `${dtime(t[4])}<div class="xs">отворена ${dtime(t[2])}</div>`},
      {k: 0, l: "Инструмент", v: t => t[0], f: t => esc(INAME(t[0]))}, {k: 1, l: "Посока", v: t => t[1], f: t => DIR(t[1])},
      {k: 9, l: "Печалба/загуба", r: 1, v: t => t[9], f: t => `<b class="${cls(t[9])}">${susd($sl(t[9]))}</b><div class="xs">${num(t[9], 1)} б.т. · разходи ${num(t[8], 1)}</div>`},
      {k: 6, l: "Часове", r: 1, v: t => t[6], f: t => nf(t[6], 0)},
      {k: 13, l: "Обяснение", nosort: 1, f: t => `<div class="why">${tradeWhy(t)}</div>`}],
      tr, {sort: null, maxh: 560, empty: "Още няма затворени сделки."});
  }

  function skeptic(blocked) {
    const sk = S.skeptic || {}, appr = sk.approved || [];
    $("#sm-ssub").innerHTML = `Скептикът допуска до двигателя само модули с t ≥ ${num(sk.t_min, 2)} след корекцията за броя опити, които печелят и върху данни, невиждани при настройката, и бият случайни сделки. Сега ${appr.length ? `одобрени са ${appr.length}: ${appr.map(esc).join(", ")}` : "<b>няма одобрени модули</b>, затова двигателят не търгува"}. Отхвърлените модули продължават да „търгуват“ в сянка. Ако сянката им печели трайно, това е сигнал за преглед на правилата, а не за ръчно включване.`;
    $("#sm-appr").innerHTML = "";
    table($("#sm-blocked"), [
      {k: "sym", l: "Инструмент", f: r => `<b>${esc(INAME(r.sym))}</b>`}, {k: "src", l: "Агент", f: r => esc(r.src)},
      {k: "vote", l: "Сигнал", f: r => DIR(r.vote)}, {k: "st", l: "Статус", v: r => (M[r.src] || {}).status, f: r => stPill((M[r.src] || {}).status)},
      {k: "why", l: "Защо е блокиран", nosort: 1, f: r => `<div class="why">${esc((M[r.src] || {}).why || "не е минал проверката")}</div>`},
      {k: "sh", l: "Сянката досега", r: 1, v: r => A[r.src] ? A[r.src].equity_bps : null, f: r => A[r.src] ? `<span class="${cls(A[r.src].equity_bps)}">${susd($usd(A[r.src].equity_bps))}</span>` : "–"}],
      blocked, {sort: null, maxh: 480, empty: "В момента няма блокирани сигнали."});
  }

  draw();
  const poll = () => API("/api/quotes").then(q => { SIMST.q = q; if (location.hash == "#sim") draw(); }).catch(() => {});
  if (Date.now() - SIMST.qt > 25000) { SIMST.qt = Date.now(); poll(); }
  clearInterval(SIMST.timer); SIMST.timer = setInterval(() => { if (location.hash != "#sim") return; SIMST.qt = Date.now(); poll(); }, 30000);
}

/* ---------- ПАЗАР НА ЖИВО ---------- */
let LVQ = null, LVT = null;
function live() {
  const syms = Object.keys(R.instruments || (D.dc || {}).symbols || {});
  $("#lv-sym").innerHTML = syms.map(s => `<option value="${s}">${esc(INAME(s))}</option>`).join("");
  let tf = "H1", rng = "30", sym = syms[0];
  const rngs = {H1: [["72", "3 дни"], ["240", "10 дни"], ["720", "30 дни"]], D1: [["66", "3 мес."], ["260", "1 г."], ["1300", "5 г."], ["99999", "всичко"]]};
  const drawC = async () => {
    const bars = await FX_BARS(tf).catch(() => null), b = bars && bars[sym] ? bars[sym].slice(-(+rng)) : [];
    candleChart($("#lv-chart"), b, {tf, dec: DEC(sym), label: INAME(sym) + " " + tf});
    const a = ((D.agents || {}).regime || {})[sym] || {}, an = ((P.analysis || {})[sym]) || {};
    const votes = an.votes || [], buy = votes.filter(v => v.vote > 0).length, sell = votes.filter(v => v.vote < 0).length;
    $("#lv-state").innerHTML = `<div class="kv"><div>Последна затворена свещ</div><div>${dtime(an.t)} · ${num(an.close, DEC(sym))}</div><div>Режим (агент)</div><div>${esc(a.regime || "–")}</div>
      <div>Гласове на модулите</div><div><span class="up">▲ ${buy} купуват</span> · <span class="dn">▼ ${sell} продават</span> · ${votes.length - buy - sell} без сигнал</div>
      <div>Решение на двигателя</div><div>${DIR(a.target)}${a.conflict ? ' <span class="pill warn">конфликт</span>' : ""} <span class="xs">(само одобрени модули имат тегло)</span></div></div>`;
  };
  const setR = () => { const v = rngs[tf]; rng = v[tf == "H1" ? 1 : 1][0]; segInit($("#lv-rng"), v, rng, x => { rng = x; drawC(); }); };
  $("#lv-sym").onchange = () => { sym = $("#lv-sym").value; drawC(); };
  segInit($("#lv-tf"), [["H1", "H1"], ["D1", "D1"]], tf, v => { tf = v; setR(); drawC(); });
  setR(); drawC();
  const loadQ = async () => {
    let q = null, e1 = null, ecb = null;
    try { q = await API("/api/quotes"); } catch (e) { e1 = e; }
    try { ecb = await API("/api/ecb"); } catch (e) { }
    LVQ = q;
    const rows = syms.map(s => { const x = (q && q.quotes || {})[s] || {}, dc = ((D.dc || {}).symbols || {})[s] || {}, e = ecb && ecb.rates ? ecb.rates[s] : null;
      return {s, px: x.price, ch: x.change_pct, t: x.time, src: x.source, spark: x.series || [], duk: (P.analysis || {})[s], ecb: e, dcl: dc.last}; });
    table($("#lv-quotes"), [
      {k: "s", l: "Инструмент", f: r => `<b>${esc(INAME(r.s))}</b>`},
      {k: "px", l: "Цена на живо", r: 1, f: r => r.px == null ? '<span class="xs">няма</span>' : `<b>${num(r.px, DEC(r.s))}</b>`},
      {k: "ch", l: "Днес", r: 1, f: r => r.ch == null ? "–" : `<span class="${cls(r.ch)}">${pct(r.ch, 2)}</span>`},
      {k: "sp", l: "Последни часове", nosort: 1, f: r => r.spark.length > 1 ? spark(r.spark.map((p, i) => [i, p[1] / r.spark[0][1] - 1]), 110, 30) : ""},
      {k: "t", l: "Време на котировката", f: r => r.t ? `${dtime(r.t)}<div class="xs">${ago((Date.now() - ts(r.t)) / 3.6e6)} · ${esc(r.src || "")}</div>` : "–"},
      {k: "duk", l: "Двигател (Dukascopy H1)", r: 1, f: r => r.duk ? `${num(r.duk.close, DEC(r.s))}<div class="xs">свещ ${esc(String(r.duk.t).slice(8, 10) + "." + String(r.duk.t).slice(5, 7) + " " + String(r.duk.t).slice(11, 16))} UTC</div>` : "–"},
      {k: "ecb", l: "ЕЦБ референтен", r: 1, f: r => r.ecb ? `${num(r.ecb.rate, DEC(r.s))}<div class="xs">${esc(r.ecb.date)}${r.px ? " · разлика " + pct(r.px / r.ecb.rate - 1, 2) : ""}</div>` : '<span class="xs">не е валута на ЕЦБ</span>'}], rows, {sort: null});
    $("#lv-sub").innerHTML = q ? `Yahoo Finance (около 1 минута закъснение), обновява се на всеки 30 секунди. Втори източник: официалните курсове на ЕЦБ. Злато и сребро са фючърси (COMEX), Nasdaq 100 – индексът.` : `Котировките на живо не са достъпни в момента (${esc(e1 && e1.message)}). Показани са последните свещи на двигателя.`;
    const up = rows.filter(r => r.ch > 0).length, dn = rows.filter(r => r.ch < 0).length, FD = feed();
    $("#lv-kpis").innerHTML = kpi("Котировки на живо", q ? rows.filter(r => r.px != null).length + " от " + rows.length : "–", q ? `обновено ${new Date().toLocaleTimeString("bg-BG")}` : '<span class="dn">източникът не отговаря</span>') +
      kpi("Днес нагоре / надолу", `${up} / ${dn}`, "спрямо затварянето вчера") +
      kpi("Данни на двигателя", ago(FD.age), feedPill(FD)) +
      kpi("Пазар", FD.closed ? "затворен" : "отворен", FD.closed ? "форекс почива от петък 17:00 до неделя 17:00 (Ню Йорк)" : "форекс търгува 24 часа, 5 дни");
  };
  loadQ(); clearInterval(LVT); LVT = setInterval(() => { if (location.hash.startsWith("#live")) loadQ(); }, 30000);
}

/* ---------- FORWARD TEST ---------- */
function forward() {
  const S = FWS, by = Object.fromEntries(S.map(x => [x.source, x])), e = by[ENG], b = by[BH];
  const mods = S.filter(x => x.source != ENG && x.source != BH), rnd = mods.filter(x => /^random/.test(x.source));
  const PN = x => x.p_net != null ? x.p_net : x.net_bps, MINH = 50, ok = x => x.enough || x.hours >= MINH;
  const real = mods.filter(x => !/^random/.test(x.source) && x.n > 0), best = real.slice().sort((a, c) => PN(c) - PN(a))[0];
  const hrs = e ? e.hours : (S[0] ? S[0].hours : 0), days = FWN.start ? (Date.now() - ts(FWN.start)) / 864e5 : 0, early = hrs < MINH;
  $("#fw-kpis").innerHTML = kpi("Тече от", FWN.start ? dstr(ts(FWN.start)) : "–", FWN.start ? `${nf(days, 1)} дни · ${nf(hrs, 0)} оценени часа` : "започва при следващото обновяване") +
    kpi("Двигателят на живо", e ? `${PN(e) > 0 ? "+" : ""}${nf(PN(e), 1)} б.т.` : "–", e ? (e.n ? `${nf(e.n, 0)} активни прогнози · ${e.hit_rate == null ? "–" : Math.round(e.hit_rate * 100) + "% познати"}` : "не е заемал позиция (няма одобрен модул)") : "") +
    kpi("Водещ модул засега", best ? esc(best.source) : "–", best ? `<span class="${cls(PN(best))}">${nf(PN(best), 1)} б.т.</span>` + (early ? ` · твърде рано, ${nf(hrs, 0)} от ${MINH} часа` : ` · t = ${num(best.t)}`) : "още няма оценени прогнози") +
    kpi("Статистически значими", early ? "–" : real.filter(x => ok(x) && Math.abs(x.t) >= 2.7).length + " от " + real.length, early ? `смята се след поне ${MINH} оценени часа (сега ${nf(hrs, 0)})` : "при праг t ≥ 2,7 (същият като в бектеста)");
  const pick = [e, b, ...rnd.slice(0, 1), ...real.slice().sort((a, c) => PN(c) - PN(a)).slice(0, 3)].filter(Boolean);
  const CH = FWN.curve_h || {};
  const cols = ["--s1", "--s4", "--axis", "--s3", "--s5", "--s2"];
  const ser = pick.map((x, i) => ({name: x.source == ENG ? "Двигател" : x.source == BH ? "Купи и дръж (8 инструмента)" : x.source, color: cols[i] || "--s2", dash: x.source == BH || /^random/.test(x.source),
    pts: ((CH[x.source] || []).length > 1 ? CH[x.source] : (x.curve || [])).map(p => [ts(p[0]), p[1]])}));
  $("#fw-legend").innerHTML = legend(ser.map((s, i) => ({n: s.name, c: s.color, v: nf(PN(pick[i]), 1) + " б.т."})));
  if (ser.some(x => x.pts.length > 1)) lineChart($("#fw-chart"), ser, {h: 280, base: 0, yfmt: v => nf(v, 0), tfmt: v => nf(v, 1) + " б.т.", dfmt: HFMT, label: "Forward test: натрупан резултат"});
  else $("#fw-chart").innerHTML = '<div class="empty">Кривата се появява след първите оценени часове с новия запис по часове. Числата до момента са в легендата и в таблицата.</div>';
  $("#fw-tsub").innerHTML = `${S.length} източника. Сумите са за портфейл с равни тегла във всичките 8 инструмента (както на графиката). „Познати“ = посоката е съвпаднала с движението до следващата оценка. t се показва след поне 50 оценени часа. p = вероятност този процент да е случаен (под 0,05 е интересно, но при ~30 източника някои ще изглеждат добре по случайност). Модел: ${esc((FWN.model || {}).version || "–")}, изследване от ${esc((FWN.model || {}).report || "–")}.`;
  table($("#fw-table"), [
    {k: "source", l: "Източник", f: x => `<b>${esc(x.source)}</b>${x.source == ENG ? '<div class="xs">решенията на централния двигател</div>' : x.source == BH ? '<div class="xs">бенчмарк: винаги купува</div>' : /^random/.test(x.source) ? '<div class="xs">контрола: случайни сделки</div>' : ""}`},
    {k: "hours", l: "Оценени часове", r: 1, f: x => nf(x.hours, 0)},
    {k: "n", l: "Активни прогнози", r: 1, f: x => nf(x.n, 0)},
    {k: "hit_rate", l: "Познати", r: 1, f: x => x.hit_rate == null ? "–" : Math.round(x.hit_rate * 100) + "%"},
    {k: "p_hit", l: "p", r: 1, f: x => x.p_hit == null ? "–" : num(x.p_hit, 3)},
    {k: "p_gross", l: "Преди разходи", r: 1, f: x => `<span class="${cls(x.p_gross)}">${nf(x.p_gross != null ? x.p_gross : x.gross_bps, 1)}</span>`},
    {k: "p_cost", l: "Разходи", r: 1, f: x => nf(-(x.p_cost != null ? x.p_cost : x.cost_bps), 1)},
    {k: "p_net", l: "Нето, б.т.", r: 1, f: x => `<b class="${cls(PN(x))}">${nf(PN(x), 1)}</b>`},
    {k: "t", l: "t", r: 1, f: x => ok(x) ? num(x.t) : '<span class="muted" title="нужни са поне 50 оценени часа">–</span>'},
    {k: "changes", l: "Смени", r: 1}], S, {sort: "p_net", maxh: 560, empty: "Още няма оценени прогнози. Първата оценка е един час след старта."});
  const rec = (FWN.recent || []).slice().reverse(), syms = [...new Set(rec.flatMap(r => (r.items || []).map(i => i.sym)))];
  $("#fw-sym").parentElement.style.display = syms.length ? "" : "none";
  $("#fw-sym").innerHTML = syms.map(s => `<option value="${s}">${esc(INAME(s))}</option>`).join("");
  const drawH = () => { const s = $("#fw-sym").value, rows = [];
    rec.forEach(r => (r.items || []).filter(i => i.sym == s).forEach(i => { const ds = Object.entries(i.dirs || {}).filter(([k]) => k != ENG && k != BH);
      rows.push({t0: i.t0, t1: i.t1, eng: (i.dirs || {})[ENG] || 0, buy: ds.filter(x => x[1] > 0).length, sell: ds.filter(x => x[1] < 0).length, ret: i.ret_bps, reg: i.regime, sk: i.skipped}); }));
    table($("#fw-hist"), [{k: "t0", l: "Прогноза към", f: r => `${dtime(r.t0)}<div class="xs">оценена при свещ ${esc(String(r.t1).slice(11, 16))} UTC</div>`},
      {k: "reg", l: "Режим", f: r => `<span class="small">${esc(r.reg || "–")}</span>`},
      {k: "eng", l: "Двигател", f: r => DIR(r.eng)},
      {k: "maj", l: "Модули", nosort: 1, f: r => `<span class="up">▲${r.buy}</span> / <span class="dn">▼${r.sell}</span>`},
      {k: "ret", l: "Реално движение", r: 1, f: r => r.sk ? '<span class="xs">дупка в данните</span>' : `<span class="${cls(r.ret)}">${nf(r.ret, 1)} б.т.</span>`},
      {k: "hit", l: "Мнозинството позна?", nosort: 1, f: r => r.buy == r.sell || r.sk ? "–" : ((r.buy > r.sell) == (r.ret > 0) ? '<span class="up">✓ да</span>' : '<span class="dn">✕ не</span>')}], rows, {sort: null, maxh: 480, empty: "Няма оценени прогнози за този инструмент."}); };
  $("#fw-sym").onchange = drawH; if (syms.length) drawH(); else $("#fw-hist").innerHTML = '<div class="empty">Още няма история – първите прогнози се оценяват час след старта.</div>';
}

/* ---------- АГЕНТИ ---------- */
function agents() {
  const A = D.agents || {}, T = D.tests || {}, FD = feed(), sk = A.skeptic || {}, st = sk.status || {}, fu = A.fusion || {}, ru = D.run || {};
  const card = (ic, name, ok, what, last, extra) => `<div class="card"><div style="display:flex;gap:10px;align-items:center;margin-bottom:6px"><span class="si ${ok}">${ic}</span><h3 style="margin:0">${name}</h3></div><p class="sub" style="margin-bottom:8px">${what}</p><div class="kv">${extra}</div><div class="xs" style="margin-top:8px">${last}</div></div>`;
  const g = (x, y) => `<div>${x}</div><div>${y}</div>`;
  $("#ag-cards").innerHTML =
    card("⬇", "Агент за данни", FD.closed || FD.age <= 3 ? "good" : "warn", "Сваля часовите свещи (Dukascopy), макро данните и календара; проверява дупки, невъзможни свещи и сверява с Yahoo.", `последна свещ ${ago(FD.age)}`, g("Инструменти", Object.keys((D.dc || {}).symbols || {}).length) + g("Със забележки", Object.values((D.dc || {}).symbols || {}).filter(x => x.status != "добро").length)) +
    card("✓", "Агент за тестове", T.failed ? "bad" : "good", "Пуска автоматичните тестове на симулатора и данните при всяко обновяване.", esc(T.time || "–"), g("Минават", `${T.passed || 0} от ${(T.passed || 0) + (T.failed || 0)}`) + g("Пропуснати", T.skipped || 0)) +
    card("◐", "Агент за режима", "good", "Определя тренд/диапазон и спокоен/бурен пазар за всеки инструмент, само от минали данни.", `анализ от ${dtime(P.updated)}`, Object.entries(A.regime || {}).slice(0, 4).map(([s, x]) => g(esc(INAME(s)), esc(x.regime || "–"))).join("")) +
    card("?", "Скептикът", "good", "Допуска модул само ако предимството му е статистически убедително (t ≥ праг на Бонферони) и минава всички проверки.", `изследване от ${esc(R.generated || "–")}`, g("Праг t", num(sk.t_min)) + g("Одобрени", sk.approved || 0) + g("Съмнителни / отхвърлени", `${st["СЪМНИТЕЛЕН"] || 0} / ${(st["ОТХВЪРЛЕН"] || 0) + (st["ОТХВЪРЛЕН (грешка)"] || 0)}`)) +
    card("⚖", "Централен двигател", (fu.streams || []).length ? "good" : "warn", "Претегля гласовете на одобрените модули по режим и решава позицията; при конфликт не търгува.", `модел ${esc(fu.from || "")} – ${esc(fu.to || "")}`, g("Модули с тегло", (fu.streams || []).length) + g("Позиции сега", Object.keys(P.pos || {}).length)) +
    card("→", "Forward тестер", FWN.start ? "good" : "warn", "Записва всяка прогноза преди резултата и я оценява час по-късно върху нови данни.", FWN.updated ? `последно ${dtime(FWN.updated)}` : "стартира при следващото обновяване", g("Източници", FWS.length) + g("Оценени часове", FWS[0] ? nf(FWS[0].hours, 0) : 0));
  table($("#ag-regime"), [{k: "s", l: "Инструмент", f: r => `<b>${esc(INAME(r.s))}</b>`}, {k: "regime", l: "Режим"}, {k: "score", l: "Оценка на двигателя", r: 1, f: r => num(r.score)},
    {k: "target", l: "Решение", f: r => DIR(r.target) + (r.conflict ? ' <span class="pill warn">конфликт</span>' : "")}], Object.entries(A.regime || {}).map(([s, x]) => ({s, ...x})), {sort: null});
  table($("#ag-skeptic"), [{k: "n", l: "Модул", v: m => modKey(m), f: m => `<b>${esc(m.family || m.module)}</b> ${esc(m.tf)}<div class="xs">${esc(m.param)}</div>`}, {k: "status", l: "Присъда", f: m => stPill(m.status)},
    {k: "why", l: "Основна причина", nosort: 1, f: m => `<span class="small">${esc(((m.notes || [])[0] || [])[1] || "")}</span>`}, {k: "lp", l: "На живо = бектест", nosort: 1, f: m => lpStr(m)}], MODS.filter(m => m.module != "random"), {sort: null, maxh: 520});
}

/* ---------- НОВИНИ И МАКРО ---------- */
function news() {
  const CUR = ["USD", "EUR", "GBP", "JPY", "AUD", "CAD"], imp = i => i == "high" ? '<span class="pill bad">силно</span>' : i == "medium" ? '<span class="pill warn">средно</span>' : '<span class="pill neu">слабо</span>';
  const calRows = evs => evs.filter(e => CUR.includes(e.cur)).map(e => ({...e, tt: (e.t || 0) * 1000}));
  const drawCal = (evs, src) => {
    const now = Date.now(), rows = calRows(evs).filter(e => e.tt > now - 2 * 864e5).sort((a, b) => a.tt - b.tt);
    table($("#nw-cal"), [{k: "tt", l: "Време", f: e => `${new Date(e.tt).toLocaleString("bg-BG", {weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"})}${e.tt < now ? '<div class="xs">минало</div>' : ""}`},
      {k: "cur", l: "Валута"}, {k: "impact", l: "Сила", f: e => imp(e.impact)}, {k: "name", l: "Събитие", f: e => `<span class="small">${esc(e.name)}</span>`},
      {k: "forecast", l: "Прогноза", r: 1, f: e => esc(e.forecast || "–")}, {k: "actual", l: "Реално", r: 1, f: e => e.actual ? `<b>${esc(e.actual)}</b>` : "–"}, {k: "previous", l: "Предишно", r: 1, f: e => esc(e.previous || "–")}], rows, {sort: null, maxh: 520, empty: "Няма събития."});
    $("#nw-csub").innerHTML = `Forex Factory (${esc(src)}). Времето е във вашата часова зона. Средни и силни събития за USD, EUR, GBP, JPY, AUD и CAD.`;
  };
  drawCal(D.calendar || [], "от последното обновяване на двигателя");
  API("/api/news").then(n => { if (n.calendar && n.calendar.length) drawCal(n.calendar, "на живо"); drawCB(n.cb || []); }).catch(() => drawCB(null));
  function drawCB(items) {
    if (!items) { $("#nw-cb").innerHTML = '<div class="empty">Съобщенията не са достъпни в момента.</div>'; return; }
    table($("#nw-cb"), [{k: "date", l: "Дата", f: x => `<span class="small">${x.date ? new Date(x.date).toLocaleDateString("bg-BG") : "–"}</span>`}, {k: "src", l: "Банка", f: x => `<span class="pill neu">${esc(x.src)}</span>`},
      {k: "title", l: "Съобщение", f: x => `<a href="${esc(x.link)}" target="_blank" rel="noopener">${esc(x.title)}</a>`}], items, {sort: null, maxh: 520, empty: "Няма съобщения."});
  }
  const M = D.macro || {}, pc = {USD: "--s1", EUR: "--s2", GBP: "--s3", JPY: "--s4", AUD: "--s5", CAD: "--axis"};
  const pol = Object.keys(pc).filter(c => M["policy_" + c]).map(c => { const h = M["policy_" + c].hist, pts = [];
    h.forEach((p, i) => { const t = ts(p[0]); if (i) pts.push([t - 1, h[i - 1][1]]); pts.push([t, p[1]]); }); pts.push([Date.now(), h[h.length - 1][1]]);
    return {name: c, color: pc[c], pts}; });
  $("#nw-pol-legend").innerHTML = legend(pol.map(s => ({n: s.name, c: s.color, v: num(s.pts[s.pts.length - 1][1]) + "%"})));
  lineChart($("#nw-pol"), pol, {h: 260, yfmt: v => num(v, 1) + "%", label: "Лихви на централните банки"});
  const us = [["us2y", "2-год. лихва", "--s1"], ["real10y", "Реална 10-год.", "--s2"]].filter(x => M[x[0]]).map(x => ({name: x[1], color: x[2], pts: M[x[0]].hist.map(p => [ts(p[0]), p[1]])}));
  $("#nw-us-legend").innerHTML = legend(us.map(s => ({n: s.name, c: s.color, v: num(s.pts[s.pts.length - 1][1]) + "%"})));
  lineChart($("#nw-us"), us, {h: 220, yfmt: v => num(v, 1) + "%", label: "Лихви в САЩ"});
  const NM = {EUR: "Евро", GBP: "Британска лира", JPY: "Японска йена", AUD: "Австралийски долар", CAD: "Канадски долар", XAU: "Злато", XAG: "Сребро", NDX: "Nasdaq 100"};
  table($("#nw-cot"), [{k: "c", l: "Пазар", f: r => esc(NM[r.c] || r.c)}, {k: "net_pct_oi", l: "Нетно, % от OI", r: 1, f: r => `<span class="${cls(r.net_pct_oi)}">${num(r.net_pct_oi, 1)}%</span>`},
    {k: "index_3y", l: "Индекс 3 г.", r: 1, f: r => `<div style="display:flex;gap:8px;align-items:center;justify-content:flex-end"><div class="bar" style="width:70px"><i style="width:${r.index_3y}%;background:var(--s1)"></i></div>${nf(r.index_3y, 0)}</div>`},
    {k: "h", l: "3 години", nosort: 1, f: r => spark((r.hist || []).map((p, i) => [i, p[1]]), 110, 28)}, {k: "date", l: "Отчет", f: r => `<span class="small">${esc(r.date)}</span>`}],
    Object.entries(D.cot || {}).map(([c, x]) => ({c, ...x})), {sort: null});
}

/* ---------- ИЗТОЧНИЦИ И РАЗХОДИ ---------- */
function infra() {
  const S = D.sources || [], CO = D.costs || {}, U = D.usage || {}, mon = new Date().toISOString().slice(0, 7), am = (U.actions_minutes || {})[mon], runs = (U.runs || {})[mon];
  const ageOf = s => s.last ? (Date.now() - ts(s.last)) / 3.6e6 : null;
  const lim = {dukascopy: 4, yahoo: 48, fred: 24 * 6, bis: 24 * 40, cftc: 24 * 10, ff: 24 * 3};
  const stS = s => { const a = ageOf(s); if (a == null) return '<span class="pill neu">на живо в сайта</span>';
    if (s.id == "dukascopy" && feed().closed) return '<span class="pill neu">пазарът е затворен</span>';
    return a <= (lim[s.id] || 48) ? '<span class="pill good"><span class="ic">✓</span>актуален</span>' : '<span class="pill warn"><span class="ic">!</span>закъснява</span>'; };
  table($("#in-src"), [{k: "name", l: "Източник", f: s => `<b>${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>` : esc(s.name)}</b><div class="xs">${esc(s.official)}</div>`},
    {k: "kind", l: "Вид", f: s => `<span class="pill neu">${esc(s.kind)}</span>`}, {k: "what", l: "Какво дава", f: s => `<span class="small">${esc(s.what)}</span>`},
    {k: "freq", l: "Обновяване", f: s => `<span class="small">${esc(s.freq)}</span>`}, {k: "last", l: "Последни данни", f: s => s.last ? `${esc(String(s.last).slice(0, 16).replace("T", " "))}<div class="xs">${ago(ageOf(s))}</div>` : "–"},
    {k: "st", l: "Състояние", nosort: 1, f: stS}, {k: "cost", l: "Цена", r: 1, f: s => s.cost ? usd(s.cost, 0) : '<b class="up">$0</b>'}], S, {sort: null});
  $("#in-ssub").textContent = `${S.length} източника, всички без API ключ. Котировките, новините на централните банки и курсовете на ЕЦБ се теглят на живо от функциите на сайта (с кеш); останалите – от Python двигателя.`;
  table($("#in-cost"), [{k: "name", l: "Услуга", f: x => `<b>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>` : esc(x.name)}</b><div class="xs">${esc(x.plan)}</div>`},
    {k: "includes", l: "Включено", f: x => `<span class="small">${esc(x.includes)}</span>`}, {k: "use", l: "За какво се ползва", f: x => `<span class="small">${esc(x.use)}</span>`},
    {k: "note", l: "Важно", f: x => `<span class="small">${esc(x.note)}</span>`}, {k: "monthly", l: "На месец", r: 1, f: x => `<b class="${x.monthly ? "" : "up"}">${usd(x.monthly, 0)}</b>`}], CO.items || [], {sort: null});
  $("#in-csub").textContent = `Цените са проверени на ${CO.checked || "–"} в официалните страници (линковете в таблицата).`;
  $("#in-kpis").innerHTML = kpi("Разходи сега", `<span class="up">${usd(CO.total_now || 0, 0)}</span>`, "на месец, всичко на безплатни планове") +
    kpi("GitHub Actions този месец", am != null ? nf(am, 0) + " мин" : "–", runs ? `${runs} часови стъпки · безплатно (публично хранилище)` : "започва да се брои с новото обновяване") +
    kpi("База данни", '<span id="in-db">–</span>', '<span id="in-dbs">Supabase, от 500 MB безплатно</span>') +
    kpi("Claude / LLM", "0", "извиквания – двигателят е чист Python");
  if (window.FX_DB_USAGE) FX_DB_USAGE().then(u => { if (!u) return; $("#in-db").textContent = u.size_pretty || "–"; $("#in-dbs").textContent = `${nf(u.rows || 0, 0)} реда · синхронизирано ${u.synced ? dtime(u.synced) : "–"}`; }).catch(() => {});
}
const WEB_PAGES = {sim, live, forward, agents, news, infra};
