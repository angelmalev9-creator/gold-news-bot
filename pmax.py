#!/usr/bin/env python3
"""
„A Simple 5-Minute Gold Strategy Using PMAX“ (Dan): индикаторът Profit Maximizer (PMax, KivancOzbilgic)
на 5-мин графика на златото. Настройки от видеото: източник (H+L)/2, ATR 10, множител 3, EMA 10.
  - PMax зелен -> само покупки, червен -> само продажби.
  - След смяната на цвета се чака ПОГЛЪЩАЩА свещ в същата посока, без голям фитил към посоката на сделката
    (за продажба: тялото поглъща предишната свещ и затваря близо до дъното си).
  - Вход веднага при затварянето ѝ. Стоп над/под линията на PMax (или над/под фитила).
  - Цел минимум 1:2 (или 1:3, или държиш, докато PMax смени цвета).
"""
import json
import os
import sys
import time

import gold_bot as gb
import strategy_lab as L
from million_moves import atr, ema


def pmax(bars, atr_len=10, mult=3.0, ma_len=10):
    """Pine кодът на PMax: EMA на hl2, ATR (RMA), трейлинг линии, посока +1/-1."""
    n = len(bars)
    src = [(b["h"] + b["l"]) / 2 for b in bars]
    ma = ema(src, ma_len)
    tr = [bars[0]["h"] - bars[0]["l"]] + [max(bars[i]["h"], bars[i - 1]["c"]) - min(bars[i]["l"], bars[i - 1]["c"]) for i in range(1, n)]
    a = [None] * n
    for i in range(n):
        if i == atr_len - 1:
            a[i] = sum(tr[:atr_len]) / atr_len
        elif i >= atr_len:
            a[i] = (a[i - 1] * (atr_len - 1) + tr[i]) / atr_len
    line, dr = [None] * n, [0] * n
    ls = ss = None
    d = 1
    for i in range(n):
        if ma[i] is None or a[i] is None:
            continue
        l0, s0 = ma[i] - mult * a[i], ma[i] + mult * a[i]
        lp = ls if ls is not None else l0
        sp = ss if ss is not None else s0
        ls = max(l0, lp) if ma[i] > lp else l0
        ss = min(s0, sp) if ma[i] < sp else s0
        d = 1 if d == -1 and ma[i] > sp else -1 if d == 1 and ma[i] < lp else d
        dr[i] = d
        line[i] = ls if d == 1 else ss
    return ma, line, dr


_MEMO = {}


def _pm(bars):
    k = (id(bars), len(bars))
    if k not in _MEMO:
        _MEMO.clear()
        _MEMO[k] = pmax(bars)
    return _MEMO[k]


def s_pmax(bars, X, first=True, wick=0.25, stop="line", tgt="2r", max_wait=24):
    """first: само първата поглъщаща свещ след смяната на цвета; wick: най-много такава част от свещта е фитил към посоката."""
    ma, line, dr = _pm(bars)
    out, taken, flip_i = [], set(), None
    for i in range(1, len(bars)):
        if dr[i] == 0 or line[i] is None:
            continue
        if dr[i] != dr[i - 1]:
            flip_i = i
        if flip_i is None or (first and flip_i in taken) or (max_wait and i - flip_i > max_wait and first):
            continue
        b, p = bars[i], bars[i - 1]
        side = dr[i]
        rng = b["h"] - b["l"]
        if rng <= 0:
            continue
        if side > 0:
            ok = b["c"] > b["o"] and b["c"] >= max(p["o"], p["c"]) and b["o"] <= min(p["o"], p["c"]) and (b["h"] - b["c"]) <= wick * rng
            sl = min(line[i], b["l"]) if stop == "line" else b["l"]
        else:
            ok = b["c"] < b["o"] and b["c"] <= min(p["o"], p["c"]) and b["o"] >= max(p["o"], p["c"]) and (b["c"] - b["l"]) <= wick * rng
            sl = max(line[i], b["h"]) if stop == "line" else b["h"]
        if not ok:
            continue
        sl -= side * 0.0002 * b["c"]                       # малко място над/под линията
        s = {"i": i, "side": side, "stop": sl}
        if tgt == "flip":
            s["exit"] = (lambda sd: (lambda j: dr[j] == -sd))(side)
            s["max_bars"] = 600
        else:
            s["tp_r"] = {"2r": 2.0, "3r": 3.0, "1.5r": 1.5}[tgt]
        out.append(s)
        taken.add(flip_i)
    return out


