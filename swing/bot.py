"""Демо сметка на суинг бота. Без брокер и без реални пари.

    python -m swing.bot        -> една проверка, записва data/swing/state.json

Ред на проверката: 1) чакащите поръчки влизат на отварянето на следващата сесия, 2) отворените се
проверяват за стоп, цел и време, 3) за всеки новозатворен ден се търсят нови сигнали.
Цените идват от свещите, затова закъсняла проверка не променя резултата.
"""
from __future__ import annotations

import json
import os
import sys
import traceback

import numpy as np
import pandas as pd

from .company import fundamentals_score, num
from .market import LAG, clean, future_frames, stock_frames
from .months import mark
from .strategy import P, decide, features, volume_profile, walk_exit
from .universe import FUTURES, STOCKS

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "swing", "state.json")
START, RISK, MAX_POS, MAX_ONE = 1000.0, 0.01, 4, 0.40
FUND_MIN, EARN_DAYS, FUND_REFRESH, FUND_PER_RUN = 0.10, 7, 7, 45
COST = {"future": 0.00015, "stock": 0.0005}      # на страна: спред + приплъзване
NIGHT = {"future": 0.00018, "stock": 0.0}        # финансиране за нощ; акциите са без ливъридж
FAR = pd.Timestamp("2100-01-01", tz="UTC")


def new_state(now):
    return dict(started=now.isoformat(), start=START, balance=START, positions=[], pending=[], trades=[], signals=[],
                last_day={}, scan=[], fund={}, errors=[])


def checks(r, kind, fund=None, earn_ok=True):
    """Условията за сделка, по-близкият от двата сетъпа. За страницата; решението взима strategy.decide."""
    up = bool(r.close > r.slow and r.fast > r.slow)
    if kind == "future" and r.close < r.slow and r.fast < r.slow:
        base = [["Низходящ тренд: цената и SMA50 са под SMA200", True]]
        a = base + [["Кратък отскок: RSI(3) над 70", bool(r.rsi > 100 - P["rsi_low"])],
                    ["Цената е между POC и VAH", bool(r.poc <= r.close <= r.vah)]]
        b = base + [["Затваряне под 20-дневното дъно", bool(r.close < r.ll)],
                    ["Цената е под VAL и обемът е поне 1,2 пъти средния", bool(r.close < r.val and r.vol_ratio >= P["vol_mult"])]]
        return (b, "пробив надолу") if sum(x[1] for x in b) > sum(x[1] for x in a) else (a, "отскок за продажба")
    base = [["Възходящ тренд: цената и SMA50 са над SMA200", up]]
    if kind == "stock":
        base += [[f"Финансова оценка поне +{FUND_MIN:.2f}".replace(".", ","), fund is not None and fund >= FUND_MIN],
                 [f"Няма отчет до {EARN_DAYS} дни", bool(earn_ok)]]
    a = base + [["Кратък спад: RSI(3) под 30", bool(r.rsi < P["rsi_low"])],
                ["Цената е между VAL и POC", bool(r.val <= r.close <= r.poc)]]
    b = base + [["Затваряне над 20-дневния връх", bool(r.close > r.hh)],
                ["Цената е над VAH и обемът е поне 1,2 пъти средния", bool(r.close > r.vah and r.vol_ratio >= P["vol_mult"])]]
    return (b, "пробив") if sum(x[1] for x in b) > sum(x[1] for x in a) else (a, "откат")


def outlook(r, kind, fund=None):
    """Растеж / спад / неясно. При акции трендът и финансите трябва да сочат в една посока;
    докато финансите не са проверени, е неясно."""
    t = 1 if r.close > r.slow and r.fast > r.slow else -1 if r.close < r.slow and r.fast < r.slow else 0
    if kind == "future":
        return {1: "растеж", -1: "спад", 0: "неясно"}[t]
    if fund is None:
        return "неясно"
    return "растеж" if t > 0 and fund >= FUND_MIN else "спад" if t < 0 and fund < FUND_MIN else "неясно"


def snapshot(sym, name, kind, d, h, days, f, fund=None):
    r = f.iloc[-1]
    last = d.index[-20:]
    m = days.isin(last)
    vp = volume_profile(h.high[m], h.low[m], h.volume[m], 40, full=True)
    price, running = float(h.close.iloc[-1]), days[-1] > f.index[-1]      # тече ли нова сесия след последния затворен ден
    out = dict(sym=sym, name=name, kind=kind, day=str(f.index[-1].date()), price=price, close=r.close,
               price_t=(h.index[-1] + pd.Timedelta(hours=1)).tz_convert("UTC").isoformat(),
               chg=float(price / r.close - 1 if running else r.close / f.close.iloc[-2] - 1), rsi=r.rsi, atr_pct=r.atr / r.close, fast=r.fast, slow=r.slow, poc=r.poc, vah=r.vah,
               val=r.val, hh=r.hh, ll=r.ll, vol_ratio=r.vol_ratio, spark=[round(float(x), 4) for x in f.close.iloc[-60:]])
    if vp:
        _, hist, edges = vp
        out["profile"] = dict(lo=float(edges[0]), hi=float(edges[-1]), v=[int(round(x)) for x in hist / hist.max() * 100])
    out["outlook"] = outlook(r, kind, fund)
    return out


