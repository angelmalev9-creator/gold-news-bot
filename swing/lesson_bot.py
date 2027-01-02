"""Втора демо сметка: само двоен връх / двойно дъно от урока, на 4-часови свещи. Без брокер и без реални пари.

    python -m swing.lesson_bot     -> една проверка, записва data/swing/lesson.json

Отделна е от суинг бота (swing/bot.py) и не пипа неговата сметка. Общи са само данните за дати на отчети.
Вход: на отварянето след 4-часова свещ, затворила през ключовата линия. Стоп и цел: от lesson.py.
Целта важи след първата сесия (сделка поне 1 ден), най-късният изход е краят на 4-тата сесия.
Риск до 1% от баланса, до 4 сделки, най-много 40% от сметката в една, без ливъридж.
"""
from __future__ import annotations

import json
import os
import sys
import traceback

import numpy as np
import pandas as pd

from .bot import COST, EARN_DAYS, FAR, MAX_ONE, MAX_POS, NIGHT, RISK, START
from .lesson import forming, signals
from .market import LAG, clean
from .months import mark
from .strategy import P, sessions, walk_exit
from .universe import FUTURES, STOCKS

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "swing")
PATH = os.path.join(DATA, "lesson.json")
NAME, NY = "двоен връх/дъно", "America/New_York"
SHORT_NIGHT = 0.00018          # нощна такса при продажба на акция (покупките са без такса, няма ливъридж)
HOUR = pd.Timedelta(hours=1)
COLS = ["open", "high", "low", "close", "volume"]


# ---- свещи
def four_hours(h, kind):
    """4-часови свещи от часови. last е началото на последната часова свещ вътре, end е кога свещта е затворена.
    Фючърси: блокове от 17:00 Ню Йорк. Акции: 9:30-13:30 и 13:30-16:00, както в повечето графики."""
    ny = h.index.tz_convert(NY).tz_localize(None)
    if kind == "future":
        start = (ny + pd.Timedelta(hours=7)).floor("4h") - pd.Timedelta(hours=7)
        end = start + pd.Timedelta(hours=4)
    else:
        day, first = ny.normalize(), ny - ny.normalize() < pd.Timedelta(hours=13, minutes=30)
        start = day + pd.to_timedelta(np.where(first, 9.5, 13.5), unit="h")
        end = day + pd.to_timedelta(np.where(first, 13.5, 16.0), unit="h")
    g = h[COLS].assign(last=h.index, end=pd.DatetimeIndex(end)).groupby(pd.DatetimeIndex(start).values)
    return g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                 volume=("volume", "sum"), last=("last", "last"), end=("end", "last"))


def prepare(h, kind, now):
    """(часови, 4-часови, сесия на всяка часова), само затворени свещи."""
    now = now - LAG
    h = h[h.index + HOUR <= now] if kind == "future" else h[h.index + pd.Timedelta(minutes=30) <= now]
    if kind == "stock":
        t = h.index.tz_convert(NY)
        m = t.hour * 60 + t.minute
        h = h[(m >= 570) & (m < 960)]                       # Yahoo добавя празна свещ в 16:00
        t = h.index.tz_convert(NY).tz_localize(None)
        ends = np.minimum(t + HOUR, t.normalize() + pd.Timedelta(hours=16))
        h = h[ends <= now.tz_convert(NY).tz_localize(None)]
        days = pd.DatetimeIndex(h.index.tz_convert(NY).tz_localize(None).normalize()).tz_localize("UTC")
    else:
        days = sessions(h.index)
    b = four_hours(h, kind)
    return h, b[b.end <= now.tz_convert(NY).tz_localize(None)], days


def find(b, tail=None):
    """Сигналите „двоен връх/дъно“ по затворените 4-часови свещи: [(номер на свещ, посока, стоп, цел)].
    tail: гледа само последните толкова свещи (правилата стигат най-много 480 назад)."""
    if tail and len(b) > tail:
        cut = len(b) - tail
        return [(i + cut, s, st, tp) for i, s, st, tp in find(b.iloc[cut:])]
    if len(b) < 210:
        return []
    a = [np.r_[b[k].values, b[k].values[-1]] for k in ("open", "high", "low", "close")]     # signals гледа до предпоследната
    return [(i, s, st, tp) for i, s, n, st, tp in signals(*a) if n == NAME and tp is not None and i < len(b)]


def leave(h, days, j, side, stop, target, closed):
    """Изходът на сделка, влязла на часова свещ j: (номер от j, цена, причина) или None, ако още тече."""
    dd = days[j:j + 24 * 12]
    x = h.iloc[j:j + 24 * 12]
    ses = dd.unique()
    tday = ses[P["min_days"]] if len(ses) > P["min_days"] else FAR
    lday = ses[P["max_days"] - 1] if len(ses) >= P["max_days"] else FAR
    return walk_exit(list(zip(x.open.values, x.high.values, x.low.values, x.close.values, np.zeros(len(x)))), dd, side, stop, target,
                     tday, lday, closed=closed)


def night(kind, side):
    return NIGHT["future"] if kind == "future" else SHORT_NIGHT if side < 0 else 0.0


