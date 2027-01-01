"""Тест на скалпинг стратегиите от видеото (swing/scalp.py) върху 5-мин свещи. Живият скалпер вече върви по rush.py.

    python -m swing.scalp_test DIR     -> DIR е папка с SYMBOL.csv.gz (клонът scalp-data, data/scalp); пише data/swing/scalp_test.json

Правилата за изход: стоп преди цел, ако са в една свещ; най-много HOLD свещи; затваряне преди нощта.
Контролата са същите сделки (посока, стоп и цел в ATR), отворени в случаен момент от същите часове.
"""
from __future__ import annotations

import gzip
import os
import sys

import numpy as np
import pandas as pd

from .scalp import NAMES, Q, atr, signals

# разход за цялата сделка (спред + приплъзване на вход и изход), в цената на инструмента
COST = {"GOLD": 0.40, "NASDAQ": 2.0, "SP500": 0.6, "EURUSD": 0.00008, "GBPUSD": 0.00012}
SESSION = {"GOLD": ("Europe/London", 8, 17), "EURUSD": ("Europe/London", 8, 17), "GBPUSD": ("Europe/London", 8, 17), "NASDAQ": ("America/New_York", 9.5, 15),
           "SP500": ("America/New_York", 9.5, 15)}
FILES = {"GOLD": "XAUUSD", "NASDAQ": "USATECHIDXUSD", "EURUSD": "EURUSD", "GBPUSD": "GBPUSD"}
HOLD, MAX_COST_R, FLAT_NY = 48, 0.20, 16.5          # най-много 4 часа; стопът е поне 5 пъти разхода; до 16:30 Ню Йорк


def hours(t, tz):
    x = pd.to_datetime(t, unit="s", utc=True).tz_convert(tz)
    return x.hour.values + x.minute.values / 60


def read(path):
    with gzip.open(path, "rt") as f:
        a = np.loadtxt(f, delimiter=",")
    return a[np.argsort(a[:, 0])]


def leave(o, h, l, c, late, j, side, stop, target, hold=HOLD):
    """Изход на сделка, влязла на отварянето на свещ j: (свещ, цена, причина) или None, ако данните свършват."""
    for i in range(j, min(j + hold, len(c))):
        if side * (o[i] - stop) <= 0:
            return i, o[i], "стоп"
        if i > j and side * (o[i] - target) >= 0:
            return i, o[i], "цел"
        if side * ((l if side > 0 else h)[i] - stop) <= 0:
            return i, stop, "стоп"
        if side * ((h if side > 0 else l)[i] - target) >= 0:
            return i, target, "цел"
        if late[i]:
            return i, c[i], "време"
    return (j + hold - 1, c[j + hold - 1], "време") if j + hold <= len(c) else None


class Market:
    def __init__(self, name, a):
        self.name, self.cost, self.max_cost, self.hold = name, COST[name], MAX_COST_R, HOLD
        self.t = a[:, 0].astype(int)
        self.o, self.h, self.l, self.c = a[:, 1:5].T.copy()
        self.a = atr(self.h, self.l, self.c)
        tz, x, y = SESSION[name]
        hh = hours(self.t + 300, tz)
        self.open = (hh >= x) & (hh < y)
        ny = hours(self.t + 300, "America/New_York")
        gap = np.r_[self.t[1:] - self.t[:-1] > 1800, False]       # за последната още не се знае
        self.late = ((ny >= FLAT_NY) & (ny < 18)) | gap                # преди дневната пауза и уикенда

    def slots(self, i, side):
        """Колко сделки наведнъж са позволени на този пазар."""
        return 1

    def follow(self, j, side, entry, stop, target, hold=HOLD):
        """Изходът на сделка, влязла на свещ j, или None, ако още тече."""
        x = leave(self.o, self.h, self.l, self.c, self.late, j, side, stop, target, hold)
        return dict(k=x[0], exit=float(x[1]), why=x[2]) if x else None

    def trade(self, i, side, stop, target, hold=HOLD, cost=None):
        j, cost = i + 1, self.cost if cost is None else cost
        if j >= len(self.t) or self.t[j] - self.t[i] > 900:
            return None
        e = self.o[j]
        risk, gain = side * (e - stop), side * (target - e)
        if risk <= 0 or gain <= 0 or self.cost / risk > self.max_cost:
            return None
        x = leave(self.o, self.h, self.l, self.c, self.late, j, side, stop, target, hold)
        if not x:
            return None
        return dict(i=i, j=j, k=x[0], t=self.t[j], side=side, R=(side * (x[1] - e) - cost) / risk, gross=side * (x[1] - e) / risk, why=x[2],
                    rr=gain / risk, risk=risk, mins=(x[0] - j + 1) * 5)


def run(m, sig, hold=HOLD):
    """Сделките на един пазар, по една отворена за всеки сетъп."""
    out, busy = [], {}
    for i, side, name, stop, target in sig:
        if not m.open[i] or i < busy.get(name, -1):
            continue
        r = m.trade(i, side, stop, target, hold)
        if r:
            busy[name] = r["k"]
            out.append(dict(sym=m.name, setup=name, **r))
    return pd.DataFrame(out)


def control(m, tr, rng, per=20, hold=HOLD):
    ok = np.flatnonzero(m.open & np.isfinite(m.a))
    res = np.full(len(tr), np.nan)
    for n, x in enumerate(tr.itertuples()):
        rs, d = [], x.risk / m.a[x.i]
        for i in rng.choice(ok[:-60], per):
            e, r = m.o[i + 1], d * m.a[i]
            y = m.trade(i, x.side, e - x.side * r, e + x.side * r * x.rr, hold)
            if y:
                rs.append(y["R"])
        res[n] = np.mean(rs) if rs else np.nan
    return res