class Bot:
    def __init__(self, state, feed, now=None):
        self.s, self.feed = state, feed
        self.now = now or pd.Timestamp.now(tz="UTC")
        self.frames = {}

    # ---- данни
    def load(self, futures=FUTURES, stocks=STOCKS):
        for sym, (y, name) in futures.items():
            self._try(sym, lambda: self._put(sym, name, "future", *future_frames(self.feed.futures(y), self.now)))
        if stocks:
            D, H = self.feed.many(stocks, "2y", "1d"), self.feed.many(stocks, "60d", "60m")
            for sym in stocks:
                self._try(sym, lambda: self._put(sym, (self.s["fund"].get(sym) or {}).get("name") or sym, "stock",
                                                 *stock_frames(D[sym], H[sym], "America/New_York", self.now)))

    def _try(self, sym, fn):
        try:
            fn()
        except Exception as e:
            self.s["errors"].append(f"{sym}: {type(e).__name__}: {e}")

    def _put(self, sym, name, kind, d, h, days):
        if len(d) < P["sma_slow"] + 5 or len(h) < 50:
            raise ValueError(f"малко данни ({len(d)} дни)")
        self.frames[sym] = (name, kind, d, h, days, features(d, h, days))

    def _closed(self, kind, day):
        ny = (self.now - LAG).tz_convert("America/New_York").tz_localize(None)
        return ny >= day.tz_localize(None) + pd.Timedelta(hours=16 if kind == "stock" else 17)

    # ---- сделки
    def fill(self):
        keep = []
        for o in self.s["pending"]:
            fr = self.frames.get(o["sym"])
            if not fr:
                keep.append(o)
                continue
            name, kind, d, h, days, _ = fr
            sig = pd.Timestamp(o["day"], tz="UTC")
            nxt = np.flatnonzero(days > sig)
            if not len(nxt):
                keep.append(o)
                continue
            i, c = nxt[0], COST[kind]
            entry = float(h.open.iloc[i]) * (1 + o["side"] * c)
            dist = P["stop_atr"] * o["atr"]
            bal = self.s["balance"]
            amount = min(bal * RISK / (dist / entry), bal * MAX_ONE, bal - sum(p["amount"] for p in self.s["positions"]))
            if len(self.s["positions"]) >= MAX_POS or amount < bal * 0.05 or any(p["sym"] == o["sym"] for p in self.s["positions"]):
                self.log(o, "пропуснат: няма място в сметката")
                continue
            self.s["positions"].append(dict(sym=o["sym"], name=name, kind=kind, side=o["side"], setup=o["setup"], signal_day=o["day"],
                                            entry_t=h.index[i].isoformat(), entry=entry, stop=entry - o["side"] * dist,
                                            target=entry + o["side"] * dist * P["target_r"], amount=round(amount, 2),
                                            risk=round(amount * dist / entry, 2), fund=o.get("fund")))
            self.log(o, "влезе")
        self.s["pending"] = keep

    def manage(self):
        keep = []
        for p in self.s["positions"]:
            fr = self.frames.get(p["sym"])
            if not fr:
                keep.append(p)
                continue
            _, kind, d, h, days, _ = fr
            m = h.index >= pd.Timestamp(p["entry_t"])
            b, dd = h[m], days[m]
            if not len(b):
                keep.append(p)
                continue
            ses = dd.unique()
            tday = ses[P["min_days"]] if len(ses) > P["min_days"] else FAR
            lday = ses[P["max_days"] - 1] if len(ses) >= P["max_days"] else FAR
            bars = list(zip(b.open, b.high, b.low, b.close, np.zeros(len(b))))
            x = walk_exit(bars, dd, p["side"], p["stop"], p["target"], tday, lday, closed=self._closed(kind, ses[-1]))
            i = x[0] if x else len(b) - 1
            price = (x[1] if x else float(b.close.iloc[-1])) * (1 - p["side"] * COST[kind])
            nights = (dd[i] - dd[0]).days
            pnl = p["amount"] * (p["side"] * (price / p["entry"] - 1) - NIGHT[kind] * nights)
            p.update(price=price, pnl=round(pnl, 2), sessions=int(len(dd[:i + 1].unique())))
            if x:
                p.update(exit=price, exit_t=b.index[i].isoformat(), why=x[2], R=round(pnl / p["risk"], 3))
                self.s["balance"] = round(self.s["balance"] + pnl, 2)
                self.s["trades"].append(p)
            else:
                keep.append(p)
        self.s["positions"] = keep

    def scan(self):
        busy = {p["sym"] for p in self.s["positions"]} | {o["sym"] for o in self.s["pending"]}
        found, rows = [], []
        for sym, (name, kind, d, h, days, f) in self.frames.items():
            r, day = f.iloc[-1], str(f.index[-1].date())
            side, setup = decide(r, shorts=kind == "future")
            fd = self.fundamentals(sym, urgent=bool(side)) if kind == "stock" else None
            score = fd.get("score") if fd else None
            earn = fd.get("next") if fd else None
            gap = (pd.Timestamp(earn) - pd.Timestamp(day)).days if earn else None
            earn_ok = gap is None or not 0 <= gap <= EARN_DAYS
            row = snapshot(sym, (fd or {}).get("name") or name, kind, d, h, days, f, score)
            row["checks"], row["near"] = checks(r, kind, score, earn_ok)
            row.update(fund=score, groups=(fd or {}).get("groups"), earnings=earn, sector=(fd or {}).get("sector"))
            rows.append(row)
            new = self.s["last_day"].get(sym) != day
            self.s["last_day"][sym] = day
            if not side or not new:
                continue
            o = dict(sym=sym, name=row["name"], side=side, setup=setup, day=day, atr=float(r.atr), fund=score)
            if sym in busy:
                self.log(o, "пропуснат: вече има сделка")
            elif kind == "stock" and (score is None or score < FUND_MIN):
                self.log(o, "отказан: слаби или липсващи финанси")
            elif not earn_ok:
                self.log(o, f"отказан: отчет на {earn}")
            else:
                found.append(o)
        found.sort(key=lambda o: 1.0 if o["fund"] is None else o["fund"], reverse=True)
        for o in found:
            if len(self.s["positions"]) + len(self.s["pending"]) < MAX_POS:
                self.s["pending"].append(o)
                self.log(o, "чака отварянето")
            else:
                self.log(o, "пропуснат: вече има 4 сделки")
        self.s["scan"] = rows

    def fundamentals(self, sym, urgent):
        old = self.s["fund"].get(sym)
        age = (self.now - pd.Timestamp(old["t"])).days if old else 999
        if old and (age < FUND_REFRESH and not (urgent and age >= 1)):
            return old
        if not urgent and self.budget <= 0:
            return old
        self.budget -= 1
        try:
            raw = self.feed.company(sym)
            info = raw.get("info") or {}
            sc = fundamentals_score(raw)
            got = dict(t=self.now.isoformat(), score=sc["score"], name=info.get("shortName") or info.get("longName") or sym,
                       sector=info.get("sector"), next=raw.get("nextEarnings"),
                       groups=[[g["name"], g["score"]] for g in sc["groups"]])
            if got["score"] is None and old:
                return old
            self.s["fund"][sym] = got
            return got
        except Exception as e:
            self.s["errors"].append(f"{sym} финанси: {type(e).__name__}: {e}")
            return old

    def log(self, o, status):
        self.s["signals"].insert(0, dict(t=self.now.isoformat(), sym=o["sym"], name=o.get("name"), side=o["side"], setup=o["setup"],
                                         day=o["day"], status=status))
        self.s["signals"] = self.s["signals"][:60]

    def step(self, **kw):
        self.s["errors"], self.budget = [], FUND_PER_RUN
        self.load(**kw)
        self.fill()
        self.manage()
        self.scan()
        self.s["updated"] = self.now.isoformat()
        self.s["equity"] = round(self.s["balance"] + sum(p.get("pnl") or 0 for p in self.s["positions"]), 2)
        mark(self.s, self.now)
        return self.s


def main():
    from .market import Yahoo
    now = pd.Timestamp.now(tz="UTC")
    state = json.load(open(PATH, encoding="utf-8")) if os.path.exists(PATH) else new_state(now)
    Bot(state, Yahoo(), now).step()
    if not state["scan"]:
        print("няма данни:", state["errors"][:5])
        return 1
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean(state), f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(tmp, PATH)
    print(f"{state['updated']}: баланс {state['balance']}, отворени {len(state['positions'])}, чакащи {len(state['pending'])}, "
          f"активи {len(state['scan'])}, грешки {len(state['errors'])}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
