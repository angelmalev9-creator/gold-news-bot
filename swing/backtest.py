"""Бектест на суинг правилата за злато и Nasdaq върху часовите данни в data/fx (2016-2026).

    python -m swing.backtest   -> data/swing/backtest.json

Избор: 2016-2021. Проверка: 2022-2026 (правилата не са настройвани по нея).
Разходи: измерен спред + приплъзване от fx_engine/config.py и суап по лихвите за всяка нощ.
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from fx_engine import config as C
from fx_engine.data import load_h1, load_macro, resample, session_day
from .strategy import P, decide, features, walk_exit

OUT = os.path.join(C.ROOT, "data", "swing")
SPLIT = pd.Timestamp("2022-01-01", tz="UTC")


def simulate(sym, h1, f, days, rate, p=P, rng=None, prob=None, **kw):
    """Една позиция наведнъж. Стопът важи от входа, целта чак след min_days, изход най-късно след max_days сесии."""
    o, h, l, c, sp = (h1[k].values for k in ("open", "high", "low", "close", "spread"))
    t = h1.index
    pos = pd.Series(np.arange(len(h1)), index=pd.DatetimeIndex(days))
    first, last = pos.groupby(level=0).min(), pos.groupby(level=0).max()
    extra, markup = C.EXTRA[sym], C.SWAP_MARKUP[sym]
    base_y = C.BASE_YIELD["XAU" if sym == "XAUUSD" else "NDX"]
    idx, trades, n = f.index, [], 0
    rows = list(f.itertuples())
    while n < len(rows) - 1:
        r = rows[n]
        if rng is None:
            side, setup = decide(r, p, **kw)
        else:
            side, setup = 0, None
            if np.isfinite(r.slow) and np.isfinite(r.atr) and rng.random() < prob:
                side, setup = (1 if rng.random() < kw["long_share"] else -1), "random"
        if not side:
            n += 1
            continue
        i0 = first[idx[n + 1]]
        end_n = min(n + p["max_days"], len(rows) - 1)
        i1 = last[idx[end_n]]
        half = extra
        entry = o[i0] + (sp[i0] + half if side > 0 else -half)
        risk = p["stop_atr"] * r.atr
        stop, target = entry - side * risk, entry + side * p["target_r"] * risk
        bars = list(zip(o[i0:i1 + 1], h[i0:i1 + 1], l[i0:i1 + 1], c[i0:i1 + 1], sp[i0:i1 + 1]))
        k, px, why = walk_exit(bars, days[i0:i1 + 1], side, stop, target, idx[min(n + 1 + p["min_days"], len(rows) - 1)], idx[end_n])
        i = i0 + k
        px -= side * half
        nights = max(0, (pd.Timestamp(days[i]) - pd.Timestamp(days[i0])).days)
        rt = float(rate.asof(t[i0])) / 100
        carry = (rt - base_y if side > 0 else base_y - rt) + markup
        pnl = side * (px - entry) - entry * carry * nights / 365
        trades.append(dict(sym=sym, side=side, setup=setup, entry_t=str(t[i0]), exit_t=str(t[i]), entry=round(entry, 2),
                           exit=round(px, 2), stop_pct=risk / entry, R=pnl / risk, why=why, days=idx.get_indexer([days[i]])[0] - n))
        n = max(n + 1, idx.get_indexer([days[i]])[0])
    return pd.DataFrame(trades)


def stats(tr):
    if len(tr) == 0:
        return dict(n=0)
    R = tr.R.values
    se = R.std(ddof=1) / np.sqrt(len(R)) if len(R) > 1 else np.nan
    g, b = R[R > 0].sum(), -R[R < 0].sum()
    return dict(n=len(R), win=round(float((R > 0).mean()), 4), avg_R=round(float(R.mean()), 4),
                t=round(float(R.mean() / se), 2), pf=round(float(g / b), 3) if b else None,
                avg_days=round(float(tr.days.mean()), 2))


def split(tr):
    if len(tr) == 0:
        return dict(all=stats(tr), choose=stats(tr), check=stats(tr))
    e = pd.to_datetime(tr.entry_t, utc=True)
    return dict(all=stats(tr), choose=stats(tr[e < SPLIT]), check=stats(tr[e >= SPLIT]))


def load(sym):
    h1 = load_h1(sym)
    d = resample(h1, "D1")
    days = session_day(h1.index)
    keep = days.isin(d.index)
    h1, days = h1[keep], days[keep]
    return h1, features(d, h1, days), days


def main():
    rate = load_macro()["rate3m_USD"]
    data = {s: load(s) for s in ("XAUUSD", "NAS100")}
    variants = {
        "Всичко (тренд + волум профил)": {},
        "Без волум профил": dict(use_vp=False),
        "Само откат към POC": dict(setups=("pullback",)),
        "Само пробив с обем": dict(setups=("breakout",)),
        "Само покупки": dict(shorts=False),
    }
    res, main_tr = {}, None
    for name, kw in variants.items():
        parts = [simulate(s, *data[s], rate, **kw) for s in data]
        both = pd.concat(parts).sort_values("entry_t").reset_index(drop=True)
        res[name] = dict(both=split(both), **{s: split(x) for s, x in zip(data, parts)})
        if main_tr is None:
            main_tr = both
    # контрола: случайни входове със същата честота и дял покупки
    rng = np.random.default_rng(7)
    e = pd.to_datetime(main_tr.entry_t, utc=True)
    ctrl = []
    for _ in range(200):
        x = []
        for s in data:
            m = main_tr[main_tr.sym == s]
            x.append(simulate(s, *data[s], rate, rng=rng, prob=len(m) / (len(data[s][1]) - 200 - 2 * len(m)),
                              long_share=float((m.side > 0).mean())))
        x = pd.concat(x)
        ex = pd.to_datetime(x.entry_t, utc=True)
        ctrl.append((x.R.mean(), x.R[ex >= SPLIT].mean()))
    ctrl = np.array(ctrl)
    return data, res, main_tr, ctrl


def report(data, res, tr, ctrl, risk=0.01, start=1000.0):
    from .target import month_ret, months, table
    rows, ms = table(tr, start)
    eq, curve = start, []
    for m, rs in ms.items():
        eq *= 1 + month_ret(rs, risk)
        curve.append([str(m), round(eq, 2)])
    e = pd.to_datetime(tr.entry_t, utc=True)
    years = []
    for y in sorted({m.year for m in ms.index}):
        r = np.prod([1 + month_ret(x, risk) for m, x in ms.items() if m.year == y]) - 1
        years.append(dict(year=y, n=int(sum(len(x) for m, x in ms.items() if m.year == y)), ret=round(float(r), 4)))
    hold = {}
    for s, (h1, f, _) in data.items():
        c = f.close[f.index >= e.min().normalize()]
        hold[s] = round(float(c.iloc[-1] / c.iloc[0] - 1), 4)
    return dict(generated=pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d"), start=str(e.min().date()), end=str(max(d[0].index[-1] for d in data.values()).date()),
                params=P, risk=risk, balance=start, variants=res, curve=curve, years=years, hold=hold, target=rows,
                trades_per_month=round(len(tr) / len(ms), 2), why=tr.why.value_counts().to_dict(),
                control=dict(median=round(float(np.median(ctrl[:, 0])), 4), beats=round(float((tr.R.mean() > ctrl[:, 0]).mean()), 3)))


if __name__ == "__main__":
    d_, r_, t_, c_ = main()
    os.makedirs(OUT, exist_ok=True)
    rep = report(d_, r_, t_, c_)
    with open(os.path.join(OUT, "backtest.json"), "w") as fh:
        json.dump(rep, fh, ensure_ascii=False, separators=(",", ":"))
    t_.to_csv(os.path.join(OUT, "backtest_trades.csv"), index=False)
    print(json.dumps({k: rep[k] for k in ("start", "end", "years", "hold", "trades_per_month", "why", "control")}, ensure_ascii=False))
    for k, v in r_.items():
        print(k, v["both"])
