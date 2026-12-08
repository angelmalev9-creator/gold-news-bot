"""Доказателство за одита v3: решение на живо (отрязана история) срещу бектест за същия бар.

Употреба:  python fx_engine/audit_parity.py <папка с кода>   (напр. текущата или извлечена стара версия:
  git archive f8e0961 fx_engine | tar -x -C /tmp/v2src && ln -s $PWD/data /tmp/v2src/data)
Резултатът е в data/fx_engine/audit/parity_v2_vs_v3.json."""
import sys, warnings, json, time
warnings.filterwarnings("ignore")
src = sys.argv[1]
sys.path.insert(0, src)
import numpy as np
from fx_engine import data as D, streams as ST
from fx_engine.modules import MODULES
syms = ("EURUSD", "GBPUSD", "XAUUSD", "XAGUSD", "USDJPY", "AUDUSD", "USDCAD", "NAS100")
h1all = {s: D.load_h1(s) for s in syms}
macro, cotd, cal = D.load_macro(), D.load_cot(), D.load_calendar()
which = ["breakout:D1", "trend:D1", "momentum:D1", "price_action:H4", "support_resistance:D1", "market_structure:H4",
         "mean_reversion:H4", "liquidity:H1", "volume:D1", "correlation:D1", "random:D1"]
out = {"src": src}
d1 = D.resample(h1all["EURUSD"], "D1")
yrs = (d1.index[-1] - d1.index[0]).days / 365.25
out["d1_per_year"] = round(len(d1) / yrs, 1)
out["d1_weekend_bars"] = int((d1.index.dayofweek >= 5).sum())
rng = np.random.default_rng(7)
for w in which:
    m, tf = w.split(":")
    fn, _, _, grid = MODULES[m]
    p = grid[0]
    t = time.time()
    full_tf = {o: D.resample(h, tf) for o, h in h1all.items()}
    cx = {"sym": "EURUSD", "tf": tf, "macro": macro, "cot": cotd, "calendar": cal, "other": {o: v for o, v in full_tf.items() if o != "EURUSD"}}
    h1 = h1all["EURUSD"]
    full = np.sign(ST.compute(fn, p, full_tf["EURUSD"], cx, h1, tf)[0])
    n = len(h1)
    cuts = sorted(set(rng.integers(n - 8000, n - 1, size=10).tolist()))
    bad, nz_live, nz_full, ex = 0, 0, 0, []
    for c in cuts:
        t_end = h1.index[c - 1]
        part = {o: h[h.index <= t_end].iloc[-26000:] for o, h in h1all.items()}
        ptf = {o: D.resample(h, tf) for o, h in part.items()}
        c2 = dict(cx); c2["other"] = {o: v for o, v in ptf.items() if o != "EURUSD"}
        live = np.sign(ST.compute(fn, p, ptf["EURUSD"], c2, part["EURUSD"], tf)[0])[-1]
        nz_live += live != 0; nz_full += full[c - 1] != 0
        if live != full[c - 1]:
            bad += 1; ex.append([str(t_end)[:16], int(live), int(full[c - 1])])
    out[w] = {"checked": len(cuts), "mismatch": bad, "live_nonzero": int(nz_live), "backtest_nonzero": int(nz_full), "examples": ex[:3]}
    print(w, out[w], f"{time.time()-t:.0f}s", flush=True)
print("JSON", json.dumps(out, ensure_ascii=False))
