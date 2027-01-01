"""Печелят ли сделки през няколко секунди? Тест с истински тикове (bid и ask). Пише data/swing/tick_test.json.

    python -m swing.tick_test DIR      DIR: ticks_*.npz от клона scalp-data (data/ticks). Иска и numba.

Купува се на ask, продава се на bid, входът е 1 секунда след сигнала. 29 дни от 06.2026 до 12.2026, 7:00-20:00 UTC.
Правила: следване и гонене на движението за 2-60 секунди, пробив на върха/дъното за 30-300 секунди и случаен вход.
"""
from __future__ import annotations

import glob
import json
import os
import sys

import numba as nb
import numpy as np
import pandas as pd

from .scalp_bot import DATA

SYMS = {"NASDAQ": "USATECHIDXUSD", "GOLD": "XAUUSD", "EURUSD": "EURUSD"}
EXITS = ((3, 3, 10), (6, 6, 30), (6, 12, 60), (10, 10, 120), (15, 30, 300))      # стоп и цел в σ за 1 секунда, най-много секунди


def load(d, sym):
    L = [np.load(p) for p in sorted(glob.glob(os.path.join(d, f"ticks_{sym}_*.npz")))]
    ms, b, a = (np.concatenate([x[k] for x in L]) for k in ("ms", "bid", "ask"))
    o = np.argsort(ms, kind="stable")
    s, b, a = ms[o] // 1000, b[o], a[o]
    last = np.flatnonzero(np.r_[s[1:] != s[:-1], True])
    S, t = s[last], np.arange(s[0], s[-1] + 1)
    k = np.searchsorted(S, t, "right") - 1
    ok = t - S[k] < 30
    return t[ok], b[last][k][ok], a[last][k][ok]


@nb.njit
def sim(t, b, a, sig, sd, sl, tp, hold):
    out, m, i = np.empty((len(t) // 2 + 1, 3)), 0, 0
    while i < len(t) - hold - 3:
        s = sig[i]
        if s == 0 or t[i + 1 + hold] - t[i] != 1 + hold or not sd[i] > 0:
            i += 1
            continue
        j = i + 1
        e, d = (a[j] if s > 0 else b[j]), sd[i] * sl
        k = j + 1
        while True:
            x = b[k] if s > 0 else a[k]
            if s * (x - e) <= -d or s * (x - e) >= sd[i] * tp or k - j >= hold:
                break
            k += 1
        out[m, 0], out[m, 1], out[m, 2] = t[j], s * (x - e) / d, d / e
        m, i = m + 1, k + 1
    return out[:m]


def rules(t, b, a):
    m = (a + b) / 2
    r = np.r_[0, np.diff(m)]
    r[np.r_[True, np.diff(t) != 1]] = 0
    vol, F = np.sqrt(pd.Series(r * r).ewm(span=300).mean().values), {}
    for w in (2, 5, 10, 30, 60):
        same = np.r_[np.zeros(w, bool), t[w:] - t[:-w] == w]
        z = np.where(same, (m - np.r_[m[:w], m[:-w]]) / (vol * np.sqrt(w) + 1e-12), 0)
        for k in (1, 2, 3):
            F[f"follow {w} {k}"] = (z > k).astype(np.int8) - (z < -k).astype(np.int8)
            F[f"fade {w} {k}"] = -F[f"follow {w} {k}"]
    for w in (30, 120, 300):
        x = pd.Series(m).rolling(w)
        F[f"break {w}"] = (m > x.max().shift(1).values).astype(np.int8) - (m < x.min().shift(1).values).astype(np.int8)
        F[f"fade break {w}"] = -F[f"break {w}"]
    F["random"] = (np.random.default_rng(0).integers(0, 2, len(m)) * 2 - 1).astype(np.int8)
    return F, vol


def main(d):
    tried = plus = 0
    fast = {}
    for name, sym in SYMS.items():
        t, b, a = load(d, sym)
        F, vol = rules(t, b, a)
        for k, x in F.items():
            for sl, tp, hold in EXITS:
                o = sim(t, b, a, x, vol, float(sl), float(tp), hold)
                if len(o) < 300:
                    continue
                tried += 1
                plus += bool(o[:, 1].mean() > 0)
                every = len(t) / len(o)
                if every <= 45 and (name not in fast or o[:, 1].mean() > fast[name]["R"]):
                    day = o[:, 0] // 86400
                    eq = [1000 * np.cumprod(1 + 0.01 * o[day == q, 1]) for q in np.unique(day)]
                    hour = [e[o[day == q, 0] < o[day == q, 0][0] + 3600][-1] for q, e in zip(np.unique(day), eq)]
                    fast[name] = dict(rule=k, every=round(every), win=round(float((o[:, 1] > 0).mean()), 3), R=round(float(o[:, 1].mean()), 3), hour=round(float(np.median(hour))),
                                      day=round(float(np.median([e[-1] for e in eq]))), lev=round(float(0.01 / np.median(o[:, 2]))))
    out = dict(tried=tried, plus=plus, fast=fast)
    with open(os.path.join(DATA, "tick_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1]), ensure_ascii=False, indent=1))
