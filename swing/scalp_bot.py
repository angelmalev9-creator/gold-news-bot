"""Скалпер: трета демо сметка, по стратегиите от видеото (swing/scalp.py). Без брокер и без реални пари.

    python -m swing.scalp_bot     -> една проверка, записва data/swing/scalp.json

Отделна е от суинг бота и от „Двоен връх“ и не пипа техните сметки. Свещите са 5-минутни (Yahoo Finance).
Сигнал при затваряне на свещ, вход на отварянето на следващата, стоп и цел веднага, изход най-късно след 4 часа и преди нощта.
Цените идват от свещите, затова закъсняла проверка не променя резултата в демото. С истински пари закъснението би го променило.
Една и съща функция (advance) води живата сметка и сметката в теста.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback

import numpy as np
import pandas as pd

from .scalp import NAMES, Q, higher, levels, signals, structure
from .scalp_test import FILES, Market

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "swing")
PATH = os.path.join(DATA, "scalp.json")
START, RISK, LEV = 1000.0, 0.01, 10.0     # риск до 1% от баланса; позицията е до 10 пъти сметката
MAX_POS, MAX_DAY, DAY_STOP = 2, 6, 0.03   # до 2 отворени, до 6 на ден, при -3% за деня спира до утре
NEWS = 1800                               # без вход 30 мин преди и след силна новина
SETUPS = tuple(NAMES)
MARKETS = {"GOLD": ("GC=F", "Злато", "future"), "NASDAQ": ("NQ=F", "Nasdaq 100", "future"),
           "EURUSD": ("EURUSD=X", "EUR/USD", "fx"), "GBPUSD": ("GBPUSD=X", "GBP/USD", "fx")}
CUR = {"GOLD": ("USD",), "NASDAQ": ("USD",), "EURUSD": ("USD", "EUR"), "GBPUSD": ("USD", "GBP")}
LAG = {"future": 900, "fx": 120}          # Yahoo дава фючърсите със закъснение 10-15 минути; свещ се ползва чак след него


def iso(t):
    return pd.Timestamp(int(t), unit="s", tz="UTC").isoformat()


def new_state(now):
    return dict(started=iso(now), start=START, balance=START, positions=[], trades=[], signals=[], seen={}, watch=[], errors=[])


def red(events):
    """{валута: сортирани часове на силните новини}"""
    out = {}
    for e in events:
        if e.get("impact") == "high":
            out.setdefault(e["cur"], set()).add(e["t"])
    return {k: np.array(sorted(v)) for k, v in out.items()}


def near_news(news, sym, t):
    for c in CUR[sym]:
        a = news.get(c)
        if a is not None and len(a):
            i = np.searchsorted(a, t)
            if (i < len(a) and a[i] - t <= NEWS) or (i and t - a[i - 1] <= NEWS):
                return True
    return False


def settle(s, M, until=None):
    """Затваря сделките, стигнали стоп, цел или време преди until (unix), по реда на изходите."""
    done, keep = [], []
    for p in s["positions"]:
        m = M.get(p["sym"])
        j = int(np.searchsorted(m.t, p["t"])) if m else 0
        if not m or j >= len(m.t) or m.t[j] != p["t"]:
            keep.append(p)
            continue
        r = m.follow(j, p["side"], p["entry"], p["stop"], p["target"])
        if r and (until is None or m.t[r["k"]] < until):
            done.append((int(m.t[r["k"]]) + 300, p, r))
            continue
        price = float(m.c[-1])
        p.update(price=price, pnl=round(p["amount"] * (p["side"] * (price - p["entry"]) - m.cost) / p["entry"], 2))
        keep.append(p)
    s["positions"] = keep
    for t, p, r in sorted(done, key=lambda x: x[0]):
        pnl = p["amount"] * (p["side"] * (r["exit"] - p["entry"]) - M[p["sym"]].cost) / p["entry"]
        p.update(exit=r["exit"], exit_t=iso(t), why=r["why"], pnl=round(pnl, 2), R=round(pnl / p["risk"], 3), price=r["exit"])
        s["balance"] = round(s["balance"] + pnl, 2)
        s["trades"].append(p)


def advance(s, M, sig, news=None, log=True):
    """Води сметката през сигналите [(час на входа, пазар, i, посока, сетъп, стоп, цел)], подредени по време."""
    def note(x, status):
        if log:
            s["signals"].insert(0, dict(t=iso(x[0]), sym=x[1], name=MARKETS[x[1]][1], side=x[3], setup=x[4], status=status))
            s["signals"] = s["signals"][:60]

    for x in sig:
        t, sym, i, side, setup, stop, target = x
        settle(s, M, t)
        m, j = M[sym], i + 1
        if not m.open[i]:
            continue
        e = float(m.o[j])
        risk, gain = side * (e - stop), side * (target - e)
        today = iso(t)[:10]
        day = [p for p in s["trades"] + s["positions"] if p["entry_t"][:10] == today]
        lost = sum(p["pnl"] for p in s["trades"] if p["exit_t"][:10] == today)
        if m.t[j] - m.t[i] > 900 or risk <= 0 or gain <= 0:
            note(x, "пропуснат: цената отвори отвъд стопа или целта")
        elif m.cost / risk > m.max_cost:
            note(x, "пропуснат: стопът е твърде близо спрямо спреда")
        elif near_news(news or {}, sym, t):
            note(x, "пропуснат: силна новина до 30 минути")
        elif any(p["sym"] == sym for p in s["positions"]):
            note(x, "пропуснат: вече има сделка на този пазар")
        elif len(s["positions"]) >= MAX_POS:
            note(x, f"пропуснат: вече има {MAX_POS} сделки")
        elif len(day) >= MAX_DAY:
            note(x, f"пропуснат: вече {MAX_DAY} сделки днес")
        elif lost <= -DAY_STOP * (s["balance"] - lost):
            note(x, "пропуснат: -3% за деня, спира до утре")
        else:
            amount = min(s["balance"] * RISK * e / (risk + m.cost), s["balance"] * LEV)
            s["positions"].append(dict(sym=sym, name=MARKETS[sym][1], side=side, setup=setup, t=int(m.t[j]), entry_t=iso(m.t[j]), entry=e, stop=stop,
                                       target=target, amount=round(amount, 2), risk=round(amount * (risk + m.cost) / e, 2), pnl=0.0, price=e))
            note(x, "влезе")


def watch(sym, m):
    """Какво вижда ботът сега на 30 мин: посока и най-близките неударени върхове и дъна."""
    _, _, h, l, c, known = higher(m.t, m.o, m.h, m.l, m.c)
    k = known[-1]
    h, l, c = h[:k], l[:k], c[:k]
    p = float(m.c[-1])
    up = [x[0] for x in levels(h, l, Q["k_htf"])[-1] if x[0] > p]
    dn = [-x[0] for x in levels(-l, -h, Q["k_htf"])[-1] if -x[0] < p]
    return dict(sym=sym, name=MARKETS[sym][1], price=p, t=iso(m.t[-1] + 300), trend=int(structure(h, l, c, Q["k_htf"])[-1]),
                near=int(structure(h, l, c, Q["k_dir"])[-1]), up=float(min(up)) if up else None, down=float(max(dn)) if dn else None,
                spark=[float(f"{v:.7g}") for v in c[-48:]], open=bool(m.open[-1]))


class Yahoo5:
    def bars(self, y):
        import yfinance as yf
        from .market import _tidy
        d = _tidy(yf.Ticker(y).history(period="60d", interval="5m", auto_adjust=False))
        if not len(d):
            raise ValueError("няма данни")
        d = d.tz_convert("UTC")
        t = (d.index - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)
        return np.c_[np.asarray(t, float), d[["open", "high", "low", "close"]].values]


def step(s, feed, now, events=(), setups=None):
    M, sig = {}, []
    s["errors"] = []
    for sym, (y, _, kind) in MARKETS.items():
        try:
            a = feed.bars(y)
            a = a[(a[:, 0] + 300 <= now - LAG[kind]) & (a[:, 0] % 300 == 0)]
            if len(a) < 1500:
                raise ValueError(f"малко данни ({len(a)} свещи)")
            M[sym] = m = Market(sym, a)
        except Exception as e:
            s["errors"].append(f"{sym}: {type(e).__name__}: {e}")
            continue
        # сигналът се обработва, когато вече я има и свещта за входа
        last, seen = int(m.t[-1]), s["seen"].get(sym)
        if seen is not None:
            for i, side, name, stop, target in signals(m.t, m.o, m.h, m.l, m.c, only=SETUPS if setups is None else setups):
                if i + 1 < len(m.t) and m.t[i + 1] > seen:
                    sig.append((int(m.t[i + 1]), sym, i, side, name, stop, target))
        s["seen"][sym] = last
    advance(s, M, sorted(sig, key=lambda x: (x[0], x[1], x[4])), red(events))
    settle(s, M)
    if M:
        s["watch"] = [watch(k, m) for k, m in M.items()]
        s["updated"] = iso(now)
    s["equity"] = round(s["balance"] + sum(p["pnl"] for p in s["positions"]), 2)
    return M


def main():
    from .market import clean
    try:
        with open(PATH, encoding="utf-8") as f:
            s = json.load(f)
    except FileNotFoundError:
        s = new_state(time.time())
    try:
        with open(os.path.join(ROOT, "data", "ff_calendar.json"), encoding="utf-8") as f:
            events = json.load(f)["events"]
    except Exception:
        events = []
    M = step(s, Yahoo5(), time.time(), events)
    if not M:
        print("няма данни:", s["errors"])
        return 1
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(clean(s), f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(PATH + ".tmp", PATH)
    print(f"скалпер {s['updated']}: баланс {s['balance']}, отворени {len(s['positions'])}, приключени {len(s['trades'])}, пазари {len(M)}, грешки {s['errors']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
