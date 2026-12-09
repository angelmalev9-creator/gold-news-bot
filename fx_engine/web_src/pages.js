/* ====================== уеб платформа: допълнителни страници (вмъква се от build_web.py) ====================== */
const WEB_TITLES = {live: "Пазар на живо", forward: "Forward test", agents: "Агенти", news: "Новини и макро", infra: "Източници и разходи"};
const API = path => fetch(path, {cache: "no-store"}).then(r => r.ok ? r.json() : Promise.reject(new Error(path + ": HTTP " + r.status)));
const DEC = s => /JPY|XAU|NAS|XAG/.test(s) ? (/XAG/.test(s) ? 3 : 2) : 5;
const FWN = D.forward || {}, FWS = FWN.summary || [];
const ENG = "ДВИГАТЕЛ", BH = "КУПИ И ДРЪЖ";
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
  if (ser.some(x => x.pts.length > 1)) lineChart($("#fw-chart"), ser, {h: 280, base: 0, yfmt: v => nf(v, 0), tfmt: v => nf(v, 1) + " б.т.", label: "Forward test: натрупан резултат"});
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
const WEB_PAGES = {live, forward, agents, news, infra};
