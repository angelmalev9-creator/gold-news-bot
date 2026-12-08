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


SESSION_TZ = "America/New_York"   # форекс денят свършва в 17:00 Ню Йорк (22:00 UTC зимно / 21:00 UTC лятно време)


def _session_clock(idx):
    """Стенно време, изместено така, че 17:00 Ню Йорк = 00:00 (без UTC отместване, без проблеми с DST)."""
    return (idx.tz_convert(SESSION_TZ) + pd.Timedelta(hours=7)).tz_localize(None)


def session_day(idx):
    """Търговският ден на всеки бар (етикет = датата в 00:00 UTC). Неделя 22:00 UTC -> понеделник.
    Версия 2 ползваше календарни UTC дни: неделните 2 часа ставаха отделна "дневна свещ" (569 такива)."""
    return pd.DatetimeIndex(_session_clock(idx).normalize()).tz_localize("UTC")


def resample(h1, tf):
    """H1 -> H4/D1 по търговски сесии (както при брокерите със сървър GMT+2/+3): D1 = 17:00-17:00 Ню Йорк,
    H4 = 4-часови блокове от началото на сесията. Колоната t_last = последният H1 бар в свещта: решението
    на свещта се знае при неговото затваряне (виж to_h1)."""
    if tf == "H1":
        return h1
    clk = _session_clock(h1.index)
    if tf == "D1":
        key = pd.DatetimeIndex(clk.normalize()).tz_localize("UTC")
    else:
        hours = int(pd.Timedelta(C.TIMEFRAMES[tf]) / pd.Timedelta("1h"))
        key = pd.DatetimeIndex(clk.floor(f"{hours}h"))
    x = h1.assign(_t=h1.index)
    g = x.groupby(key.values)
    agg = g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                volume=("volume", "sum"), spread=("spread", "mean"), t_first=("_t", "first"), t_last=("_t", "last"))
    if tf == "D1":
        agg.index = pd.DatetimeIndex(agg.index).tz_localize("UTC") if pd.DatetimeIndex(agg.index).tz is None else agg.index
    else:
        agg.index = pd.DatetimeIndex(agg["t_first"])          # етикет = началото на свещта (UTC)
    agg.index.name = "time"
    # последната свещ още се образува (напр. D1 в 15:00 UTC) -> не съществува за решенията. Без това paper
    # ботът би търгувал по половин дневна свещ, а бектестът - по цялата (несъответствие и поглед напред).
    span = pd.Timedelta("24h") if tf == "D1" else pd.Timedelta(C.TIMEFRAMES[tf])
    last_key = pd.Timestamp(clk.normalize()[-1]) if tf == "D1" else pd.Timestamp(clk.floor(f"{int(span / pd.Timedelta('1h'))}h")[-1])
    if pd.Timestamp(clk[-1]) + pd.Timedelta("1h") < last_key + span:
        agg = agg.iloc[:-1]
    agg = agg.dropna(subset=["open"])
    agg = agg[agg.volume > 0]
    return agg.drop(columns=["t_first"])


def tf_delta(tf):
    return pd.Timedelta(C.TIMEFRAMES[tf])


def last_h1(tf_index, tf, t_last=None):
    """H1 барът, при чието затваряне се знае решението на свещта от интервал tf."""
    if tf == "H1":
        return tf_index
    if t_last is not None:
        t = pd.DatetimeIndex(t_last)
        return t.tz_localize("UTC") if t.tz is None else t
    return tf_index + tf_delta(tf) - pd.Timedelta("1h")


def to_h1(sig, tf, h1_index, t_last=None):
    """Сигнал на по-голям интервал -> H1 решетка. Решението на свещта се знае едва при затварянето на
    последния ѝ H1 бар (t_last), затова го местим дотам (без поглед в бъдещето)."""
    if tf == "H1":
        return sig.reindex(h1_index).fillna(0.0)
    s = sig.copy()
    s.index = last_h1(sig.index, tf, t_last)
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
