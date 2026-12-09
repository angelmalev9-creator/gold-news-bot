#!/usr/bin/env python3
"""Данни за страницата: криви на печалбата (кумулативно R, нето) по стратегия и група пазари,
и примерни сделки със свещи и очертана FVG.  python fvg/export_web.py -> fvg/page/data.json"""
import json, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E
res = json.load(open(f"{E.ROOT}/fvg/results.json"))["strategies"]
data = {s: E.load(s) for s in E.COST if os.path.isdir(f"{E.ROOT}/data/m5fx/{s}")}
G = {"Валути": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"], "Злато": ["XAUUSD"], "Индекси": ["NAS100", "SPX500", "GER40"]}
out = {"strategies": [], "examples": []}
for name, (fn, spec) in E.STRATS.items():
    p = res[name]["params"]; st = {s: fn(d, p) for s, d in data.items()}
    curves = {}
    for g, ss in G.items():
        tr = sorted([x for s in ss if s in data for x in E.sim(data[s], st[s], p, E.COST[s])], key=lambda x: x[1])
        if not tr: continue
        df = pd.DataFrame(tr, columns=["y", "d", "r", "g", "dir"])
        df["m"] = df.d.str[:7]
        m = df.groupby("m").r.sum().cumsum()
        oos = df[df.y >= 2023]
        curves[g] = {"m": list(m.index), "c": [round(float(v), 2) for v in m.values],
                     "oos_avg": round(float(oos.r.mean()), 3) if len(oos) else 0, "oos_n": int(len(oos)),
                     "oos_wr": round(float((oos.r > 0).mean()), 3) if len(oos) else 0}
    out["strategies"].append({"name": name, "params": p, "curves": curves, "perm_p": res[name].get("perm_p")})
    # примерни сделки: последната сделка на злато и на Nasdaq за първата стратегия
    if name == "FVG по тенденцията":
        for s in ["XAUUSD", "NAS100", "EURUSD"]:
            d = data[s]; trades = E.sim(d, st[s], p, E.COST[s])
            setups = {x[0]: x for x in st[s]}
            # намираме няколко последни сетъпа, които са сделки
            days = {t[1]: t for t in trades}
            for i0 in sorted(setups)[::-1]:
                if d.day.values[i0] in days:
                    i0, dirn, e, sl, _ = setups[i0]
                    t = days[d.day.values[i0]]
                    a, b = i0 - 30, min(len(d), i0 + 50)
                    c = d.iloc[a:b]
                    out["examples"].append({"sym": s, "dir": dirn, "entry": e, "stop": sl, "tp": e + dirn * p["rr"] * abs(e - sl),
                        "zone": [float(d.h.values[i0 - 2]), float(d.l.values[i0])] if dirn == 1 else [float(d.h.values[i0]), float(d.l.values[i0 - 2])],
                        "zi": 28, "r": round(t[2], 2), "day": t[1],
                        "t": [str(x)[11:16] for x in c.ts.dt.tz_convert("America/New_York")],
                        "o": c.o.round(5).tolist(), "h": c.h.round(5).tolist(), "l": c.l.round(5).tolist(), "c": c.c.round(5).tolist()})
                    break
mp = f"{E.ROOT}/fvg/page/meta.json"
if os.path.exists(mp): out["meta"] = json.load(open(mp))
json.dump(out, open(f"{E.ROOT}/fvg/page/data.json", "w"), ensure_ascii=False)
print("ok", [(s["name"], {g: v["c"][-1] for g, v in s["curves"].items()}) for s in out["strategies"]], [(x["sym"], x["day"], x["r"]) for x in out["examples"]])
