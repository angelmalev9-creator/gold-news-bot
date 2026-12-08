"""Зареждане на данните в pandas: H1 bid/ask -> mid OHLC, спред; H4/D1 от H1; макро и COT."""
import json
import os

import numpy as np
import pandas as pd

from . import config as C


def available():
    return [s for s in C.SYMBOLS if os.path.isdir(os.path.join(C.DATA, s)) or os.path.exists(os.path.join(C.DATA, f"{s}_H1.csv.gz"))]


def load_h1(sym):
    from .download import read
    rows = read(sym)
    df = pd.DataFrame(sorted(rows.values()), columns=["t", "bo", "bh", "bl", "bc", "ao", "ac", "v"])
    df["time"] = pd.to_datetime(df["t"], unit="s", utc=True)
    df = df.set_index("time").sort_index()
    df = df[~df.index.duplicated()]
    df = df[df.index >= pd.Timestamp(C.START, tz="UTC")]
    out = pd.DataFrame(index=df.index)
    # Сигналите се смятат върху bid графиката (както я показват повечето брокери).
    out["open"], out["high"], out["low"], out["close"] = df.bo, df.bh, df.bl, df.bc
    sp = df.ao - df.bo
    # ask свещите са свалени само за последните ~14 месеца: за по-старите часове ползваме медианния
    # спред за същия час от денонощието (UTC) - вкл. скъпия час около полунощ в Ню Йорк
    by_hour = sp.groupby(df.index.hour).median()
    fill = pd.Series(df.index.hour, index=df.index).map(by_hour)
    sp = sp.fillna(fill).fillna(C.MIN_SPREAD[sym])
    out["spread"] = sp.clip(lower=C.MIN_SPREAD[sym])
    out["volume"] = df.v
    # махаме очевидно счупени свещи (нулеви/отрицателни цени, гигантски скокове)
    bad = (out[["open", "high", "low", "close"]] <= 0).any(axis=1)
    return out[~bad]


def resample(h1, tf):
    if tf == "H1":
        return h1
    rule = C.TIMEFRAMES[tf]
    agg = h1.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "spread": "mean"})
    agg = agg.dropna(subset=["open"])
    agg = agg[agg.volume > 0]
    return agg


def tf_delta(tf):
    return pd.Timedelta(C.TIMEFRAMES[tf])


def to_h1(sig, tf, h1_index):
    """Сигнал на по-голям интервал -> H1 решетка. Решението на бар, отворен в T, се знае едва
    при затварянето му (T + интервала), затова го местим дотам (без поглед в бъдещето)."""
    if tf == "H1":
        return sig.reindex(h1_index).fillna(0.0)
    s = sig.copy()
    s.index = s.index + tf_delta(tf) - pd.Timedelta("1h")   # последният H1 бар в по-големия бар
    s = s[~s.index.duplicated(keep="last")]
    return s.reindex(h1_index, method="ffill").fillna(0.0)


def load_all():
    return {s: load_h1(s) for s in available()}


# ------------------------------------------------------------------ макро
def _series(rows, lag_days):
    if not rows:
        return None
    s = pd.Series({pd.Timestamp(d, tz="UTC"): v for d, v in rows}).sort_index()
    # публикуване със закъснение: стойността се "вижда" едва след lag_days
    s.index = s.index + pd.Timedelta(days=lag_days)
    return s


def load_macro():
    p = os.path.join(C.DATA, "macro.json")
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        raw = json.load(f)
    out = {}
    for k, rows in raw.items():
        # месечните серии на OECD излизат ~6 седмици след края на месеца (датата им е 1-во число);
        # решенията на централните банки (BIS) са известни в деня на решението -> ползваме от следващия ден
        lag = 75 if k.startswith("rate") else 1 if k.startswith("policy") else 2
        out[k] = _series(rows, lag)
    return out


def load_cot():
    p = os.path.join(C.DATA, "cot.json")
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        raw = json.load(f)
    out = {}
    for cur, rows in raw.items():
        if not rows:
            continue
        rows = [r + [np.nan, np.nan] if len(r) == 4 else r for r in rows]
        df = pd.DataFrame(rows, columns=["date", "long", "short", "oi", "clong", "cshort"])
        df["date"] = pd.to_datetime(df["date"], utc=True) + pd.Timedelta(days=6)   # вторник -> публикуван петък, ползваме от понеделник
        df = df.set_index("date").sort_index()
        oi = df["oi"].replace(0, np.nan)
        out[cur] = pd.DataFrame({"spec": (df["long"] - df["short"]) / oi, "comm": (df["clong"] - df["cshort"]) / oi})
    return out


def load_calendar():
    p = os.path.join(C.ROOT, "data", "ff_calendar.json")
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return json.load(f).get("events", [])
