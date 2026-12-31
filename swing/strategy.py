"""Правилата на суинг бота. Един и същ код се ползва в бектеста и в демото на живо.

Решението се взима при затваряне на деня, входът е на следващото отваряне.
Технически анализ: тренд (SMA50/SMA200), RSI(3), пробив на 20-дневен връх/дъно, ATR(14).
Волум профил: последните 20 сесии по часови свещи -> POC, VAH, VAL (70% от обема).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

P = dict(sma_fast=50, sma_slow=200, atr=14, rsi=3, rsi_low=30, brk=20, vp_days=20, vp_bins=60,
         vol_mult=1.2, stop_atr=2.0, target_r=2.0, max_days=4, min_days=1)


def rsi(close: pd.Series, n: int) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan)).where(dn > 0, np.inf)


def atr(d: pd.DataFrame, n: int) -> pd.Series:
    pc = d.close.shift()
    tr = pd.concat([d.high - d.low, (d.high - pc).abs(), (d.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def volume_profile(high, low, vol, bins=60, share=0.70, full=False):
    """Разпределя обема на всяка свещ равномерно по цените, през които е минала.
    Връща (POC, VAH, VAL) или None, ако няма обем."""
    high, low, vol = (np.asarray(x, float) for x in (high, low, vol))
    ok = np.isfinite(high) & np.isfinite(low) & np.isfinite(vol) & (vol > 0)
    high, low, vol = high[ok], low[ok], vol[ok]
    if len(vol) == 0 or high.max() <= low.min():
        return None
    edges = np.linspace(low.min(), high.max(), bins + 1)
    span = np.maximum(high - low, (edges[1] - edges[0]) * 1e-6)
    overlap = np.clip(np.minimum(high[:, None], edges[1:]) - np.maximum(low[:, None], edges[:-1]), 0, None)
    flat = overlap.sum(axis=1) <= 0
    hist = ((overlap / span[:, None]) * vol[:, None])[~flat].sum(axis=0)
    if hist.sum() <= 0:
        return None
    i = j = int(hist.argmax())
    acc, total = hist[i], hist.sum()
    while acc < share * total:
        lo = hist[i - 1] if i > 0 else -1.0
        hi = hist[j + 1] if j < bins - 1 else -1.0
        if hi >= lo:
            j += 1
            acc += hist[j]
        else:
            i -= 1
            acc += hist[i]
    k = int(hist.argmax())
    out = (edges[k] + edges[k + 1]) / 2, edges[j + 1], edges[i]
    return (out, hist, edges) if full else out


def features(daily: pd.DataFrame, intra: pd.DataFrame, day_of: pd.Index, p=P) -> pd.DataFrame:
    """daily: OHLCV по дни. intra: часови свещи (high, low, volume). day_of: денят на всяка часова свещ."""
    f = daily[["open", "high", "low", "close", "volume"]].copy()
    f["fast"] = f.close.rolling(p["sma_fast"]).mean()
    f["slow"] = f.close.rolling(p["sma_slow"]).mean()
    f["atr"] = atr(f, p["atr"])
    f["rsi"] = rsi(f.close, p["rsi"])
    f["hh"] = f.high.rolling(p["brk"]).max().shift()
    f["ll"] = f.low.rolling(p["brk"]).min().shift()
    f["vol_ratio"] = f.volume / f.volume.rolling(p["vp_days"]).mean()
    days = pd.DatetimeIndex(day_of)
    order = np.arange(len(intra))
    first = pd.Series(order, index=days).groupby(level=0).min()
    last = pd.Series(order, index=days).groupby(level=0).max()
    H, L, V = intra.high.values, intra.low.values, intra.volume.values
    prof = np.full((len(f), 3), np.nan)
    idx = f.index
    for n in range(p["vp_days"] - 1, len(f)):
        a, b = idx[n - p["vp_days"] + 1], idx[n]
        if a in first.index and b in last.index:
            r = volume_profile(H[first[a]:last[b] + 1], L[first[a]:last[b] + 1], V[first[a]:last[b] + 1], p["vp_bins"])
            if r:
                prof[n] = r
    f[["poc", "vah", "val"]] = prof
    return f


def decide(r, p=P, use_vp=True, setups=("pullback", "breakout"), shorts=True):
    """Връща (посока, сетъп) за затворения ден r; посока +1 купува, -1 продава, 0 нищо."""
    need = [r.fast, r.slow, r.atr, r.rsi, r.hh, r.ll] + ([r.poc, r.vah, r.val] if use_vp else [])
    if not np.all(np.isfinite(need)) or r.atr <= 0:
        return 0, None
    up = r.close > r.slow and r.fast > r.slow
    dn = r.close < r.slow and r.fast < r.slow
    if "pullback" in setups:
        if up and r.rsi < p["rsi_low"] and (not use_vp or r.val <= r.close <= r.poc):
            return 1, "pullback"
        if shorts and dn and r.rsi > 100 - p["rsi_low"] and (not use_vp or r.poc <= r.close <= r.vah):
            return -1, "pullback"
    if "breakout" in setups:
        strong = r.vol_ratio >= p["vol_mult"] if use_vp else True
        if up and r.close > r.hh and strong and (not use_vp or r.close > r.vah):
            return 1, "breakout"
        if shorts and dn and r.close < r.ll and strong and (not use_vp or r.close < r.val):
            return -1, "breakout"
    return 0, None


def sessions(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Търговски ден на фючърсите: 17:00-17:00 Ню Йорк. Неделя вечер принадлежи на понеделник."""
    clk = (index.tz_convert("America/New_York") + pd.Timedelta(hours=7)).tz_localize(None)
    return pd.DatetimeIndex(clk.normalize()).tz_localize("UTC")


def daily_from_hourly(h1: pd.DataFrame) -> pd.DataFrame:
    """Дневни свещи от часови, по сесии. Последната сесия се маха, докато не е затворена."""
    if h1.empty:
        return h1
    days = sessions(h1.index)
    g = h1.groupby(days)
    d = g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"), volume=("volume", "sum"))
    end = (h1.index[-1].tz_convert("America/New_York") + pd.Timedelta(hours=8)).tz_localize(None)
    if end < days[-1].tz_localize(None) + pd.Timedelta(days=1):
        d = d.iloc[:-1]
    return d[d.volume > 0]


def walk_exit(bars, days, side, stop, target, target_day, last_day, closed=True):
    """Минава свещите от входа нататък. bars: списък (open, high, low, close, ask_add).
    Стопът важи от първата свещ, целта от target_day, изход при затваряне на last_day.
    closed: последната подадена сесия вече е приключила (на живо тя може още да тече).
    Ако в една свещ са и стопът, и целта, брои се стопът. Връща (номер, цена, причина) или None."""
    for i, (o, h, l, c, sp) in enumerate(bars):
        ask = sp if side < 0 else 0.0
        o, h, l, c = o + ask, h + ask, l + ask, c + ask
        if i and side * (o - stop) <= 0:
            return i, o, "стоп със скок"
        if (l <= stop) if side > 0 else (h >= stop):
            return i, stop, "стоп"
        if days[i] >= target_day:
            if side * (o - target) >= 0:
                return i, o, "цел"
            if (h >= target) if side > 0 else (l <= target):
                return i, target, "цел"
        if days[i] == last_day and (days[i + 1] > last_day if i + 1 < len(bars) else closed):
            return i, c, "време"
    return None
