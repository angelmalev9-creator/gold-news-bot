/* Зареждане на данните за таблото: първо от Supabase (RPC функции в схемата fx), при проблем – директно
   от GitHub (пакетът, който Python двигателят качва на всеки час). Само четене; ключът е публичният
   (publishable) ключ на Supabase, защитен с права само за четене на FX данните. */
(function () {
  const C = window.FX_CFG || {};
  const RAW = C.githubRaw || "https://raw.githubusercontent.com/angelmalev9-creator/gold-news-bot/main/data/fx_engine/web/";
  async function sb(fn, args) {
    if (!C.supabaseUrl || !C.supabaseKey) throw new Error("Supabase не е настроен");
    const r = await fetch(`${C.supabaseUrl}/rest/v1/rpc/${fn}`, {method: "POST",
      headers: {apikey: C.supabaseKey, Authorization: "Bearer " + C.supabaseKey, "Content-Type": "application/json"},
      body: JSON.stringify(args || {})});
    if (!r.ok) throw new Error(fn + ": HTTP " + r.status);
    return r.json();
  }
  const RAWS = [RAW].concat(C.githubRawFallback || []);   // резервен адрес (напр. работният клон, докато main няма пакета)
  async function raw(name) {
    let err;
    for (const base of RAWS) {
      try {
        const r = await fetch(base + name + "?t=" + Math.floor(Date.now() / 120000), {cache: "no-store"});
        if (r.ok) return await r.json();
        err = new Error(name + ": HTTP " + r.status);
      } catch (e) { err = e; }
    }
    throw err;
  }
  window.FX_SRC = null;
  window.FX_LOAD = async function () {
    try { const b = await sb("fx_bundle"); if (b && b.rep) { window.FX_SRC = "Supabase"; return b; } } catch (e) { console.warn(e.message); }
    try { const b = await raw("bundle.json"); window.FX_SRC = "GitHub"; return b; } catch (e) { console.error(e); return null; }
  };
  const BARS = {};
  window.FX_BARS = async function (tf) {
    if (BARS[tf]) return BARS[tf];
    let b = null;
    try { b = await sb("fx_bars", {tf}); } catch (e) { }
    if (!b || !Object.keys(b).length) b = await raw(tf == "H1" ? "bars_h1.json" : "bars_d1.json");
    return (BARS[tf] = b);
  };
  window.FX_META = async function () {
    try { return await sb("fx_meta"); } catch (e) { const b = await raw("bundle.json"); return {generated: b.generated}; }
  };
  window.FX_DB_USAGE = () => sb("fx_usage");
  let SIMP = null;
  window.FX_SIM = function () { return SIMP || (SIMP = raw("sim.json").catch(e => { SIMP = null; throw e; })); };
})();