# ------------------------------------------------------------------ демо сметка на живо
STATE = os.path.join(gb.DATA, "pmax_state.json")
REPORT = os.path.join(gb.DATA, "pmax_report.json")
LIVE = dict(first=True, wick=0.25, stop="line", tgt="2r")
SHOW = [("Както във видеото: 1-вата поглъщаща след смяната, стоп над линията, цел 1:2", LIVE),
        ("Същото, цел 1:3", dict(LIVE, tgt="3r")),
        ("Същото, държи докато PMax смени цвета", dict(LIVE, tgt="flip")),
        ("Всяка поглъщаща свещ, докато цветът е същият, цел 1:2", dict(LIVE, first=False)),
        ("Стоп над/под фитила на свещта (по-къс), цел 1:2", dict(LIVE, stop="wick"))]


def run_step(cfg=gb.CFG, px=None, fx=None):
    """Отделна демо сметка на 5-мин бари (GC=F). Без памет: сделките след старта се смятат наново."""
    import wsb
    now = int(time.time())
    fx = fx or gb.eurusd()
    st = {"started": now}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    else:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    bars = [b for b in wsb.fetch("60d", "5m") if b["t"] + 300 <= now]
    px = px or bars[-1]["c"]
    X = {"A": atr(bars, 14)}
    allt = L.simulate(bars, s_pmax(bars, X, **LIVE), X["A"], fx)
    live = [t for t in allt if t["entry_t"] >= st["started"]]
    done = [t for t in live if not t["open"]]
    opn = next((t for t in live if t["open"]), None)
    if opn:
        side = 1 if opn["side"] == "BUY" else -1
        opn["float"] = round(((px - opn["entry"]) * side * opn["oz"] - L.COST * opn["oz"]) / fx, 2)
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if not rep or now - rep.get("generated", 0) > 3600:
        var = []
        for name, prm in SHOW:
            tr = [t for t in L.simulate(bars, s_pmax(bars, X, **prm), X["A"], fx) if not t["open"]]
            per = {}
            for pn, days in (("Последната седмица", 7), ("Последните 2 седмици", 14), ("Последния месец", 30), ("Всичките ~60 дни", 61)):
                tt = [t for t in tr if t["entry_t"] >= now - days * 86400]
                per[pn] = dict(gb.stats(tt, cfg["start_balance"]), per_month=round(len(tt) / (days / 30.4), 1))
            var.append({"name": name, "params": prm, "periods": per, "trades": tr[-80:] if prm is LIVE else []})
        rep = {"generated": now, "from": bars[0]["t"], "to": bars[-1]["t"], "variants": var,
               "gold_pct": round(100 * (bars[-1]["c"] / bars[0]["o"] - 1), 1)}
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    ma, line, dr = _pm(bars)
    cut = now - 3 * 86400
    k0 = next((i for i, b in enumerate(bars) if b["t"] >= cut), len(bars))
    return {"params": LIVE, "started": st["started"], "trades": done, "open": opn,
            "stats": gb.stats(done, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in done), 2), "bt": rep,
            "dir": dr[-1] if dr else 0,
            "bt_trades": [t for t in allt if t["entry_t"] >= cut and not t["open"]],
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2)] for b in bars[k0:]],
            "line": [round(x, 2) if x else None for x in line[k0:]], "ma": [round(x, 2) if x else None for x in ma[k0:]],
            "dirs": dr[k0:]}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    r = run_step()
    print(r["balance"], r["open"], r["dir"])
    for v in r["bt"]["variants"]:
        print(v["name"][:60], [(p["n"], p["winrate"], p["pnl"], p["pf"]) for p in v["periods"].values()])
