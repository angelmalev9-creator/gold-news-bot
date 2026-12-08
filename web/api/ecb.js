// Официални дневни референтни курсове на ЕЦБ (през Frankfurter API) - втори, независим източник за FX.
const URLS = ["https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR,GBP,JPY,AUD,CAD",
  "https://api.frankfurter.app/latest?from=USD&to=EUR,GBP,JPY,AUD,CAD"];

module.exports = async (req, res) => {
  let j = null, err = null;
  for (const u of URLS) {
    try { const r = await fetch(u); if (r.ok) { j = await r.json(); break; } err = "HTTP " + r.status; } catch (e) { err = String(e); }
  }
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  if (!j || !j.rates) { res.status(502).send(JSON.stringify({error: err || "няма данни"})); return; }
  const r = j.rates, d = j.date;
  const rates = {EURUSD: {rate: 1 / r.EUR, date: d}, GBPUSD: {rate: 1 / r.GBP, date: d}, USDJPY: {rate: r.JPY, date: d},
    AUDUSD: {rate: 1 / r.AUD, date: d}, USDCAD: {rate: r.CAD, date: d}};
  res.setHeader("Cache-Control", "public, s-maxage=3600, stale-while-revalidate=7200");
  res.status(200).send(JSON.stringify({source: "ЕЦБ (Frankfurter)", date: d, rates}));
};
