"""Индикатори - всички са причинни (ползват само данни до текущия бар включително)."""
import numpy as np
import pandas as pd


def ema(x, n):
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def sma(x, n):
    return x.rolling(n, min_periods=n).mean()


def atr(df, n=14):
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(x, n=14):
    d = x.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def adx(df, n=14):
    up = df.high.diff()
    dn = -df.low.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * pd.Series(pdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * pd.Series(mdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False, min_periods=2 * n).mean()


def efficiency_ratio(x, n):
    ch = (x - x.shift(n)).abs()
    vol = x.diff().abs().rolling(n, min_periods=n).sum()
    return ch / vol.replace(0, np.nan)


def swings(df, k):
    """Фрактални върхове/дъна с k бара от всяка страна. Потвърждават се едва k бара по-късно,
    затова връщаме нивата ИЗМЕСТЕНИ с k бара (известни в момента на потвърждението)."""
    h, l = df.high, df.low
    win = 2 * k + 1
    is_hi = h.rolling(win, center=True).max() == h
    is_lo = l.rolling(win, center=True).min() == l
    sh = h.where(is_hi).shift(k)      # ниво на връх, видимо от бар i+k
    sl = l.where(is_lo).shift(k)
    return sh, sl


def hold(entries, n):
    """Събитиен сигнал (-1/0/1) -> позиция, държана n бара (нов сигнал рестартира брояча)."""
    e = np.asarray(entries, dtype=float)
    out = np.zeros(len(e))
    cur, left = 0.0, 0
    for i in range(len(e)):
        if e[i] != 0 and not np.isnan(e[i]):
            cur, left = e[i], n
        if left > 0:
            out[i] = cur
            left -= 1
        else:
            cur = 0.0
    return out


def state_machine(long_in, short_in, long_out, short_out):
    """Позиция със входни/изходни условия (булеви масиви)."""
    n = len(long_in)
    out = np.zeros(n)
    p = 0.0
    for i in range(n):
        if p > 0 and long_out[i]:
            p = 0.0
        elif p < 0 and short_out[i]:
            p = 0.0
        if long_in[i]:
            p = 1.0
        elif short_in[i]:
            p = -1.0
        out[i] = p
    return out
