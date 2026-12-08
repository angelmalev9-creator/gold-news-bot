#!/usr/bin/env python3
"""PAPER търговия (без брокер, без реални пари, без LLM): python -m fx_engine.paper

На всеки час (GitHub Actions, след сваляне на новите свещи):
  1. изпълнява чакащите решения на ОТВАРЯНЕТО на следващия H1 бар (ask за покупка, bid за продажба
     + комисионна/приплъзване) - точно както в бектеста;
  2. за всеки инструмент: Regime Agent -> гласове на модулите от модела -> Skeptic вето -> цел;
  3. записва анализа (кой модул как е гласувал) и следи колко точен е всеки модул на живо.
Състояние: data/fx_engine/paper_state.json, сделки: paper_trades.json, история: paper_log.jsonl
"""
import json
import os

import numpy as np
import pandas as pd

from . import backtest as bt
from . import config as C
from . import data as D
from . import fusion as F
from . import regime as R
from .modules import MODULES

START_EQUITY = 10000.0
KEEP_BARS = 26000      # ~4 години H1: достатъчно за загряване на всички индикатори


def _load(p, default):
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return default


def _save(p, obj):
    with open(p, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def analyse(model, h1all, macro, cotd, cal):
    syms = list(h1all)
    tfd = {s: {tf: D.resample(h1all[s], tf) for tf in C.TIMEFRAMES} for s in syms}
    out = {}
    for sym in syms:
        h1 = h1all[sym]
        g = R.classify(h1)
        tg = {}
        for st in model["streams"]:
            fn = MODULES[st["module"]][0]
            params = dict(kv.split("=") for kv in st["param"].split(","))
            params = {k: (int(v) if v.lstrip("-").isdigit() else float(v) if v.replace(".", "", 1).isdigit() else v)
                      for k, v in params.items()}
            ctx = {"sym": sym, "tf": st["tf"], "macro": macro, "cot": cotd, "calendar": cal,
                   "other": {o: tfd[o][st["tf"]] for o in syms if o != sym}}
            df = tfd[sym][st["tf"]]
            sig = np.asarray(fn(df, ctx, **params), dtype=float)
            tg[(st["module"], st["tf"], st["param"])] = np.sign(D.to_h1(pd.Series(sig, index=df.index), st["tf"], h1.index).values)
        tgt, e, conflict, used = F.combine(tg, g, model, sym, explain=True)
        r = int(g[-1])
        votes = []
        for st in model["streams"]:
            k = (st["module"], st["tf"], st["param"])
            votes.append({"module": st["module"], "tf": st["tf"], "vote": int(tg[k][-1]),
                          "w": st["w"][r] if r >= 0 and sym in st["allowed"] else 0.0})
        out[sym] = {"t": str(h1.index[-1]), "close": float(h1.close.iloc[-1]), "regime": R.NAMES[r] if r >= 0 else "-",
                    "score": round(float(e[-1]), 3), "conflict": bool(conflict[-1]), "target": int(tgt[-1]), "votes": votes,
                    "vol": float(bt.vol_ann(h1)[-1])}
    return out


def main():
    mp = os.path.join(C.OUT, "model.json")
    if not os.path.exists(mp):
        print("няма model.json - първо: python -m fx_engine.research")
        return
    model = _load(mp, {})
    sp, tp, lp = (os.path.join(C.OUT, n) for n in ("paper_state.json", "paper_trades.json", "paper_log.jsonl"))
    state = _load(sp, {"equity": START_EQUITY, "pos": {}, "pending": {}, "last": {}, "module_live": {}, "started": None})
    trades = _load(tp, [])
    h1all = {s: v.iloc[-KEEP_BARS:] for s, v in D.load_all().items()}
    macro, cotd, cal = D.load_macro(), D.load_cot(), D.load_calendar()
    now = pd.Timestamp.now(tz="UTC")
    state["started"] = state["started"] or str(now)

    # 1. изпълнение на чакащите решения на отварянето на следващия бар
    for sym, pend in list(state["pending"].items()):
        h1 = h1all.get(sym)
        if h1 is None:
            continue
        after = h1[h1.index > pd.Timestamp(pend["decided"])]
        if after.empty:
            continue
        bar = after.iloc[0]
        bid, ask = float(bar.open), float(bar.open + bar.spread)
        cur = state["pos"].get(sym)
        if cur:                                    # затваряне
            px = bid - C.EXTRA[sym] if cur["dir"] > 0 else ask + C.EXTRA[sym]
            ret = cur["dir"] * (px / cur["px"] - 1) * cur["size"]
            pnl = ret * cur["notional_eq"]
            state["equity"] += pnl
            trades.append({"sym": sym, "dir": cur["dir"], "entry_t": cur["t"], "entry": cur["px"], "exit_t": str(after.index[0]),
                           "exit": round(px, 6), "size": cur["size"], "ret": round(ret, 5), "pnl": round(pnl, 2)})
            state["pos"].pop(sym)
        if pend["target"] != 0:                    # отваряне
            px = ask + C.EXTRA[sym] if pend["target"] > 0 else bid - C.EXTRA[sym]
            size = min(C.TARGET_VOL / max(pend["vol"], 1e-6), C.MAX_LEVER)
            state["pos"][sym] = {"dir": pend["target"], "px": round(px, 6), "t": str(after.index[0]), "size": round(size, 3),
                                 "notional_eq": round(state["equity"], 2)}
        state["pending"].pop(sym)

    # 2. нов анализ
    res = analyse(model, h1all, macro, cotd, cal)
    for sym, a in res.items():
        # точност на модулите на живо: гласът от предишния анализ срещу движението оттогава
        prev = state["last"].get(sym)
        if prev and prev["t"] != a["t"]:
            mv = a["close"] / prev["close"] - 1
            for v in prev["votes"]:
                if v["vote"] == 0:
                    continue
                k = f"{v['module']} {v['tf']}"
                s = state["module_live"].setdefault(k, {"n": 0, "hits": 0, "sum_bps": 0.0})
                s["n"] += 1
                s["hits"] += int(v["vote"] * mv > 0)
                s["sum_bps"] = round(s["sum_bps"] + v["vote"] * mv * 1e4, 2)
        state["last"][sym] = {k: a[k] for k in ("t", "close", "votes")}
        cur = state["pos"].get(sym, {}).get("dir", 0)
        if a["target"] != cur:
            state["pending"][sym] = {"target": a["target"], "decided": a["t"], "vol": a["vol"]}
    # оценка по пазара (mark-to-market)
    open_pnl = 0.0
    for sym, p in state["pos"].items():
        if sym in res:
            open_pnl += p["dir"] * (res[sym]["close"] / p["px"] - 1) * p["size"] * p["notional_eq"]
    state["open_pnl"] = round(open_pnl, 2)
    state["updated"] = str(now)
    state["analysis"] = res
    _save(sp, state)
    _save(tp, trades)
    line = json.dumps({"t": str(now), "equity": round(state["equity"] + open_pnl, 2),
                       "inst": {s: {"regime": a["regime"], "score": a["score"], "target": a["target"], "conflict": a["conflict"],
                                    "votes": {f"{v['module']} {v['tf']}": v["vote"] for v in a["votes"] if v["vote"]}}
                                for s, a in res.items()}}, ensure_ascii=False)
    lines = open(lp).read().splitlines()[-2999:] if os.path.exists(lp) else []
    with open(lp, "w") as f:
        f.write("\n".join(lines + [line]) + "\n")
    print("paper:", {s: (a["regime"], a["score"], a["target"], "КОНФЛИКТ" if a["conflict"] else "") for s, a in res.items()})
    print("капитал:", round(state["equity"], 2), "отворена P/L:", state["open_pnl"], "позиции:", list(state["pos"]))


if __name__ == "__main__":
    main()
