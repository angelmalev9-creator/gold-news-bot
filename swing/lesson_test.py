"""Тест на техниките от урока върху часови данни 2016-2026:  python -m swing.lesson_test

Без настройка по печалба: праговете са сверени само с примера на автора (USD/JPY, 27.02.2026, вход 156.07).
Разходи: измерен спред, приплъзване и нощна лихва, както в swing/backtest.py. Стопът се брои пръв.
Контрола: същите сделки (посока, стоп и цел като разстояние), но отворени в случаен момент.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

from fx_engine import config as C
from fx_engine.data import load_h1, load_macro, resample, session_day
from .lesson import signals

SPLIT = pd.Timestamp("2022-01-01", tz="UTC")
NAMES = ("канал", "поглъщане", "двоен връх/дъно", "двоен връх/дъно, агресивен")
RATE = {"USD": "rate3m_USD", "EUR": "rate3m_EUR", "GBP": "rate3m_GBP", "JPY": "rate3m_JPY", "AUD": "rate3m_AUD", "CAD": "rate3m_CAD"}


class Market:
    def __init__(self, sym, tf):
        self.sym, self.tf = sym, tf
        h = load_h1(sym)
        self.h, self.t = h, h.index
        self.o, self.hi, self.lo, self.c, self.sp = (h[k].values for k in ("open", "high", "low", "close", "spread"))
        self.d = h if tf == "H1" else resample(h, tf)
        self.day = pd.factorize(session_day(h.index))[0]
        m, I = load_macro(), C.SYMBOLS[sym]
        rq = m[RATE[I["quote"]]].reindex(self.t, method="ffill").values / 100 if RATE[I["quote"]] in m else np.zeros(len(self.t))
        rb = m[RATE[I["base"]]].reindex(self.t, method="ffill").values / 100 if RATE.get(I["base"]) in m else np.full(len(self.t), C.BASE_YIELD.get(I["base"], 0.0))
        self.carry = np.nan_to_num(rq - rb)
        self.ts = self.t.values.astype("datetime64[s]").astype(np.int64)

    def after(self, i):
        """Първата часова свещ след затварянето на свещ i от таймфрейма."""
        d = self.d.index
        return np.searchsorted(self.t, d[i + 1]) if i + 1 < len(d) else len(self.t)

    def trade(self, j, side, stop, target, max_ses, min_ses=0):
        o, h, l, c, sp, ex = self.o, self.hi, self.lo, self.c, self.sp, C.EXTRA[self.sym]
        entry = o[j] + (sp[j] + ex if side > 0 else -ex)
        risk = side * (entry - stop)
        if risk <= 0 or side * (target - entry) <= 0:
            return None
        end = min(len(o), j + 24 * 60)
        if max_ses:
            end = min(end, int(np.searchsorted(self.day, self.day[j] + max_ses)))
        ask = sp[j:end] if side < 0 else 0.0
        H, L, O = h[j:end] + ask, l[j:end] + ask, o[j:end] + ask
        bad, good = (L <= stop, H >= target) if side > 0 else (H >= stop, L <= target)
        if min_ses:                                             # целта важи чак след първата сесия
            good = good & (self.day[j:end] >= self.day[j] + min_ses)
        ib = int(bad.argmax()) if bad.any() else 10**9
        ig = int(good.argmax()) if good.any() else 10**9
        if ib == ig == 10**9:
            k, px = end - j - 1, c[end - 1] + (sp[end - 1] if side < 0 else 0.0)
        elif ib <= ig:
            k = ib
            px = O[k] if k and side * (O[k] - stop) < 0 else stop
        else:
            k = ig
            px = O[k] if k and side * (O[k] - target) > 0 else target
        px -= side * ex
        yrs = (self.ts[j + k] - self.ts[j]) / 31557600
        cost = entry * (side * self.carry[j] + C.SWAP_MARKUP[self.sym]) * yrs
        return (side * (px - entry) - cost) / risk, j + k, side * (target - entry) / risk


def run(m, sig, max_ses=None, min_ses=0):
    rows, busy = [], {}
    for i, side, name, stop, target in sig:
        if target is None:
            continue
        j = m.after(i)
        if j >= len(m.t) - 2 or busy.get(name, -1) >= j:
            continue
        r = m.trade(j, side, stop, target, max_ses, min_ses)
        if r is None:
            continue
        busy[name] = r[1]
        rows.append((m.sym, m.tf, name, m.t[j], side, r[0], r[2], r[1] - j, side * (m.o[j] - stop), side * (target - m.o[j])))
    return pd.DataFrame(rows, columns=["sym", "tf", "name", "t", "side", "R", "rr", "hours", "sd", "td"])


def control(m, tr, max_ses, rng, times=20, min_ses=0):
    """Средно R на същите сделки в случаен момент от същата година."""
    yr = m.t.year.values
    pool = {y: np.flatnonzero(yr == y) for y in np.unique(yr)}
    out = np.full((len(tr), times), np.nan)
    for a, r in enumerate(tr.itertuples()):
        pj = pool[r.t.year]
        for b in range(times):
            j = int(pj[rng.integers(0, len(pj) - 50)])
            x = m.trade(j, r.side, m.o[j] - r.side * r.sd * m.o[j] / m.c[m.t.get_loc(r.t)], m.o[j] + r.side * r.td * m.o[j] / m.c[m.t.get_loc(r.t)], max_ses, min_ses)
            if x:
                out[a, b] = x[0]
    return out


def st(x):
    R = x.R.values
    if len(R) < 2:
        return dict(n=len(R))
    w = pd.Series(R).groupby(x.t.dt.strftime("%G-%V").values).sum()                # грешка по седмици: пазарите се движат заедно
    k = pd.Series(R).groupby(x.t.dt.strftime("%G-%V").values).size()
    mean = R.mean()
    se = np.sqrt(((w - mean * k) ** 2).sum()) / len(R)
    return dict(n=len(R), win=round(float((R > 0).mean()), 3), need=round(float((1 / (1 + x.rr)).mean()), 3), rr=round(float(x.rr.median()), 2),
                R=round(float(mean), 4), t=round(float(mean / se), 2), hours=float(x.hours.median()))


def main(tfs=("H1", "H4"), syms=tuple(C.SYMBOLS)):
    rng, all_, ctl = np.random.default_rng(5), [], []
    for tf in tfs:
        for s in syms:
            m = Market(s, tf)
            sig = signals(*[m.d[k].values for k in ("open", "high", "low", "close")])
            for cap in (None, 4):
                tr = run(m, sig, cap)
                tr["cap"] = cap or 0
                tr["ctl"] = np.nanmean(control(m, tr, cap, rng, 10), axis=1) if len(tr) else []
                all_.append(tr)
            print(s, tf, len(sig), file=sys.stderr)
    return pd.concat(all_, ignore_index=True)


if __name__ == "__main__":
    a = main()
    a.to_pickle("/tmp/lesson.pkl")
    for cap in (0, 4):
        x = a[a.cap == cap]
        print("\n=== ", "както в урока" if not cap else "до 4 сесии")
        for tf in ("H1", "H4"):
            for nm in NAMES:
                y = x[(x.tf == tf) & (x["name"] == nm)]
                e = y.t < SPLIT
                print(f"{tf} {nm:28s}", "всички", st(y), "| случайно", round(y.ctl.mean(), 4), "| до 2021", st(y[e]).get("R"), "| от 2022", st(y[~e]).get("R"), "t", st(y[~e]).get("t"))
