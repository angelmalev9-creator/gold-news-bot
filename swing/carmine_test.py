"""Тест на стратегията на Carmine Rosato (swing/carmine.py). Пише data/swing/carmine_test.json.

    python -m swing.carmine_test SCALP M5FX

SCALP: data/scalp от клона scalp-data; M5FX: data/m5fx от клона claude/project-thread-pvdvf2. И двата са 5-мин свещи на Dukascopy, съвпадат до цент,
но във всеки липсват различни дни, затова се обединяват (2019-2026, над 90% от борсовите дни).

Сметката е с 1% риск на сделка, до 20 пъти ливъридж, до една сделка наведнъж за сетъп и пазар, при -3% за деня спира. Разход 0,01% от цената за цялата сделка.
original: правилата от видеото, 9:30-11:30 Ню Йорк, без нагаждане.
tuned:    за всеки сетъп 32-61 варианта; избран е най-добрият за 2019-2022, проверката е 2023-2026. fail и trap не са на плюс за 2019-2022 в нито един вариант и отпадат.
bot:      сегашният скалпер само на Nasdaq за 2019-2020. Тези години не са ползвани при избора на правилата му, за разлика от 2021-2026.
"""
from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np
import pandas as pd

from . import carmine, rush, scalp_bot as B
from .scalp_test import hours, read

COST, MAX_COST, HOLD = 1e-4, 0.25, 78
MARKETS = {"SP500": ("USA500IDXUSD", "SPX500"), "NASDAQ": ("USATECHIDXUSD", "NAS100")}
TUNED = dict(thin=dict(body=1.8, thin_wait=12, pad=0.1, hours=(9.5, 11.5)), retest=dict(brk=0.2, ret_wait=24, tol=0.5, pad=0.5, hours=(9.5, 15.5)),
             zone=dict(drop=3.0, base_h=2.0, rally=1.5, deep=1.0, pad=0.5, hours=(9.5, 11.5)))
ts = lambda x: pd.Timestamp(x).timestamp()


def candles(a, b):
    """Двата източника в един, без повторения."""
    x = [pd.DataFrame(read(a)[:, :5], columns=list("tohlc"))] + [pd.read_csv(f)[list("tohlc")] for f in sorted(glob.glob(os.path.join(b, "*.csv.gz")))]
    return pd.concat(x).drop_duplicates("t").sort_values("t").values.astype(float)


def trades(name, a, q=None, only=None):
    """Сделките: вход на отварянето на следващата свещ, изход само на стоп, цел или в 16:00."""
    t = a[:, 0].astype(int)
    o, h, l, c = a[:, 1:5].T.copy()
    ny = hours(t + 300, "America/New_York")
    late = ((ny >= 16) & (ny < 18)) | np.r_[t[1:] - t[:-1] > 1800, False]
    out, busy = [], {}
    for i, side, n, stop, target in carmine.signals(t, o, h, l, c, q, only):
        if i < busy.get(n, -1) or i + 1 >= len(t) or t[i + 1] - t[i] > 900:
            continue
        e = o[i + 1]
        r = side * (e - stop)
        if r <= 0 or side * (target - e) <= 0 or COST * e / r > MAX_COST:
            continue
        x = None
        for j in range(i + 1, min(i + 1 + HOLD, len(t))):
            if side * (o[j] - stop) <= 0:
                x = o[j]
            elif side * ((l if side > 0 else h)[j] - stop) <= 0:
                x = stop
            elif side * ((h if side > 0 else l)[j] - target) >= 0:
                x = target
            elif late[j]:
                x = c[j]
            if x is not None:
                break
        x = c[j] if x is None else x
        busy[n] = j
        g = side * (x - e) / r
        out.append((t[i + 1], t[j] + 300, name, n, side, g - COST * e / r, g, r / e))
    return pd.DataFrame(out, columns="t x sym setup side R gross risk".split())


def account(T, a, b, risk=0.01, cap=20.0, stop=0.03):
    T = T[(T.t >= ts(a)) & (T.t < ts(b))].sort_values("t")
    bal, held, eq, day, lost, took = B.START, [], [(ts(a), B.START)], None, 0.0, []

    def close(until):
        nonlocal bal, lost
        for p in sorted(p for p in held if p[0] <= until):
            held.remove(p)
            bal += p[2]
            eq.append((p[0], bal))
            lost += p[2] if p[0] // 86400 == day else 0
    for r in T.itertuples():
        close(r.t)
        if r.t // 86400 != day:
            day, lost = r.t // 86400, 0.0
        amount = min(bal * risk / r.risk, bal * cap - sum(p[1] for p in held))
        if lost > -stop * (bal - lost) and amount >= bal * 0.05:
            held.append((r.x, amount, amount * r.R * r.risk))
            took.append(r.R)
    close(9e18)
    v = np.array([x for _, x in eq])
    return dict(end=round(float(bal), 2), n=len(took), win=round(float((np.array(took) > 0).mean()), 3), R=round(float(np.mean(took)), 3),
                dd=round(float((v / np.maximum.accumulate(v) - 1).min()), 3))


def bot(a):
    """Сегашният скалпер само на Nasdaq, 2019-2020."""
    m = rush.Index("NASDAQ", a[a[:, 0] < ts("2020-12-01")])
    ev = sorted((int(m.t[i + 1]), "NASDAQ", i, s, k, x, y) for i, s, k, x, y in rush.signals(m, "index") if i + 1 < len(m.t))
    out = {}
    for name, cost in (("low", 0.8), ("usual", 1.5), ("high", 2.0)):
        m.cost, s = cost, B.new_state(int(m.t[0]))
        B.advance(s, {"NASDAQ": m}, ev, log=False)
        B.settle(s, {"NASDAQ": m})
        p = np.r_[B.START, B.START + np.cumsum([x["pnl"] for x in s["trades"]])]
        out[name] = dict(cost=cost, end=round(float(s["balance"]), 2), n=len(s["trades"]), dd=round(float((p / np.maximum.accumulate(p) - 1).min()), 3))
    return out


def main(scalp, m5fx):
    D = {k: candles(os.path.join(scalp, x + ".csv.gz"), os.path.join(m5fx, y)) for k, (x, y) in MARKETS.items()}
    O = {k: trades(k, a) for k, a in D.items()}
    row = lambda x: dict(n=len(x), win=round(float((x.R > 0).mean()), 3), R=round(float(x.R.mean()), 3), gross=round(float(x.gross.mean()), 3))
    T = pd.concat([trades(k, a, q, (n,)) for k, a in D.items() for n, q in TUNED.items()])
    sp = O["SP500"]
    out = dict(names=carmine.NAMES, start="2019", end="2026",
               original={k: dict(row(x), setups={n: row(y) for n, y in x.groupby("setup")}) for k, x in O.items()},
               account=account(sp, "2019-01-01", "2027-01-01"), account_free=account(sp.assign(R=sp.gross), "2019-01-01", "2027-01-01"),
               year=account(sp, "2026-01-01", "2027-01-01"), month=account(sp, "2026-12-01", "2027-01-01"),
               tuned=dict(chosen=account(T, "2019-01-01", "2023-01-01"), unseen=account(T, "2023-01-01", "2027-01-01")), bot=bot(D["NASDAQ"]))
    with open(os.path.join(B.DATA, "carmine_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    for k, v in main(*sys.argv[1:3]).items():
        print(k, json.dumps(v, ensure_ascii=False))
