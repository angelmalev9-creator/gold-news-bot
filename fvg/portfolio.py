#!/usr/bin/env python3
"""Портфейл: 'FVG по тенденцията' (настройките, избрани на 2019-2022) само на злато и индекси.
0.5% риск на сделка от текущия капитал, $10 000 старт. Годишна доходност и най-голям спад.
python fvg/portfolio.py -> fvg/portfolio.json"""
import json, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E
p = json.load(open(f"{E.ROOT}/fvg/results.json"))["strategies"]["FVG по тенденцията"]["params"]
SYMS = ["XAUUSD", "NAS100", "SPX500", "GER40"]
out = {"params": p, "syms": SYMS}
for mult in (1, 2):
    tr = []
    for s in SYMS:
        d = E.load(s)
        tr += E.simulate(d, E.setups_fvg_trend(d, p), p["rr"], mult * E.COST[s], pen=0.5 * mult * E.COST[s])
    df = pd.DataFrame(tr, columns=["y", "d", "r", "g", "dir"]).sort_values("d", kind="stable")
    eq = 10000.0; peak = eq; dd = 0; yr = {}
    for y, g in df.groupby("y"):
        start = eq
        for r in g.r:
            eq *= 1 + 0.005 * r; peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
        yr[int(y)] = round((eq / start - 1) * 100, 1)
    out[f"cost{mult}x"] = {"years": yr, "end": round(eq), "maxdd_pct": round(dd * 100, 1), "n": len(df),
                           "oos_avgR": round(float(df[df.y >= 2023].r.mean()), 3)}
    print(mult, out[f"cost{mult}x"])
json.dump(out, open(f"{E.ROOT}/fvg/portfolio.json", "w"), ensure_ascii=False, indent=1)
