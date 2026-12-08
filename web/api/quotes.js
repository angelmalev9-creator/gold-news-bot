// Котировки на живо (само наблюдение): Yahoo Finance, кеш 30 секунди на ниво CDN. Без ключове, без брокер.
const MAP = {EURUSD: "EURUSD=X", GBPUSD: "GBPUSD=X", USDJPY: "JPY=X", AUDUSD: "AUDUSD=X", USDCAD: "CAD=X",
  XAUUSD: "GC=F", XAGUSD: "SI=F", NAS100: "^NDX"};
const UA = {"User-Agent": "Mozilla/5.0 (compatible; fx-engine-research/1.0)"};

async function one(sym, y) {
  for (const host of ["query1", "query2"]) {
    try {
      const r = await fetch(`https://${host}.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(y)}?interval=5m&range=1d`, {headers: UA});
      if (!r.ok) continue;
      const j = (await r.json()).chart.result[0], m = j.meta, ts = j.timestamp || [], cl = (j.indicators.quote[0] || {}).close || [];
      const series = ts.map((t, i) => [new Date(t * 1000).toISOString(), cl[i]]).filter(p => p[1] != null).slice(-60);
      const prev = m.chartPreviousClose || m.previousClose;
      return {price: m.regularMarketPrice, prev_close: prev, change_pct: prev ? m.regularMarketPrice / prev - 1 : null,
        time: new Date((m.regularMarketTime || 0) * 1000).toISOString(), source: "Yahoo Finance" + (/=F$/.test(y) ? " (фючърс)" : ""),
        ticker: y, series};
    } catch (e) { /* следващ хост */ }
  }
  return {error: "няма отговор", ticker: y};
}

module.exports = async (req, res) => {
  const out = {};
  await Promise.all(Object.entries(MAP).map(async ([s, y]) => { out[s] = await one(s, y); }));
  res.setHeader("Cache-Control", "public, s-maxage=30, stale-while-revalidate=60");
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.status(200).send(JSON.stringify({generated: new Date().toISOString(), quotes: out}));
};