def st(x):
    if not len(x):
        return dict(n=0)
    s = x.R.std(ddof=1) if len(x) > 1 else np.nan
    win, loss = x.R[x.R > 0].sum(), -x.R[x.R < 0].sum()
    return dict(n=len(x), win=round(float((x.R > 0).mean()), 3), rr=round(float(x.rr.median()), 2), R=round(float(x.R.mean()), 4),
                gross=round(float(x.gross.mean()), 4), t=round(float(x.R.mean() / s * len(x) ** .5), 2) if s and s > 0 else None,
                pf=round(float(win / loss), 2) if loss > 0 else None, mins=float(x.mins.median()))


def load(d):
    return {n: Market(n, read(os.path.join(d, f + ".csv.gz"))) for n, f in FILES.items() if os.path.exists(os.path.join(d, f + ".csv.gz"))}


# ---- всичко за сайта
SPLIT = pd.Timestamp("2026-01-01").timestamp()      # настройките се избират преди тази дата и се проверяват след нея


def grid():
    """Настройките, които се пробват за всеки сетъп (заедно с най-дългото държане: 1, 2, 4 и 8 часа)."""
    from itertools import product as P
    for k, kl, r in P((5, 8, 14), (3, 5), (1.0, 2.0)):
        for s in ("fvg", "liq"):
            yield s, dict(k_htf=k, k_ltf=kl, min_rr=r)
    for kl, e, r in P((3, 5), (0.2, 0.4), (1.5, 2.0, 3.0)):
        yield "eqh", dict(k_ltf=kl, eq=e, rr_eqh=r)
    for kl, e in P((3, 5), (0.2, 0.5)):
        yield "line", dict(k_ltf=kl, eq=e)


def best(M):
    """Най-добрата настройка на всеки сетъп до SPLIT (по t, поне 80 сделки) и какво прави същата настройка след това."""
    top, tried = {}, 0
    for s, q in grid():
        sg = {n: signals(m.t, m.o, m.h, m.l, m.c, dict(Q, **q), only=(s,)) for n, m in M.items()}
        for hold in (12, 24, 48, 96):
            tried += 1
            x = pd.concat([run(m, sg[n], hold) for n, m in M.items()], ignore_index=True)
            a, b = st(x[x.t < SPLIT]), st(x[x.t >= SPLIT])
            if a["n"] >= 80 and (s not in top or a["t"] > top[s]["before"]["t"]):
                top[s] = dict(q=dict(q, hold=hold * 5), before=a, after=b)
    return dict(tried=tried, top=top)


def account(M, sig, risk=None, free=False):
    """Сметка с 1000 € по видеото (scalp_bot.advance с ограниченията от видеото), пусната през целия период."""
    from . import scalp_bot as B
    old, risk = [m.cost for m in M.values()], risk or 0.01
    if free:
        for m in M.values():
            m.cost = 0.0
    s = B.new_state(min(int(m.t[0]) for m in M.values()))
    ev = sorted((int(M[n].t[i + 1]), n, i, side, k, a, b) for n, L in sig.items() for i, side, k, a, b in L if i + 1 < len(M[n].t))
    B.advance(s, M, ev, log=False, lim=B.VIDEO, risk={k: risk for k in NAMES})
    B.settle(s, M)
    for m, c in zip(M.values(), old):
        m.cost = c
    t = pd.DataFrame(s["trades"])
    t["m"] = t.exit_t.str[:7]
    bal = B.START + t.groupby("m").pnl.sum().cumsum()
    r = bal / np.r_[B.START, bal.values[:-1]] - 1
    eq = B.START + t.pnl.cumsum()
    return dict(risk=risk, n=len(t), win=round(float((t.pnl > 0).mean()), 3), end=round(s["balance"], 2), months=len(r), up=int((r > 0).sum()),
                best=round(float(r.max()), 4), worst=round(float(r.min()), 4), doubled=int((r >= 1).sum()),
                dd=round(float((eq / np.maximum(eq.cummax(), B.START) - 1).min()), 4), curve=[[k, round(float(v), 2)] for k, v in bal.items()])


def main(d):
    import json
    from .scalp_bot import DATA
    M, rng = load(d), np.random.default_rng(3)
    sig = {n: signals(m.t, m.o, m.h, m.l, m.c) for n, m in M.items()}
    T = []
    for n, m in M.items():
        x = run(m, sig[n])
        x["ctl"] = control(m, x, rng)
        T.append(x)
    T = pd.concat(T, ignore_index=True)
    full = lambda x: dict(st(x), ctl=round(float(x.ctl.mean()), 4) if len(x) else None)
    out = dict(start=str(pd.Timestamp(min(m.t[0] for m in M.values()), unit="s").date()), end=str(pd.Timestamp(max(m.t[-1] for m in M.values()), unit="s").date()),
               total=full(T), setups={s: full(T[T.setup == s]) for s in NAMES}, markets={n: full(T[T.sym == n]) for n in M},
               before=full(T[T.t < SPLIT]), after=full(T[T.t >= SPLIT]), account=account(M, sig), nocost=account(M, sig, free=True),
               risks=[{k: v for k, v in account(M, sig, risk=r).items() if k != "curve"} for r in (0.01, 0.02, 0.05)], tuned=best(M), cost=COST)
    with open(os.path.join(DATA, "scalp_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    r = main(sys.argv[1])
    import json
    for k, v in r.items():
        print(k, json.dumps(v, ensure_ascii=False)[:900])
