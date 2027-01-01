"""Правилата на скалпера след отварянето на борсата: следва силното движение, вместо да чака обръщане.

  index  Nasdaq от 9:30 до 15:00 Ню Йорк. (S&P 500 от 9:30 до 10:30 е само в теста: същият залог, по-слаб и с по-големи спадове.) Когато 5-мин свещ затвори на повече от 3 ATR от EMA(24), влиза по посоката ѝ.
         Стоп 2 ATR, цел 8 ATR, най-много 4 часа. Докато цената е толкова далеч, всяка следваща свещ е нов вход:
         до 3 сделки наведнъж (SLOTS).
  stock  Акции „в игра“: 20-те с най-голям обем в първите 5 минути спрямо обичайния им за същите 5 минути. Влиза по посоката, щом
         свещ затвори на повече от 2 ATR от EMA(24), по веднъж на акция, до 10:30. Стоп 4 ATR, цел 8 ATR, изход най-късно в 16:00.

Сигналът е при затваряне на свещта, входът е на отварянето на следващата. ATR е на 14 свещи от по 5 минути.
Как са избрани и какво показват в теста: rush_test.py и README.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .scalp_test import Market, hours

NY = "America/New_York"
HOURS = {"NASDAQ": (9.5, 15.0)}              # часове за вход; останалите индекси са само в първия час
SLOTS = {"NASDAQ": 3}                        # сделки наведнъж на един пазар; за останалите е една
RULE = dict(index=dict(k=3.0, stop=2.0, target=8.0, hold=48), stock=dict(k=2.0, stop=4.0, target=8.0, hold=48))
TOP, MIN_RV, MIN_PRICE, MIN_ATR, MIN_SHARES, MIN_DOLLARS = 20, 1.0, 5.0, 0.5, 1e6, 5e7
STOCK_COST, FEE = 0.0005, 0.0035            # на страна: спред и приплъзване като част от цената, комисиона в $ на акция


def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().values


def atr(h, l, c, new=None, n=14):
    """ATR; в първата свещ на деня (new) нощният скок не се брои."""
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    if new is not None:
        tr = np.where(new, h - l, tr)
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().values


class Index(Market):
    """Фючърс или индекс: цялата денонощна серия."""
    def __init__(self, name, a):
        super().__init__(name, a)
        self.hold, self.max_cost, self.slots = RULE["index"]["hold"], 0.5, SLOTS.get(name, 1)
        ny = hours(self.t + 300, NY)
        x, y = HOURS.get(name, (9.5, 10.5))
        self.open = (ny >= x) & (ny < y)


class Stock(Market):
    """Акция: само редовната сесия 9:30-16:00."""
    def __init__(self, name, a):
        ny = hours(a[:, 0].astype(int), NY)
        a = a[(ny >= 9.5) & (ny < 16)]
        self.name, self.max_cost, self.hold, self.slots = name, 0.5, RULE["stock"]["hold"], 1
        self.t = a[:, 0].astype(int)
        self.o, self.h, self.l, self.c = a[:, 1:5].T.copy()
        self.v = a[:, 5] if a.shape[1] > 5 else None
        self.day = pd.to_datetime(self.t, unit="s", utc=True).tz_convert(NY).strftime("%Y-%m-%d").values
        self.new = np.r_[True, self.day[1:] != self.day[:-1]]
        self.a = atr(self.h, self.l, self.c, self.new)
        ny = hours(self.t, NY)
        self.open = ny < 10.5
        self.late = (ny >= 15.9) | np.r_[self.new[1:], False]          # последната свещ на деня
        self.cost = 2 * (STOCK_COST * float(self.c[-1]) + FEE) if len(self.c) else 0.0


def beyond(m, k, every):
    """Свещите, затворили на повече от k ATR от EMA(24). every: всяка такава свещ, иначе само първата."""
    z = (m.c - ema(m.c, 24)) / np.where(m.a > 0, m.a, np.nan)
    p = np.r_[0.0, z[:-1]]
    up, dn = (z > k) & (every | ~(p > k)), (z < -k) & (every | ~(p < -k))
    return [(int(i), 1 if up[i] else -1) for i in np.flatnonzero((up | dn) & m.open)]


def signals(m, kind, days=None):
    """[(i, посока, сетъп, разстояние до стопа, разстояние до целта)]. За акция: само първият сигнал за деня и само в дните days."""
    r, out, seen = RULE[kind], [], set()
    for i, side in beyond(m, r["k"], kind == "index"):
        if kind == "stock":
            d = m.day[i]
            if d in seen or (days is not None and d not in days):
                continue
            seen.add(d)
        if i >= 200 and m.a[i] > 0:
            out.append((i, side, kind, float(r["stop"] * m.a[i]), float(r["target"] * m.a[i])))
    return out


def in_play(stocks):
    """{ден: [(символ, относителен обем)]}, TOP акции за всеки ден, само от данни до 9:35 същия ден."""
    rows = []
    for s, m in stocks.items():
        if len(m.t) < 300:
            continue
        st = np.flatnonzero(m.new)
        en = np.r_[st[1:], len(m.t)]
        H, L = np.maximum.reduceat(m.h, st), np.minimum.reduceat(m.l, st)
        C, V = m.c[en - 1], np.add.reduceat(m.v, st)
        pc = np.r_[np.nan, C[:-1]]
        tr = np.fmax(H - L, np.fmax(abs(H - pc), abs(L - pc)))
        roll = lambda x: pd.Series(x).rolling(14).mean().shift(1).values
        first = m.v[st]
        rows.append(pd.DataFrame(dict(d=m.day[st], s=s, rv=first / np.maximum(roll(first), 1), atr=roll(tr), sh=roll(V), dv=roll(C * V), o=m.o[st],
                                      ok=hours(m.t[st], NY) < 9.55)))
    if not rows:
        return {}
    x = pd.concat(rows)
    x = x[x.ok & (x.rv >= MIN_RV) & (x.atr > MIN_ATR) & (x.sh > MIN_SHARES) & (x.dv > MIN_DOLLARS) & (x.o > MIN_PRICE)]
    x = x.sort_values(["d", "rv"], ascending=[True, False]).groupby("d").head(TOP)
    return {d: list(zip(g.s, g.rv.round(1))) for d, g in x.groupby("d")}
