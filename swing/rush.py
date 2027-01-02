"""Правилата на скалпера след отварянето на борсата: следва силното движение, вместо да чака обръщане.

  index  Nasdaq от 9:30 до 15:00 Ню Йорк. (S&P 500 от 9:30 до 10:30 е само в теста: същият залог, по-слаб и с по-големи спадове.) Когато 5-мин свещ затвори на повече от 3 ATR от EMA(24), влиза по посоката ѝ.
         Стоп 2 ATR, цел 12 ATR, иначе държи до края на деня (16:30), за да хване големите движения. Докато цената е толкова далеч, всяка следваща свещ е нов вход. Преди всеки вход ботът
         оценява графиката (grade) и според оценката позволява повече или по-малко сделки наведнъж (SLOTS).
  stock  Акции „в игра“: 20-те с най-голям обем в първите 5 минути спрямо обичайния им за същите 5 минути. Влиза по посоката, щом
         свещ затвори на повече от 2 ATR от EMA(24), по веднъж на акция, до 10:30. Стоп 4 ATR, цел 8 ATR, изход най-късно в 16:00.

Сигналът е при затваряне на свещта, входът е на отварянето на следващата. ATR е на 14 свещи от по 5 минути.
Как са избрани и какво показват в теста: rush_test.py и README.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .scalp import higher, pivots, structure
from .scalp_test import Market, hours

NY = "America/New_York"
HOURS = {"NASDAQ": (9.5, 15.0)}              # часове за вход; останалите индекси са само в първия час
# Оценката на графиката (grade): колко от шестте проверки са изпълнени. Според нея са позволените сделки наведнъж на пазара.
CHECKS = ("strong", "vwap", "trend", "hour", "extreme", "room")
# При оценка 0, 1, 2 ... 6. Слабите графики се пропускат. Таванът е от правилата на Костенурките: най-много 6 единици риск в тясно свързани пазари (беше 10).
SLOTS = (0, 0, 0, 0, 2, 4, 6)
RULE = dict(index=dict(k=3.0, stop=2.0, target=12.0, hold=100), stock=dict(k=2.0, stop=4.0, target=8.0, hold=48))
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


def grade(m, ny, side):
    """Шестте проверки на графиката за покупка (side 1) или продажба (-1), за всяка свещ. Ползват само затворени свещи.

    strong   движението е над 4 ATR от EMA(24), не само над 3
    vwap     цената е над 3 ATR от средната за деня (VWAP, тук по време: в историята няма истински обем)
    trend    структурата на 30 минути (BOS/CHoCH) е в същата посока
    hour     първият час след отварянето на Ню Йорк
    extreme  цената е до новия връх/дъно на деня (в крайните 5% от диапазона)
    room     последното 5-минутно дъно/връх е поне на 3 ATR зад цената: импулсът е чист, стоповете на другите са далеч
    """
    o, h, l, c = (m.o, m.h, m.l, m.c) if side > 0 else (-m.o, -m.l, -m.h, -m.c)
    a = np.where(m.a > 0, m.a, np.nan)
    day = ((pd.to_datetime(m.t, unit="s", utc=True).tz_convert(NY) + pd.Timedelta(hours=7)).strftime("%Y%m%d")).values      # ден от 17:00 Ню Йорк
    g = pd.DataFrame(dict(x=(h + l + c) / 3, h=h, l=l)).groupby(day)
    vwap = (g.x.cumsum() / (g.cumcount() + 1)).values
    top, low = g.h.cummax().values, g.l.cummin().values
    _, _, bh, bl, bc, known = higher(m.t, o, h, l, c)
    trend = np.r_[0, structure(bh, bl, bc, 3)][known]
    last = np.full(len(c), np.nan)
    lows = pivots(h, l, 5)[1]
    lows = lows[lows + 5 < len(c)]
    last[lows + 5] = l[lows]
    last = pd.Series(last).ffill().values
    with np.errstate(invalid="ignore"):
        return dict(strong=(c - ema(c, 24)) / a > 4, vwap=(c - vwap) / a > 3, trend=trend > 0, hour=(ny >= 9.5) & (ny < 10.5),
                    extreme=(c - low) / np.maximum(top - low, 1e-12) > 0.95, room=(c - last) / a > 3)


class Index(Market):
    """Фючърс или индекс: цялата денонощна серия."""
    def __init__(self, name, a):
        super().__init__(name, a)
        self.hold, self.max_cost = RULE["index"]["hold"], 0.5
        ny = hours(self.t + 300, NY)
        x, y = HOURS.get(name, (9.5, 10.5))
        self.open = (ny >= x) & (ny < y)
        self.ny, self.checks = ny, {1: grade(self, ny, 1), -1: grade(self, ny, -1)}

    def read(self, i, side):
        """Изпълнените проверки за сигнал на свещ i."""
        return [k for k in CHECKS if self.checks[side][k][i]]

    def slots(self, i, side):
        return SLOTS[len(self.read(i, side))]


class Stock(Market):
    """Акция: само редовната сесия 9:30-16:00."""
    def __init__(self, name, a):
        ny = hours(a[:, 0].astype(int), NY)
        a = a[(ny >= 9.5) & (ny < 16)]
        self.name, self.max_cost, self.hold = name, 0.5, RULE["stock"]["hold"]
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
