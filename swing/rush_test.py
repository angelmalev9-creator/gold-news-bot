"""Тест на правилата в rush.py. Пише data/swing/rush_test.json.

    python -m swing.rush_test DIR STOCKS.pkl.gz     (клонът scalp-data: data/scalp, частите stocks.part.* се слепват)

DIR е data/scalp, допълнен с липсващите дни от data/m5fx (books_test.candles), от 12.2020 нататък.

index: правилото е избрано върху Nasdaq от 12.2023 до 12.2026. Проверката е върху Nasdaq от 12.2020 до 11.2023 и S&P 500, които не са гледани при избора.
stock: около 1500 акции (S&P 1500) само за последните ~60 дни, защото Yahoo не дава 5-мин свещи по-назад. Първите 14 дни са за средния обем.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd

from . import rush, scalp_bot as B
from .scalp_test import read

FILES = {"NASDAQ": "USATECHIDXUSD", "SP500": "USA500IDXUSD"}


def trades(m, kind, days=None, wait=0):
    """Сделките по правилото. wait: вход с толкова свещи закъснение."""
    out, busy = [], []
    for i, side, _, a, b in rush.signals(m, kind, days):
        j = i + 1 + wait
        busy = [k for k in busy if k > i]
        if len(busy) >= m.slots(i, side) or j >= len(m.t) or m.t[j] - m.t[i] > 900 + 300 * wait:
            continue
        e = float(m.o[j])
        x = m.follow(j, side, e, e - side * a, e + side * b, m.hold)
        if not x or m.cost / a > m.max_cost:
            continue
        busy.append(x["k"])
        out.append(dict(sym=m.name, t=int(m.t[j]), side=side, score=len(m.read(i, side)) if kind == "index" else None,
                        R=(side * (x["exit"] - e) - m.cost) / a, gross=side * (x["exit"] - e) / a,
                        cost=m.cost / a, why=x["why"], mins=(x["k"] - j + 1) * 5))
    return pd.DataFrame(out)


def st(x, days=None):
    if not len(x):
        return dict(n=0)
    d = pd.to_datetime(x.t, unit="s").dt.date
    g = x.R.groupby(d).sum()
    return dict(n=len(x), win=round(float((x.R > 0).mean()), 3), R=round(float(x.R.mean()), 4), gross=round(float(x.gross.mean()), 4),
                cost2=round(float((x.R - x.cost).mean()), 4), t=round(float(g.mean() / g.std() * len(g) ** .5), 2), mins=float(x.mins.median()),
                per_day=round(len(x) / days, 2) if days else None)


def simulate(M, sig, t0, risk=None):
    s = B.new_state(t0)
    s["trades"] = []
    sig = sorted(x for x in sig if x[0] >= t0)
    B.advance(s, M, sig, log=False, risk=risk)
    B.settle(s, M)
    t = pd.DataFrame(s["trades"])
    t["m"], t["d"] = t.exit_t.str[:7], t.exit_t.str[:10]
    bal = B.START + t.groupby("m").pnl.sum().cumsum()
    r = bal / np.r_[B.START, bal.values[:-1]] - 1
    eq = np.r_[B.START, B.START + t.pnl.cumsum()]
    d = B.START + t.groupby("d").pnl.sum().cumsum()
    q = d / np.r_[B.START, d.values[:-1]] - 1
    days = len({x // 86400 for m in M.values() if isinstance(m, rush.Index) for x in m.t[m.open & (m.t >= t0) & (m.t <= sig[-1][0])]}) or len(q)
    c = t.entry_t.str[:10].value_counts()
    big = pd.Series(q.values).sort_values(ascending=False)
    return dict(count=dict(mean=round(float(c.mean()), 1), least=int(c.min()), most=int(c.max())), no_top5=round(float(B.START * (1 + big[5:]).prod()), 2), n=len(t), end=round(float(s["balance"]), 2), months=len(r), up=int((r > 0).sum()), best=round(float(r.max()), 4), worst=round(float(r.min()), 4),
                doubled=int((r >= 1).sum()), median=round(float(r.median()), 4),
                day=dict(traded=len(q), all=days, mean=round(float((s["balance"] / B.START) ** (1 / days) - 1), 5), plus=round(float((q > 0).mean()), 3), best=round(float(q.max()), 4),
                         worst=round(float(q.min()), 4)), dd=round(float((eq / np.maximum.accumulate(eq) - 1).min()), 4), curve=[[k, round(float(v), 2)] for k, v in bal.items()])


def events(M, kinds, days=None):
    return [(int(m.t[i + 1]), n, i, side, k, a, b) for n, m in M.items() for i, side, k, a, b in rush.signals(m, kinds[n], (days or {}).get(n)) if i + 1 < len(m.t)]


def main(d, stocks):
    I = {n: rush.Index(n, read(os.path.join(d, f + ".csv.gz"))) for n, f in FILES.items()}
    T = {n: trades(m, "index") for n, m in I.items()}
    ts = lambda x: pd.Timestamp(x).timestamp()
    sess = lambda m, a, b: len({x // 86400 for x in m.t[m.open & (m.t >= a) & (m.t < b)]})
    cutp = lambda n, a, b: st(T[n][(T[n].t >= ts(a)) & (T[n].t < ts(b))], sess(I[n], ts(a), ts(b)))
    out = dict(index=dict(chosen=cutp("NASDAQ", "2023-12-01", "2027-01-01"), unseen=cutp("NASDAQ", "2020-12-01", "2023-12-01"), sp500=cutp("SP500", "2023-12-01", "2027-01-01"),
                          years={n: {y: st(x) for y, x in T[n].groupby(pd.to_datetime(T[n].t, unit="s").dt.year)} for n in T}))
    out["late"] = {k * 5: round(float(pd.concat([trades(m, "index", wait=k) for m in [I["NASDAQ"]]]).R.mean()), 4) for k in (0, 1, 2, 3)}
    nq = {"NASDAQ": I["NASDAQ"]}
    out["account_unseen"] = simulate(nq, [e for e in events(nq, {"NASDAQ": "index"}) if e[0] < ts("2023-12-01")], int(ts("2020-12-01")))
    old, rush.SLOTS = rush.SLOTS, (10,) * 7                        # всички сигнали, за да се види какво носи всяка оценка
    x = trades(I["NASDAQ"], "index")
    out["scores"] = {str(k): {p: dict(n=len(y), R=round(float(y.R.mean()), 4)) for p, y in (("unseen", g[g.t < ts("2023-12-01")]), ("chosen", g[g.t >= ts("2023-12-01")]))}
                     for k, g in x.groupby(x.score.clip(lower=3).astype(int))}
    rush.SLOTS = old
    Z = pd.read_pickle(stocks)["m5"]
    S = {}
    for s, x in Z.items():
        t = ((x.index.tz_convert("UTC") - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)).values
        S[s] = rush.Stock(s, np.c_[t.astype(float), x[["Open", "High", "Low", "Close", "Volume"]].values.astype(float)])
    play, by = rush.in_play(S), {}
    for day, L in play.items():
        for s, _ in L:
            by.setdefault(s, set()).add(day)
    X = pd.concat([trades(S[s], "stock", ds) for s, ds in by.items()], ignore_index=True)
    n = pd.to_datetime(X.t, unit="s").dt.date.value_counts()
    out["stock"] = dict(st(X, len(play)), days=len(play), least=int(n.min()), most=int(n.max()), start=min(play), end=max(play), companies=len(S))
    full = nq
    out["account_sp500"] = {k: v for k, v in simulate(I, events(I, dict.fromkeys(I, "index")), int(ts("2023-12-01"))).items() if k != "curve"}
    out["account_index"] = simulate(full, events(full, dict.fromkeys(full, "index")), int(ts("2023-12-01")))
    both = {**full, **{s: S[s] for s in by}}
    ev = events(both, {**dict.fromkeys(full, "index"), **dict.fromkeys(by, "stock")}, by)
    t0 = int(ts(min(play)))
    out["account_now"] = simulate(both, ev, t0)
    out["account_now_index"] = simulate(full, [e for e in ev if e[4] == "index"], t0)
    out["per_day"] = out["account_now"].pop("count")
    for k in ("account_unseen", "account_index", "account_sp500", "account_now_index"):
        out[k].pop("count")
    with open(os.path.join(B.DATA, "rush_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    for k, v in main(*sys.argv[1:3]).items():
        print(k, json.dumps(v, ensure_ascii=False)[:1500])
