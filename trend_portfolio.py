#!/usr/bin/env python3
"""
Тренд портфейл: стратегиите, които в лабораторията (strategy_lab.py) минаха честния тест -
на плюс и в първата година (настройка), и във втората (проверка), и при дневните данни за 20 години.
  1. Supertrend Smart (3.0, ATR 14) на 1ч, стоп 3xATR, трейлинг 3xATR
  2. Donchian 20 пробив на 1ч, стоп 2xATR, трейлинг 3xATR
  3. Donchian 100 пробив на дневни, стоп 2xATR, трейлинг 4xATR
  4. Фибоначи отдръпване под 50% по EMA200 (видеото на Trade with Pat), стоп под 78.6%, цел 2R
     - почти не е свързана с другите (корелация ~0.05), затова намалява просадката
Всяка с риск €100 на сделка, по една позиция на стратегия. Без памет: сделките след старта се смятат наново.
"""
import json
import os
import time

import gold_bot as gb
import strategy_lab as L

STATE = os.path.join(gb.DATA, "trend_state.json")
LEGS = [
    ("Supertrend Smart 1ч", "1h", L.s_supertrend, dict(sens=3.0, n=14, smart=True)),
    ("Donchian 20 · 1ч", "1h", L.s_donchian, dict(n=20, trail=3.0, trend=False)),
    ("Donchian 100 · дневни", "1d", L.s_donchian, dict(n=100, trail=4.0, trend=False)),
    ("Фибоначи отдръпване + EMA200 · 1ч", "1h", L.s_fib_pullback, dict(piv=3, stop="786", tgt="2r", min_red=3)),
]


def run_step(cfg=gb.CFG, px=None, fx=None):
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
    data = {"1h": [b for b in wsb.fetch("60d", "60m") if b["t"] + 3600 <= now],
            "1d": [b for b in wsb.fetch("2y", "1d") if b["t"] + 86400 <= now]}
    px = px or data["1h"][-1]["c"]
    trades, opn, legs = [], [], []
    for name, tf, fn, prm in LEGS:
        bars = data[tf]
        X = L.ctx(bars)
        tr = [dict(t, strat=name) for t in L.simulate(bars, fn(bars, X, **prm), X["A"], fx) if t["entry_t"] >= st["started"]]
        done = [t for t in tr if not t["open"]]
        op = [t for t in tr if t["open"]]
        for t in op:
            side = 1 if t["side"] == "BUY" else -1
            t["float"] = round(((px - t["entry"]) * side * t["oz"] - L.COST * t["oz"]) / fx, 2)
        trades += done
        opn += op
        legs.append({"name": name, "stats": gb.stats(done, cfg["start_balance"]), "open": len(op)})
    trades.sort(key=lambda t: t["entry_t"])
    lab = None
    lp = os.path.join(gb.DATA, "lab_report.json")
    if os.path.exists(lp):
        with open(lp, encoding="utf-8") as f:
            lab = json.load(f)
    return {"started": st["started"], "trades": trades, "open": opn, "legs": legs,
            "stats": gb.stats(trades, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in trades), 2),
            "float": round(sum(t["float"] for t in opn), 2), "lab": lab}
