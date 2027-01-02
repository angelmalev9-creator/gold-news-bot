"""Тест на правила от свободно достъпни книги за трейдинг. Пише data/swing/books_test.json.

    python -m swing.books_test SCALP M5FX FX        (SCALP и M5FX като при carmine_test.py; FX: data/fx от същия клон като M5FX)

noise, orb  двете стратегии от books.py, Nasdaq, 5-мин свещи. orb е с 0,5% риск (в книжката е 1%).
turtle      „The Original Turtle Trading Rules“ (Curtis Faith, originalturtles.org), система 1 и 2 точно по текста: N = ATR(20), единица = 1% от сметката за 1 N,
            добавяне на всеки 1/2 N до 4 единици, стоп 2 N, най-много 6 единици в свързани пазари и 12 в една посока, -20% размер при всеки -10%.
limit       сегашният скалпер с таван 10 сделки наведнъж (до 02.01.2027) и с таван 6, по правилото на Костенурките. S&P 500 и DAX не са ползвани при избора на правилата му.
all         скалперът заедно с noise и orb в една сметка.
Правила от „Reminiscences of a Stock Operator“ (Lefèvre, Gutenberg 60979) и от Костенурките, пробвани върху скалпера и отхвърлени, защото не помагат и в трите периода:
добавяне само към печеливша сделка (+1/4, +1/2, +1 ATR), местене на всички стопове, първа сделка с 1/5 размер, изход, ако не тръгне до 15-60 мин, само по посоката на
тренда от 10 до 200 дни, -20% размер при всеки -10%.
"""
from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np
import pandas as pd

from . import books, rush, scalp_bot as B
from .carmine_test import account
from .scalp_test import COST, SESSION, hours, leave, read

PERIODS = {"2019–2020": ("2019-01-01", "2020-12-01", 1.5), "2021–2023": ("2020-12-01", "2023-12-01", 2.0), "2024–2026": ("2023-12-01", "2027-01-01", 2.0)}
FILES = {"NASDAQ": ("USATECHIDXUSD", "NAS100"), "SP500": ("USA500IDXUSD", "SPX500"), "DAX": ("DEUIDXEUR", "GER40")}
COST.setdefault("DAX", 2.5)
SESSION.setdefault("DAX", ("Europe/Berlin", 9, 15))
OLD, NEW = (0, 0, 0, 0, 3, 6, 10), (0, 0, 0, 0, 2, 4, 6)
SPREAD = dict(EURUSD=0.8, GBPUSD=1.0, AUDUSD=1.2, USDCAD=1.2, USDJPY=1.0, NAS100=1.0, SPX500=1.0, GER40=1.0, XAUUSD=2.0, XAGUSD=8.0)      # 0,01% от цената
ts = lambda x: pd.Timestamp(x).timestamp()


def candles(a, b):
    x = pd.concat([pd.read_csv(f)[list("tohlcv")] for f in sorted(glob.glob(os.path.join(b, "*.csv.gz")))] + [pd.DataFrame(read(a)[:, :5], columns=list("tohlc"))])
    return x.drop_duplicates("t").sort_values("t").values.astype(float)


def index(name, a):
    m = rush.Index(name, a)
    if name != "NASDAQ":                                      # същите часове като при Nasdaq, за DAX спрямо отварянето във Франкфурт
        ny = hours(m.t + 300, "Europe/Berlin") + 0.5 if name == "DAX" else m.ny
        m.ny, m.open, m.checks = ny, (ny >= 9.5) & (ny < 15), {1: rush.grade(m, ny, 1), -1: rush.grade(m, ny, -1)}
    return m


def real(m, slots, a, b, cost):
    """Сметката на скалпера при дадения таван, водена от самия бот (scalp_bot.advance)."""
    old, rush.SLOTS, m.cost = rush.SLOTS, slots, cost
    s = B.new_state(int(ts(a)))
    ev = [(int(m.t[i + 1]), m.name, i, *x) for i, *x in rush.signals(m, "index") if i + 1 < len(m.t) and ts(a) <= m.t[i + 1] < ts(b)]
    B.advance(s, {m.name: m}, ev, log=False)
    B.settle(s, {m.name: m})
    rush.SLOTS = old
    v = B.START + np.r_[0, np.cumsum([x["pnl"] for x in s["trades"]])]
    return dict(end=s["balance"], n=len(s["trades"]), dd=round(float((v / np.maximum.accumulate(v) - 1).min()), 3))


