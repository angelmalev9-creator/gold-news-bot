// Икономически новини (само наблюдение): календар Forex Factory + официални прессъобщения на Фед и ЕЦБ.
const UA = {"User-Agent": "Mozilla/5.0 (compatible; fx-engine-research/1.0)"};
const FEEDS = [["Фед", "https://www.federalreserve.gov/feeds/press_all.xml"], ["ЕЦБ", "https://www.ecb.europa.eu/rss/press.html"]];

const tag = (s, t) => { const m = s.match(new RegExp(`<${t}[^>]*>([\\s\\S]*?)</${t}>`, "i")); return m ? m[1].replace(/<!\[CDATA\[|\]\]>/g, "").trim() : ""; };
const dec = s => s.replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'");

async function rss(src, url) {
  try {
    const r = await fetch(url, {headers: UA}); if (!r.ok) return [];
    const x = await r.text();
    return (x.match(/<item[\s\S]*?<\/item>/gi) || []).slice(0, 12).map(it => ({src, title: dec(tag(it, "title")), link: tag(it, "link"),
      date: tag(it, "pubDate") || tag(it, "dc:date")}));
  } catch (e) { return []; }
}

async function calendar() {
  try {
    const r = await fetch("https://nfs.faireconomy.media/ff_calendar_thisweek.json", {headers: UA}); if (!r.ok) return [];
    const j = await r.json();
    return j.filter(e => /high|medium/i.test(e.impact)).map(e => ({t: Math.floor(Date.parse(e.date) / 1000), cur: e.country,
      impact: String(e.impact).toLowerCase(), name: e.title, forecast: e.forecast || "", previous: e.previous || "", actual: e.actual || ""}));
  } catch (e) { return []; }
}

module.exports = async (req, res) => {
  const [cal, ...cb] = await Promise.all([calendar(), ...FEEDS.map(f => rss(f[0], f[1]))]);
  const items = cb.flat().filter(x => x.title).sort((a, b) => (Date.parse(b.date) || 0) - (Date.parse(a.date) || 0)).slice(0, 20);
  res.setHeader("Cache-Control", "public, s-maxage=600, stale-while-revalidate=1200");
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.status(200).send(JSON.stringify({generated: new Date().toISOString(), calendar: cal, cb: items}));
};
