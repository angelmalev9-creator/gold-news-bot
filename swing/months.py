"""Колко е сметката в края на всеки месец (българско време). Оттам сайтът смята печалбата за месеца в проценти.

mark():  ботовете записват сметката, заедно с отворените сделки, при всяка проверка; последната за месеца остава.
by_trades(): същото за бота по новини, изчислено назад от сделките му.
"""
import pandas as pd

TZ = "Europe/Sofia"


def key(t):
    t = pd.Timestamp(t, unit="s", tz="UTC") if isinstance(t, (int, float)) else pd.Timestamp(t)
    return t.tz_convert(TZ).strftime("%Y-%m")


def mark(state, now):
    state.setdefault("months", {})[key(now)] = state["equity"]


def by_trades(trades, balance, equity, now, old=None):
    """Сметката в края на месеца = сегашната минус резултата на всичко, затворено след него.
    Ако страницата пази само част от сделките, по-старите месеци остават от предишния запис."""
    out, cur = dict(old or {}), key(now)
    out[cur] = round(equity, 2)
    if not trades:
        return out
    got = sorted((key(t["exit_t"]), t["pnl"]) for t in trades)
    for m in pd.period_range(got[0][0], cur, freq="M").strftime("%Y-%m")[:-1]:
        out[m] = round(balance - sum(p for k, p in got if k > m), 2)
    return dict(sorted(out.items()))