def simulate(h, b, days, kind):
    """Всички минали сделки по същите правила, без ограничение от размера на сметката. За теста."""
    out, busy = [], -1
    for i, side, stop, target in find(b):
        j = h.index.searchsorted(b["last"].iloc[i], "right")
        if j >= len(h) or j <= busy:
            continue
        r = one(h, days, j, side, stop, target, kind)
        if r:
            busy = j + r["k"]
            out.append(dict(t=h.index[j], side=side, i=i, stop=stop, target=target, **r))
    return out


def one(h, days, j, side, stop, target, kind):
    c, op = COST[kind], float(h.open.iloc[j])
    entry = op * (1 + side * c)
    risk = side * (entry - stop)
    if risk <= 0 or side * (target - entry) <= 0:
        return None
    x = leave(h, days, j, side, stop, target, True)
    if not x:
        return None
    nights = (days[j + x[0]] - days[j]).days
    net = side * (x[1] * (1 - side * c) - entry) - entry * night(kind, side) * nights
    return dict(k=x[0], R=net / risk, why=x[2], rr=side * (target - entry) / risk, dist=side * (op - stop) / op, aim=side * (target - op) / op)


# ---- сметката
def new_state(now):
    return dict(started=now.isoformat(), start=START, balance=START, positions=[], pending=[], trades=[], signals=[], seen={}, stock_t=None,
                watch=[], errors=[])


def last_stock_bar(now):
    """Кога последно се е затворила 4-часова свещ на акциите (без празниците, там просто няма нова свещ)."""
    t = (now - LAG).tz_convert(NY).tz_localize(None)
    for d in range(6):
        day = t.normalize() - pd.Timedelta(days=d)
        for hh in (16.0, 13.5):
            e = day + pd.Timedelta(hours=hh)
            if day.weekday() < 5 and e <= t:
                return e.isoformat()
    return None


