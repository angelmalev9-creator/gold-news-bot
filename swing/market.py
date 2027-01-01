"""Пазарни данни от Yahoo Finance (без ключ). Връща чисти таблици open/high/low/close/volume с UTC индекс."""
from __future__ import annotations

import datetime as dt
import math

import pandas as pd
import yfinance as yf

COLS = {"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"}


def _tidy(df):
    if df is None or df.empty:
        return pd.DataFrame(columns=list(COLS.values()), index=pd.DatetimeIndex([], tz="UTC"))
    df = df.rename(columns=COLS)[list(COLS.values())].dropna(subset=["open", "high", "low", "close"])
    df = df[(df[["open", "high", "low", "close"]] > 0).all(axis=1)]
    df["volume"] = df.volume.fillna(0.0)
    return df[~df.index.duplicated(keep="last")].sort_index()


def _label(idx, tz):
    """Дата на сесията (00:00 UTC) от часовата зона на борсата."""
    if idx.tz is not None:
        idx = idx.tz_convert(tz).tz_localize(None)
    return pd.DatetimeIndex(idx.normalize()).tz_localize("UTC")


class Yahoo:
    def many(self, syms, period, interval):
        raw = yf.download(syms, period=period, interval=interval, group_by="ticker", auto_adjust=False, progress=False, threads=True)
        out = {}
        for s in syms:
            try:
                out[s] = _tidy(raw[s] if isinstance(raw.columns, pd.MultiIndex) else raw)
            except KeyError:
                out[s] = _tidy(None)
        return out

    def futures(self, sym):
        h = _tidy(yf.Ticker(sym).history(period="730d", interval="60m", auto_adjust=False))
        return h.tz_convert("UTC") if len(h) else h

    def stock(self, sym):
        """(дневни, часови, часова зона) за една акция от която и да е борса."""
        t = yf.Ticker(sym)
        d = _tidy(t.history(period="2y", interval="1d", auto_adjust=False))
        h = _tidy(t.history(period="60d", interval="60m", auto_adjust=False))
        tz = str(d.index.tz) if len(d) and d.index.tz is not None else "America/New_York"
        return d, h, tz

    def company(self, sym):
        t = yf.Ticker(sym)
        info = _safe(lambda: t.info, {}) or {}
        inc = _safe(lambda: t.income_stmt)
        annual = []
        if isinstance(inc, pd.DataFrame) and not inc.empty:
            for col in list(inc.columns)[:4][::-1]:
                get = lambda row: clean(inc.at[row, col]) if row in inc.index else None
                annual.append({"year": str(getattr(col, "year", col)), "revenue": get("Total Revenue"),
                               "netIncome": get("Net Income"), "eps": get("Diluted EPS")})
        cal = _safe(lambda: t.calendar, {}) or {}
        ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
        if isinstance(ed, (list, tuple)):
            ed = ed[0] if ed else None
        return {"info": info, "annual": annual, "earningsHistory": _records(_safe(lambda: t.earnings_history)),
                "epsRevisions": _records(_safe(lambda: t.eps_revisions)), "nextEarnings": str(ed)[:10] if ed else None}


def _safe(fn, default=None):
    try:
        r = fn()
        return default if r is None else r
    except Exception:
        return default


def _records(df):
    if not isinstance(df, pd.DataFrame) or df.empty:
        return []
    return [{**{k: clean(v) for k, v in r.items()}, "_idx": str(i)} for i, r in df.iterrows()]


def clean(v):
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, (dt.date, dt.datetime, pd.Timestamp)):
        return v.isoformat()
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        v = v.item()
    return None if isinstance(v, float) and not math.isfinite(v) else v


LAG = pd.Timedelta(minutes=15)      # Yahoo дава последните минути със закъснение; свещ се брои за затворена чак след него


def stock_frames(daily, hourly, tz, now):
    """Подравнява дневни и часови свещи по дата на сесията и маха незатворените."""
    now = now - LAG
    local = now.tz_convert(tz)
    close_passed = local.hour >= 16 if tz == "America/New_York" else local.hour >= 18
    today = pd.Timestamp(local.date(), tz="UTC")
    d = daily.copy()
    d.index = _label(d.index, tz)
    d = d[(d.index < today) | ((d.index == today) & close_passed)]
    d = d[~d.index.duplicated(keep="last")]
    h = hourly.copy()
    days = _label(h.index, tz)
    ok = (h.index + pd.Timedelta(hours=1) <= now) | (days < today) | ((days == today) & close_passed)
    return d, h[ok], days[ok]


def future_frames(h1, now):
    from .strategy import daily_from_hourly, sessions
    h = h1[h1.index + pd.Timedelta(hours=1) + LAG <= now]
    d = daily_from_hourly(h)
    return d, h, sessions(h.index)
