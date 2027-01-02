"""Скалпер: трета демо сметка. Без брокер и без реални пари.

    python -m swing.scalp_bot     -> една проверка, записва data/swing/scalp.json

Отделна е от суинг бота и от „Двоен връх“ и не пипа техните сметки. Свещите са 5-минутни (Yahoo Finance).
Търгува по rush.py: Nasdaq след отварянето на Ню Йорк и 20-те акции с най-необичаен обем за деня, общо 10-20 сделки на ден.
Трите стратегии от видеото (scalp.py) губят в теста (scalp_test.py) и не се търгуват.
Сигнал при затваряне на свещ, вход на отварянето на следващата, стоп и цел веднага, изход най-късно след 4 часа и до края на деня.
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

from . import rush
from .months import mark

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "swing")
PATH = os.path.join(DATA, "scalp.json")
START, LEV = 1000.0, 20.0                 # таванът в ЕС за големите индекси; важи за всички отворени сделки заедно
NEWS = 1800                               # само за теста на видеото: без вход 30 мин преди и след силна новина
RISK = {"index": 0.01, "stock": 0.001}    # част от баланса до стопа; сетъпите от видеото са с 1%
LIMITS = dict(pos=30, day=30, stop=0.03)  # при -3% за деня спира до утре
VIDEO = dict(pos=2, day=6, stop=0.03)     # ограниченията в теста на видеото
INDEX = {"NASDAQ": ("NQ=F", "Nasdaq 100")}
NAMES = {"GOLD": "Злато", "EURUSD": "EUR/USD", "GBPUSD": "GBP/USD", "SP500": "S&P 500", **{k: v[1] for k, v in INDEX.items()}}
CUR = {"GOLD": ("USD",), "NASDAQ": ("USD",), "EURUSD": ("USD", "EUR"), "GBPUSD": ("USD", "GBP")}
LAG = 900                                 # Yahoo дава последните минути със закъснение 10-15 минути; свещ се ползва чак след него
UNIVERSE = os.path.join(DATA, "universe.json")


def iso(t):
    return pd.Timestamp(int(t), unit="s", tz="UTC").isoformat()


def new_state(now):
    return dict(started=iso(now), start=START, balance=START, positions=[], trades=[], signals=[], seen={}, watch=[], play=None, errors=[])


def red(events):
    """{валута: сортирани часове на силните новини}"""
    out = {}
    for e in events:
        if e.get("impact") == "high":
            out.setdefault(e["cur"], set()).add(e["t"])
    return {k: np.array(sorted(v)) for k, v in out.items()}


def near_news(news, sym, t):
    for c in CUR.get(sym, ()):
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
        r = m.follow(j, p["side"], p["entry"], p["stop"], p["target"], m.hold)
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


def advance(s, M, sig, news=None, log=True, lim=LIMITS, risk=None, names=NAMES):
    """Води сметката през сигналите [(час на входа, пазар, i, посока, сетъп, стоп, цел)], подредени по време.
    При сетъпите на rush.py стопът и целта са разстояния от входа, при видеото са цени."""
    share = dict(RISK, **(risk or {}))
    def note(x, status):
        if log:
            s["signals"].insert(0, dict(t=iso(x[0]), sym=x[1], name=names.get(x[1], x[1]), side=x[3], setup=x[4], status=status))
            s["signals"] = s["signals"][:80]

    for x in sig:
        t, sym, i, side, setup, stop, target = x
        settle(s, M, t)
        m, j = M[sym], i + 1
        if not m.open[i]:
            continue
        e = float(m.o[j])
        if setup in rush.RULE:
            stop, target = e - side * stop, e + side * target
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
        elif sum(p["sym"] == sym for p in s["positions"]) >= m.slots(i, side):
            note(x, "пропуснат: вече има сделка на този пазар" if m.slots(i, side) else "пропуснат: слаба оценка на графиката")
        elif len(s["positions"]) >= lim["pos"]:
            note(x, f"пропуснат: вече има {lim['pos']} сделки")
        elif len(day) >= lim["day"]:
            note(x, f"пропуснат: вече {lim['day']} сделки днес")
        elif lost <= -lim["stop"] * (s["balance"] - lost):
            note(x, "пропуснат: -3% за деня, спира до утре")
        else:
            free = s["balance"] * LEV - sum(p["amount"] for p in s["positions"])
            if free < s["balance"] * 0.05:
                note(x, f"пропуснат: позициите вече са {LEV:.0f} пъти сметката")
                continue
            amount = min(s["balance"] * share.get(setup, share.get("video", 0.01)) * e / (risk + m.cost), free)
            s["positions"].append(dict(sym=sym, name=names.get(sym, sym), side=side, setup=setup, t=int(m.t[j]), entry_t=iso(m.t[j]), entry=e, stop=stop,
                                       target=target, amount=round(amount, 2), risk=round(amount * (risk + m.cost) / e, 2), pnl=0.0, price=e,
                                       **(dict(read=m.read(i, side)) if setup == "index" else {})))
            note(x, "влезе")


def watch(sym, m):
    """Колко далеч е цената от EMA(24), в ATR. Над 3 след отварянето е сигнал."""
    z = (m.c - rush.ema(m.c, 24)) / m.a
    return dict(sym=sym, name=NAMES[sym], price=float(m.c[-1]), t=iso(m.t[-1] + 300), z=round(float(z[-1]), 2), need=rush.RULE["index"]["k"], open=bool(m.open[-1]),
                side=1 if z[-1] > 0 else -1, read=m.read(-1, 1 if z[-1] > 0 else -1))


class Yahoo5:
    def many(self, syms, period):
        """{символ: таблица [t, o, h, l, c, v]}"""
        import yfinance as yf
        from .market import _tidy
        out = {}
        for i in range(0, len(syms), 100):
            part = list(syms[i:i + 100])
            x = yf.download(part, period=period, interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
            for y in part:
                try:
                    d = _tidy(x[y] if isinstance(x.columns, pd.MultiIndex) else x)
                except KeyError:
                    continue
                if len(d):
                    d = d.tz_convert("UTC")
                    t = (d.index - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)
                    out[y] = np.c_[np.asarray(t, float), d[["open", "high", "low", "close", "volume"]].values.astype(float)]
        return out


def new_signals(s, sym, m, sig):
    """Сигналите, чиято свещ за вход е нова от последната проверка. Първата проверка само запомня докъде е стигнала."""
    last, seen = int(m.t[-1]), s["seen"].get(sym)
    for i, side, setup, a, b in sig if seen is not None else ():
        if i + 1 < len(m.t) and m.t[i + 1] > seen:
            yield int(m.t[i + 1]), sym, i, side, setup, a, b
    s["seen"][sym] = last


def step(s, feed, now, universe=(), index=INDEX):
    M, sig, s["errors"] = {}, [], []
    cut = lambda a: a[(a[:, 0] + 300 <= now - LAG) & (a[:, 0] % 300 == 0)]
    got = feed.many([v[0] for v in index.values()], "1mo")
    for sym, (y, _) in index.items():
        a = cut(got[y]) if y in got else np.empty((0, 6))
        if len(a) < 500:
            s["errors"].append(f"{sym}: малко данни ({len(a)} свещи)")
            continue
        M[sym] = rush.Index(sym, a)
        sig += new_signals(s, sym, M[sym], rush.signals(M[sym], "index"))

    # акции: веднъж на ден, щом първите 5 минути са в данните, се избират 20-те с най-необичаен обем
    held = [p["sym"] for p in s["positions"] if p["setup"] == "stock"]
    ny = pd.Timestamp(now - LAG, unit="s", tz="UTC").tz_convert(rush.NY)
    today, clock = ny.strftime("%Y-%m-%d"), ny.hour + ny.minute / 60
    play = s.get("play") or {}
    if universe and ny.weekday() < 5 and 9 + 35 / 60 <= clock < 16 and play.get("day") != today:
        S = {y: rush.Stock(y, cut(a)) for y, a in feed.many(list(universe), "1mo").items()}
        L = rush.in_play(S).get(today, [])
        if len(L) >= 5 or clock > 10.5:                       # ако данните още ги няма, опитва пак след 5 минути
            s["play"] = play = dict(day=today, list=[dict(sym=y, rv=float(v)) for y, v in L])
            s["seen"] = {k: v for k, v in s["seen"].items() if k in index or k in held}
            for y, _ in L:
                s["seen"].setdefault(y, int(ny.normalize().timestamp()))
    names = [x["sym"] for x in play.get("list", [])] if play.get("day") == today and clock < 16.5 else []
    want = sorted(set(names) | set(held))
    if want:
        got = feed.many(want, "10d")
        for y in want:
            m = rush.Stock(y, cut(got[y])) if y in got else None
            if m is None or len(m.t) < 210:
                s["errors"].append(f"{y}: няма данни")
                continue
            M[y] = m
            if y in names:
                sig += new_signals(s, y, m, rush.signals(m, "stock", {today}))
    advance(s, M, sorted(sig, key=lambda x: (x[0], x[1])))
    settle(s, M)
    if M:
        s["watch"] = [watch(k, M[k]) for k in index if k in M]
        s["updated"] = iso(now)
    s["equity"] = round(s["balance"] + sum(p["pnl"] for p in s["positions"]), 2)
    mark(s, iso(now))
    s["today"] = sum(p["entry_t"][:10] == iso(now)[:10] for p in s["trades"] + s["positions"])
    s["trades"] = s["trades"][-600:]
    return M


def read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def main():
    from .market import clean
    s = read(PATH, None) or new_state(time.time())
    M = step(s, Yahoo5(), time.time(), read(UNIVERSE, []))
    if not M:
        print("няма данни:", s["errors"])
        return 1
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(clean(s), f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(PATH + ".tmp", PATH)
    print(f"скалпер {s['updated']}: баланс {s['balance']}, отворени {len(s['positions'])}, приключени {len(s['trades'])}, пазари {len(M)}, "
          f"в игра {len((s.get('play') or {}).get('list', []))}, грешки {s['errors'][:5]}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