class LessonBot:
    def __init__(self, state, feed, now=None, info=None):
        self.s, self.feed, self.now, self.info = state, feed, now or pd.Timestamp.now(tz="UTC"), info or {}
        self.frames, self.full = {}, set()

    def name(self, sym):
        return FUTURES[sym][1] if sym in FUTURES else (self.info.get(sym) or {}).get("name") or sym

    def load(self, futures=FUTURES, stocks=STOCKS):
        self.s["errors"] = []
        for sym, (y, _) in futures.items():
            try:
                self._put(sym, "future", self.feed.futures(y), True)
            except Exception as e:
                self.s["errors"].append(f"{sym}: {type(e).__name__}: {e}")
        due = last_stock_bar(self.now)
        need = sorted({x["sym"] for x in self.s["positions"] + self.s["pending"]} - set(futures))
        full = bool(stocks) and due != self.s["stock_t"]
        ask = list(stocks) + [x for x in need if x not in stocks] if full else need
        if not ask:
            return
        H, good = self.feed.many(ask, "1y" if full else "60d", "60m"), 0
        for sym in ask:
            try:
                self._put(sym, "stock", H[sym], full)
                good += 1
            except Exception as e:
                self.s["errors"].append(f"{sym}: {type(e).__name__}: {e}")
        if full and good >= 0.8 * len(ask):                # при прекъсване опитва пак на следващата проверка
            self.s["stock_t"] = due

    def _put(self, sym, kind, h, full):
        if len(h) < 20:
            raise ValueError("няма данни")
        h = h.tz_convert("UTC")
        self.frames[sym] = (kind, *prepare(h, kind, self.now))
        if full:
            self.full.add(sym)

    def log(self, o, status):
        self.s["signals"].insert(0, dict(t=self.now.isoformat(), sym=o["sym"], name=o["name"], side=o["side"], setup="double", day=o["day"], status=status))
        self.s["signals"] = self.s["signals"][:60]

    def fill(self):
        keep = []
        for o in self.s["pending"]:
            fr = self.frames.get(o["sym"])
            j = fr[1].index.searchsorted(pd.Timestamp(o["last"]), "right") if fr else 0
            if not fr or j >= len(fr[1]):
                keep.append(o)
                continue
            kind, h = fr[0], fr[1]
            entry = float(h.open.iloc[j]) * (1 + o["side"] * COST[kind])
            dist, gain, bal = o["side"] * (entry - o["stop"]), o["side"] * (o["target"] - entry), self.s["balance"]
            if dist <= 0 or gain <= 0:
                self.log(o, "пропуснат: цената отвори отвъд стопа или целта")
                continue
            amount = min(bal * RISK / (dist / entry), bal * MAX_ONE, bal - sum(p["amount"] for p in self.s["positions"]))
            if len(self.s["positions"]) >= MAX_POS or amount < bal * 0.05:
                self.log(o, "пропуснат: няма място в сметката")
                continue
            self.s["positions"].append(dict(sym=o["sym"], name=o["name"], kind=kind, side=o["side"], setup="double", signal_day=o["day"],
                                            entry_t=h.index[j].isoformat(), entry=entry, stop=o["stop"], target=o["target"],
                                            amount=round(amount, 2), risk=round(amount * dist / entry, 2)))
            self.log(o, "влезе")
        self.s["pending"] = keep

    def manage(self):
        keep = []
        for p in self.s["positions"]:
            fr = self.frames.get(p["sym"])
            j = fr[1].index.searchsorted(pd.Timestamp(p["entry_t"])) if fr else 0
            if not fr or j >= len(fr[1]):
                keep.append(p)
                continue
            kind, h, _, days = fr
            ny = (self.now - LAG).tz_convert(NY).tz_localize(None)
            closed = ny >= days[-1].tz_localize(None) + pd.Timedelta(hours=16 if kind == "stock" else 17)
            x = leave(h, days, j, p["side"], p["stop"], p["target"], closed)
            k = j + x[0] if x else len(h) - 1
            price = (x[1] if x else float(h.close.iloc[-1])) * (1 - p["side"] * COST[kind])
            pnl = p["amount"] * (p["side"] * (price / p["entry"] - 1) - night(kind, p["side"]) * (days[k] - days[j]).days)
            p.update(price=price, pnl=round(pnl, 2), sessions=int(len(days[j:k + 1].unique())))
            if x:
                p.update(exit=price, exit_t=h.index[k].isoformat(), why=x[2], R=round(pnl / p["risk"], 3))
                self.s["balance"] = round(self.s["balance"] + pnl, 2)
                self.s["trades"].append(p)
            else:
                keep.append(p)
        self.s["positions"] = keep

    def scan(self):
        found, watch = [], [w for w in self.s["watch"] if w["sym"] not in self.full]
        busy = {x["sym"] for x in self.s["positions"] + self.s["pending"]}
        for sym in self.frames:
            if sym not in self.full:
                continue
            kind, h, b, _ = self.frames[sym]
            if len(b) < 210:
                self.s["errors"].append(f"{sym}: малко данни ({len(b)} свещи)")
                continue
            last = b["last"].iloc[-1].isoformat()
            new, self.s["seen"][sym] = self.s["seen"].get(sym) != last, last
            watch += self.patterns(sym, kind, b)
            for i, side, stop, target in [q for q in find(b, 900) if q[0] == len(b) - 1][:1] if new else []:
                c = float(b.close.iloc[-1])
                o = dict(sym=sym, name=self.name(sym), side=side, day=b.index[-1].isoformat(), last=last, stop=stop, target=target,
                         rr=side * (target - c) / (side * (c - stop)))
                due = (self.info.get(sym) or {}).get("next")
                gap = (pd.Timestamp(due) - pd.Timestamp(self.now.date())).days if due else None
                if sym in busy:
                    self.log(o, "пропуснат: вече има сделка")
                elif gap is not None and 0 <= gap <= EARN_DAYS:
                    self.log(o, f"отказан: отчет на {due}")
                else:
                    found.append(o)
        for o in sorted(found, key=lambda o: -o["rr"]):
            if len(self.s["positions"]) + len(self.s["pending"]) < MAX_POS:
                self.s["pending"].append(o)
                self.log(o, "чака отварянето")
            else:
                self.log(o, "пропуснат: вече има 4 сделки")
        self.s["watch"] = sorted(watch, key=lambda w: abs(w["gap"]))

    def patterns(self, sym, kind, b):
        """Моделите, които чакат пробив, с малко свещи за графиката."""
        x = b.iloc[-1000:]
        out = []
        for side, p1, p2, neck, stop in forming(*[x[k].values for k in ("open", "high", "low", "close")]):
            a = max(0, p1 - 15)
            c = float(x.close.iloc[-1])
            out.append(dict(sym=sym, name=self.name(sym), kind=kind, side=side, neck=neck, stop=stop, price=c, gap=neck / c - 1, p1=p1 - a, p2=p2 - a,
                            t1=x["last"].iloc[p1].isoformat(), t2=x["last"].iloc[p2].isoformat(), t=x["last"].iloc[-1].isoformat(),
                            bars=[[float(f"{v:.6g}") for v in r] for r in x.iloc[a:][["high", "low", "close"]].values]))
        return out

    def step(self, **kw):
        self.load(**kw)
        self.fill()
        self.manage()
        self.scan()
        self.s.update(updated=self.now.isoformat(), markets=len(self.s["seen"]),
                      equity=round(self.s["balance"] + sum(p.get("pnl") or 0 for p in self.s["positions"]), 2))
        mark(self.s, self.now)
        return self.s


def read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def main():
    from .market import Yahoo
    now = pd.Timestamp.now(tz="UTC")
    s = read(PATH, None) or new_state(now)
    b = LessonBot(s, Yahoo(), now, (read(os.path.join(DATA, "state.json"), {})).get("fund"))
    b.step()
    if not b.frames:
        print("няма данни:", s["errors"][:5])
        return 1
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(clean(s), f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(PATH + ".tmp", PATH)
    print(f"урок {s['updated']}: баланс {s['balance']}, отворени {len(s['positions'])}, чакащи {len(s['pending'])}, модели {len(s['watch'])}, "
          f"пазари {s['markets']}, грешки {len(s['errors'])} {s['errors'][:3]}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
