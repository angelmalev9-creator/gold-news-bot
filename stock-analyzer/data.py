"""Достъп до пазарни данни през yfinance (Yahoo Finance), с кратък кеш.

Безплатно, без API ключ. Цените за US акции обикновено са почти в реално
време; за някои европейски борси Yahoo дава данни със закъснение ~15 мин.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import datetime, timezone

import pandas as pd
import yfinance as yf

_cache: dict = {}
_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (now, val)
    return val


def clean(v):
    """Прави стойностите годни за JSON (NaN/inf -> None, numpy -> python)."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except Exception:
            pass
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    return v


def _safe(fn, default=None):
    try:
        r = fn()
        return default if r is None else r
    except Exception:
        return default


# ---------- търсене ----------
def search(q: str):
    def go():
        res = yf.Search(q, max_results=10, news_count=0, lists_count=0,
                        include_cb=False, raise_errors=False)
        out = []
        for it in res.quotes or []:
            if it.get("quoteType") not in ("EQUITY", "ETF"):
                continue
            out.append({
                "symbol": it.get("symbol"),
                "name": it.get("shortname") or it.get("longname") or it.get("symbol"),
                "exchange": it.get("exchDisp") or it.get("exchange"),
                "type": it.get("quoteType"),
            })
        return out
    return cached(("search", q.lower()), 300, go)


# ---------- цена в реално време ----------
def quote(sym: str):
    def go():
        t = yf.Ticker(sym)
        fi = t.fast_info
        last = _safe(lambda: fi["lastPrice"])
        prev = _safe(lambda: fi["regularMarketPreviousClose"]) or _safe(lambda: fi["previousClose"])
        info = info_of(sym, 30)
        state = info.get("marketState")
        ext = None
        if state in ("PRE", "PREPRE") and info.get("preMarketPrice"):
            ext = {"label": "Пре-маркет", "price": info["preMarketPrice"]}
        elif state in ("POST", "POSTPOST", "CLOSED") and info.get("postMarketPrice"):
            ext = {"label": "След затваряне", "price": info["postMarketPrice"]}
        chg = (last - prev) if (last is not None and prev) else None
        return clean({
            "symbol": sym,
            "price": last,
            "prevClose": prev,
            "change": chg,
            "changePct": (chg / prev * 100) if chg is not None else None,
            "dayHigh": _safe(lambda: fi["dayHigh"]),
            "dayLow": _safe(lambda: fi["dayLow"]),
            "volume": _safe(lambda: fi["lastVolume"]),
            "currency": _safe(lambda: fi["currency"]) or info.get("currency"),
            "marketState": state,
            "extended": ext,
            "delayMin": info.get("exchangeDataDelayedBy"),
            "ts": datetime.now(timezone.utc).isoformat(),
        })
    return cached(("quote", sym), 4, go)


def info_of(sym: str, ttl: int = 600) -> dict:
    return cached(("info", sym, ttl), ttl, lambda: _safe(lambda: yf.Ticker(sym).info, {}) or {})


# ---------- история ----------
def history(sym: str, period: str, interval: str):
    def go():
        df = yf.Ticker(sym).history(period=period, interval=interval, auto_adjust=False)
        if df is None or df.empty:
            return []
        intraday = interval.endswith("m") or interval.endswith("h")
        out = []
        for ts, r in df.iterrows():
            if any(pd.isna(r[c]) for c in ("Open", "High", "Low", "Close")):
                continue
            t = int(ts.timestamp()) if intraday else ts.strftime("%Y-%m-%d")
            out.append({"time": t, "open": float(r["Open"]), "high": float(r["High"]),
                        "low": float(r["Low"]), "close": float(r["Close"]),
                        "volume": float(r.get("Volume") or 0)})
        return out
    ttl = 30 if interval in ("1m", "2m", "5m", "15m") else 600
    return cached(("hist", sym, period, interval), ttl, go)


# ---------- новини ----------
def _ts(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc).isoformat()
    return str(v)


def news(sym: str):
    def go():
        raw = _safe(lambda: yf.Ticker(sym).get_news(count=20), []) or []
        out = []
        for a in raw:
            c = a.get("content") or a
            prov = c.get("provider") or {}
            url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or c.get("link")
            title = c.get("title")
            if not title:
                continue
            out.append({
                "title": title,
                "summary": c.get("summary") or c.get("description") or "",
                "publisher": prov.get("displayName") if isinstance(prov, dict) else (c.get("publisher") or ""),
                "url": url,
                "time": _ts(c.get("pubDate") or c.get("providerPublishTime")),
            })
        return out
    return cached(("news", sym), 300, go)


# ---------- всичко нужно за анализа ----------
def _df_to_records(df, limit=None):
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return []
    df = df.copy()
    if limit:
        df = df.head(limit)
    recs = []
    for idx, r in df.iterrows():
        d = {k: clean(v) for k, v in r.items()}
        d["_idx"] = str(idx)
        recs.append(d)
    return recs


def fundamentals(sym: str):
    def go():
        t = yf.Ticker(sym)
        info = info_of(sym)
        daily = history(sym, "2y", "1d")
        inc = _safe(lambda: t.income_stmt)
        annual = []
        if isinstance(inc, pd.DataFrame) and not inc.empty:
            for col in list(inc.columns)[:4][::-1]:
                def g(row):
                    return clean(inc.at[row, col]) if row in inc.index else None
                annual.append({"year": str(getattr(col, "year", col)),
                               "revenue": g("Total Revenue"),
                               "netIncome": g("Net Income"),
                               "eps": g("Diluted EPS")})
        eh = _df_to_records(_safe(lambda: t.earnings_history))
        rec = _df_to_records(_safe(lambda: t.recommendations))
        cal = _safe(lambda: t.calendar, {}) or {}
        ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
        next_earn = None
        if ed:
            try:
                next_earn = str(ed[0] if isinstance(ed, (list, tuple)) else ed)
            except Exception:
                next_earn = None
        eps_rev = _df_to_records(_safe(lambda: t.eps_revisions))
        return {"info": info, "daily": daily, "annual": annual,
                "earningsHistory": eh, "recommendations": rec,
                "nextEarnings": next_earn, "epsRevisions": eps_rev,
                "news": news(sym)}
    return cached(("fund", sym), 600, go)
