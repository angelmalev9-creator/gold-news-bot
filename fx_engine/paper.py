#!/usr/bin/env python3
"""PAPER търговия (без брокер, без реални пари, без LLM): python -m fx_engine.paper

На всеки час (GitHub Actions, след сваляне на новите свещи):
  1. изпълнява чакащите виртуални поръчки на ОТВАРЯНЕТО на първия H1 бар след решението
     (ask за покупка, bid за продажба + комисионна/приплъзване) - точно както в бектеста;
  2. за всеки инструмент: Regime Agent -> гласове на ВСИЧКИ модули -> централен двигател (само модулите
     от модела имат тегло) -> Skeptic вето -> цел;
  3. ако целта се различава от позицията -> нова чакаща поръчка; ако вече съвпада -> старата се отменя;
  4. записва анализа, поръчките и колко точен е всеки модул на живо.
Файлове (data/fx_engine/): paper_state.json, paper_trades.json, paper_orders.json, paper_log.jsonl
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
from . import streams as ST
from .modules import MODULES

START_EQUITY = 10000.0
KEEP_BARS = 26000      # ~4 години H1: достатъчно за загряване на индикаторите (research.py проверява съвпадението)


def _load(p, default):
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return default


def _save(p, obj):
    with open(p, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def parse_params(pk):
    out = {}
    for kv in pk.split(","):
        k, v = kv.split("=")
        try:
            out[k] = int(v)
        except ValueError:
            try:
                out[k] = float(v)
            except ValueError:
                out[k] = v
    return out


def stream_list(model):
    """Всички модули с параметъра, избран от изследването (за наблюдение) + тези в модела."""
    rep = _load(os.path.join(C.OUT, "report.json"), {})
    ss = {(m["module"], m["tf"], m["param"]) for m in rep.get("modules", [])}
    ss |= {(s["module"], s["tf"], s["param"]) for s in model.get("streams", [])}
    return sorted(ss)


def analyse(model, h1all, macro, cotd, cal):
    syms = list(h1all)
    tfd = {s: {tf: D.resample(h1all[s], tf) for tf in C.TIMEFRAMES} for s in syms}
    streams = stream_list(model)
    wmap = {(s["module"], s["tf"], s["param"]): s for s in model.get("streams", [])}
    out = {}
    for sym in syms:
        h1 = h1all[sym]
        g = R.classify(h1)
        tg = {}
        for (m, tf, pk) in streams:
            if m not in MODULES:
                continue
            ctx = {"sym": sym, "tf": tf, "macro": macro, "cot": cotd, "calendar": cal,
                   "other": {o: tfd[o][tf] for o in syms if o != sym}}
            tg[(m, tf, pk)] = np.sign(ST.compute(MODULES[m][0], parse_params(pk), tfd[sym][tf], ctx, h1, tf)[0])
        tgt, e, conflict, used = F.combine(tg, g, model, sym, explain=True)
        r = int(g[-1])
        votes = []
        for k in streams:
            if k not in tg:
                continue
            st = wmap.get(k)
            w = st["w"][r] if st and r >= 0 and sym in st["allowed"] else 0.0
            votes.append({"module": k[0], "tf": k[1], "vote": int(tg[k][-1]), "w": w, "in_model": st is not None})
        out[sym] = {"t": str(h1.index[-1]), "close": float(h1.close.iloc[-1]), "regime": R.NAMES[r] if r >= 0 else "-",
                    "score": round(float(e[-1]), 3), "conflict": bool(conflict[-1]), "target": int(tgt[-1]), "votes": votes,
                    "vol": float(bt.vol_ann(h1)[-1]), "age_h": round((pd.Timestamp.now(tz="UTC") - h1.index[-1]).total_seconds() / 3600 - 1, 1)}
    return out


def main():
    mp = os.path.join(C.OUT, "model.json")
    if not os.path.exists(mp):
        print("няма model.json - първо: python -m fx_engine.research")
        return
    model = _load(mp, {})
    sp, tp, op, lp = (os.path.join(C.OUT, n) for n in ("paper_state.json", "paper_trades.json", "paper_orders.json", "paper_log.jsonl"))
    state = _load(sp, {"equity": START_EQUITY, "pos": {}, "pending": {}, "last": {}, "module_live": {}, "started": None})
    trades = _load(tp, [])
    orders = _load(op, [])
    h1all = {s: v.iloc[-KEEP_BARS:] for s, v in D.load_all().items()}
    macro, cotd, cal = D.load_macro(), D.load_cot(), D.load_calendar()
    now = pd.Timestamp.now(tz="UTC")
    state["started"] = state["started"] or str(now)
    oid = {o["id"]: o for o in orders}

    # 1. изпълнение на чакащите поръчки на отварянето на първия бар след решението
    for sym, pend in list(state["pending"].items()):
        h1 = h1all.get(sym)
        if h1 is None:
            continue
        after = h1[h1.index > pd.Timestamp(pend["decided"])]
        if after.empty:
            continue
        bar = after.iloc[0]
        t_fill = str(after.index[0])
        bid, ask = float(bar.open), float(bar.open + bar.spread)
        cur = state["pos"].get(sym)
        if cur:                                    # затваряне
            px = bid - C.EXTRA[sym] if cur["dir"] > 0 else ask + C.EXTRA[sym]
            hours = (after.index[0] - pd.Timestamp(cur["t"])).total_seconds() / 3600
            idx = pd.DatetimeIndex([pd.Timestamp(cur["t"]), after.index[0]])
            rate = bt.swap_pa(sym, idx)[0 if cur["dir"] > 0 else 1].mean()   # суап, както в бектеста
            fin = cur["size"] * rate * hours / bt.HOURS_PA
            ret = cur["dir"] * (px / cur["px"] - 1) * cur["size"] - fin
            pnl = ret * cur["notional_eq"]
            state["equity"] += pnl
            trades.append({"sym": sym, "dir": cur["dir"], "entry_t": cur["t"], "entry": cur["px"], "exit_t": t_fill,
                           "exit": round(px, 6), "size": cur["size"], "ret": round(ret, 5), "pnl": round(pnl, 2),
                           "fin": round(fin * cur["notional_eq"], 2)})
            state["pos"].pop(sym)
        if pend["target"] != 0:                    # отваряне
            px = ask + C.EXTRA[sym] if pend["target"] > 0 else bid - C.EXTRA[sym]
            size = min(C.TARGET_VOL / max(pend["vol"], 1e-6), C.MAX_LEVER)
            state["pos"][sym] = {"dir": pend["target"], "px": round(px, 6), "t": t_fill, "size": round(size, 3),
                                 # всеки инструмент получава 1/N от капитала - точно както в бектеста (research.pool)
                                 "notional_eq": round(state["equity"] / len(C.SYMBOLS), 2)}
        o = oid.get(pend.get("id"))
        if o:
            o.update({"status": "изпълнена", "filled_t": t_fill, "fill_px": round(px if pend["target"] or cur else bid, 6)})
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
        pend = state["pending"].get(sym)
        if a["target"] != cur:
            if pend and pend["target"] == a["target"]:
                pend["decided"] = a["t"]                     # същото решение, по-нов бар
                continue
            if pend:                                         # друго решение -> старата поръчка се отменя
                o = oid.get(pend.get("id"))
                if o:
                    o.update({"status": "отменена", "cancelled_t": a["t"], "why": "двигателят промени решението"})
            new_id = f"{sym}-{a['t'][:13]}"
            state["pending"][sym] = {"id": new_id, "target": a["target"], "decided": a["t"], "vol": a["vol"]}
            o = {"id": new_id, "sym": sym, "created": a["t"], "from": cur, "to": a["target"], "score": a["score"],
                 "regime": a["regime"], "status": "чака"}
            orders.append(o)
            oid[new_id] = o
        elif pend:                                           # целта вече съвпада с позицията -> няма какво да се прави
            o = oid.get(pend.get("id"))
            if o:
                o.update({"status": "отменена", "cancelled_t": a["t"], "why": "целта съвпада с текущата позиция"})
            state["pending"].pop(sym)
    # оценка по пазара (mark-to-market)
    open_pnl = 0.0
    for sym, p in state["pos"].items():
        if sym in res:
            open_pnl += p["dir"] * (res[sym]["close"] / p["px"] - 1) * p["size"] * p["notional_eq"]
    state["open_pnl"] = round(open_pnl, 2)
    state["updated"] = str(now)
    state["analysis"] = res
    state["data_age_h"] = max((a["age_h"] for a in res.values()), default=None)
    _save(sp, state)
    _save(tp, trades)
    _save(op, orders[-1000:])
    line = json.dumps({"t": str(now), "equity": round(state["equity"] + open_pnl, 2),
                       "inst": {s: {"regime": a["regime"], "score": a["score"], "target": a["target"], "conflict": a["conflict"],
                                    "votes": {f"{v['module']} {v['tf']}": v["vote"] for v in a["votes"] if v["vote"]}}
                                for s, a in res.items()}}, ensure_ascii=False)
    lines = open(lp).read().splitlines()[-2999:] if os.path.exists(lp) else []
    with open(lp, "w") as f:
        f.write("\n".join(lines + [line]) + "\n")
    print("paper:", {s: (a["regime"], a["score"], a["target"], "КОНФЛИКТ" if a["conflict"] else "") for s, a in res.items()})
    print("капитал:", round(state["equity"], 2), "отворена P/L:", state["open_pnl"], "позиции:", list(state["pos"]),
          "чакащи:", list(state["pending"]), "данни на:", state["data_age_h"], "ч")


if __name__ == "__main__":
    main()