def scalper(m, slots, cost):
    """Същите сделки като таблица, за общата сметка с noise и orb."""
    out, busy = [], []
    for i, side, _, a, b in rush.signals(m, "index"):
        j = i + 1
        busy = [k for k in busy if k > i]
        if len(busy) >= slots[len(m.read(i, side))] or j >= len(m.t) or m.t[j] - m.t[i] > 900 or cost / a > m.max_cost:
            continue
        e = float(m.o[j])
        x = m.follow(j, side, e, e - side * a, e + side * b, m.hold)
        if x:
            busy.append(x["k"])
            out.append((m.t[j], m.t[x["k"]] + 300, (side * (x["exit"] - e) - cost) / (a + cost), (a + cost) / e))
    return pd.DataFrame(out, columns="t x R risk".split())


def papers(m, book, cost, kind):
    """Сделките на noise или orb. Размерът е записан така, че при 1% риск сметката да даде размера от правилата."""
    out = []
    for i, side, name, a, b in book.signals():
        if name != kind:
            continue
        j = i + 1
        e = float(m.o[j])
        if kind == "orb":
            x = leave(m.o, m.h, m.l, m.c, book.last, j, side, e - side * a, e + side * b, 78)
            if not x or cost / a > m.max_cost:
                continue
            k, y, risk = x[0], x[1], 2 * (a + cost) / e                                     # 0,5% до стопа
        else:
            x = book.leave(j, side)
            if not x:
                continue
            k, y, risk = x["k"], x["exit"], 0.01 / b                                       # b пъти сметката
        out.append((m.t[j], m.t[k] + 300, (side * (y - e) - cost) / e / risk, risk))
    return pd.DataFrame(out, columns="t x R risk".split())


def daily(folder):
    d = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(os.path.join(folder, "*.csv.gz")))]).rename(columns=dict(bo="o", bh="h", bl="l", bc="c"))
    day = (pd.to_datetime(d.t, unit="s", utc=True).dt.tz_convert(rush.NY) + pd.Timedelta(hours=7)).dt.strftime("%Y-%m-%d")
    g = d.groupby(day)
    x = pd.DataFrame(dict(o=g.o.first(), h=g.h.max(), l=g.l.min(), c=g.c.last(), n=g.size()))
    return x[(pd.to_datetime(x.index).dayofweek < 5) & (x.n >= x.n.median() / 2)]


def turtle(D, system, unit=0.01, limits=(4, 6, 12), swap=0.00005):
    """Сметката по дни. Система 1: пробив на 20 дни, изход на 10, пропуска след печеливш пробив и тогава чака 55. Система 2: пробив на 55, изход на 20."""
    group = lambda s: "index" if s in ("NAS100", "SPX500", "GER40") else "metal" if s[0] == "X" else s
    R = {}
    for s, x in D.items():
        pc = x.c.shift(1)
        tr = np.maximum(x.h - x.l, np.maximum((x.h - pc).abs(), (x.l - pc).abs()))
        x = x.assign(N=tr.ewm(alpha=1 / 20, adjust=False, min_periods=20).mean().shift(1),
                     **{f"H{n}": x.h.rolling(n).max().shift(1) for n in (10, 20, 55)}, **{f"L{n}": x.l.rolling(n).min().shift(1) for n in (10, 20, 55)})
        R[s] = dict(zip(x.index, x.itertuples(index=False)))
    cash, pos, won, test, eq, year, base = B.START, {}, {}, {}, [], None, B.START
    worth = lambda: cash + sum(q * p["side"] * (p["c"] - e) for p in pos.values() for e, q in p["u"])
    for d in sorted(set().union(*R.values())):
        now = worth()
        if d[:4] != year:
            year, base = d[:4], now
        size = base * 0.8 ** int(max(0, 1 - now / base) / 0.1 + 1e-9)
        for s in D:
            r = R[s].get(d)
            if r is None or not r.N > 0 or not r.H55 > 0:
                continue
            at = lambda side, lv: r.o if side * (r.o - lv) > 0 else lv             # при скок отваря на цената на отваряне
            if s in test:                                                         # последният пробив на 20 дни, дори да не е изтъргуван
                side, e, N = test[s]
                if side * ((r.l if side > 0 else r.h) - e + side * 2 * N) <= 0:
                    won[s] = False
                    test.pop(s)
                elif r.l <= r.L10 if side > 0 else r.h >= r.H10:
                    won[s] = side * ((r.L10 if side > 0 else r.H10) - e) > 0
                    test.pop(s)
            p = pos.get(s)
            if p:
                side = p["side"]
                out = (r.L10 if system == 1 else r.L20) if side > 0 else (r.H10 if system == 1 else r.H20)
                lv = max(out, p["stop"]) if side > 0 else min(out, p["stop"])
                if side * ((r.l if side > 0 else r.h) - lv) <= 0:
                    x = r.o if side * (r.o - lv) < 0 else lv
                    cash += sum(q * (side * (x - e) - SPREAD[s] * 1e-4 * x) for e, q in p["u"])
                    pos.pop(s)
                    p = None
                else:
                    cash -= sum(q for _, q in p["u"]) * r.c * swap
                    p["c"] = r.c

            def add(side, x):
                same = [(k, v) for k, v in pos.items() if v["side"] == side]
                if sum(len(v["u"]) for _, v in same) >= limits[2] or sum(len(v["u"]) for k, v in same if group(k) == group(s)) >= limits[1]:
                    return False
                v = pos.setdefault(s, dict(side=side, u=[], N=r.N))
                v["u"].append((x, size * unit / r.N))
                v.update(stop=x - side * 2 * v["N"], c=r.c)
                return True
            if p:
                while len(p["u"]) < limits[0]:
                    lv = p["u"][-1][0] + p["side"] * 0.5 * p["N"]
                    if p["side"] * ((r.h if p["side"] > 0 else r.l) - lv) < 0 or not add(p["side"], at(p["side"], lv)):
                        break
                continue
            for side in (1, -1) if s not in pos else ():
                near, far, x = (r.H20, r.H55, r.h) if side > 0 else (r.L20, r.L55, r.l)
                go, lv = False, near
                if system == 1 and side * (x - near) > 0 and s not in test:
                    test[s], go = (side, near, r.N), not won.get(s)
                if not go and side * (x - far) > 0:
                    go, lv = True, far
                if go:
                    add(side, at(side, lv))
                    break
        eq.append(worth())
    v = np.array(eq)
    return dict(end=round(float(v[-1]), 2), dd=round(float((v / np.maximum.accumulate(v) - 1).min()), 3))


def main(scalp, m5fx, fx):
    M = {k: index(k, candles(os.path.join(scalp, a + ".csv.gz"), os.path.join(m5fx, b))) for k, (a, b) in FILES.items()}
    m = M["NASDAQ"]
    book = books.Book(m, candles(*[os.path.join(x, y) for x, y in zip((scalp, m5fx), (FILES["NASDAQ"][0] + ".csv.gz", "NAS100"))])[:, 5])
    out = dict(limit={k: {} for k in M}, noise={}, orb={}, all={})
    for p, (a, b, cost) in PERIODS.items():
        S = scalper(m, OLD, cost)
        N, O = (papers(m, book, cost, k) for k in ("noise", "orb"))
        out["noise"][p], out["orb"][p] = account(N, a, b), account(O, a, b)
        out["all"][p] = dict(scalper=account(S, a, b), together=account(pd.concat([S, N, O]), a, b))
        for k, x in M.items():
            c = cost if k == "NASDAQ" else COST[k]
            out["limit"][k][p] = dict(old=real(x, OLD, a, b, c), new=real(x, NEW, a, b, c))
    D = {s: daily(os.path.join(fx if os.path.isdir(os.path.join(fx, s)) else m5fx, s)) for s in SPREAD}
    out["turtle"] = {str(k): turtle(D, k) for k in (1, 2)}
    with open(os.path.join(B.DATA, "books_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    for k, v in main(*sys.argv[1:4]).items():
        for p, x in v.items():
            print(k, p, json.dumps(x, ensure_ascii=False))
