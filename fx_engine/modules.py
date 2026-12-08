"""Независимите аналитични модули. Всеки модул е хипотеза от публична литература/практика.

Договор: fn(df, ctx, **params) -> np.array с желана позиция (-1, 0, +1) за всеки бар на своя
интервал, решена при ЗАТВАРЯНЕТО на бара (изпълнява се на следващия H1 бар - виж backtest.py).
ctx = {"sym", "tf", "macro", "cot", "calendar", "other": {sym: df на същия интервал}}.
"""
import numpy as np
import pandas as pd

from . import config as C
from .indicators import (adx, atr, efficiency_ratio, ema, hold, rsi, sma, state_machine, swings)


# ---------------------------------------------------------------- 1. Price Action
def price_action(df, ctx, pattern="engulf", n=6):
    """Обратни свещи (поглъщане / пин бар) в края на движение. Източник: Nison, 'Japanese
    Candlestick Charting Techniques'; Al Brooks, 'Trading Price Action'. Вход в посоката на свещта."""
    o, h, l, c = df.open, df.high, df.low, df.close
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    down_before = c.shift(1) < c.shift(6)
    up_before = c.shift(1) > c.shift(6)
    if pattern == "engulf":
        bull = (c > o) & (o.shift(1) > c.shift(1)) & (c >= o.shift(1)) & (o <= c.shift(1)) & down_before
        bear = (c < o) & (o.shift(1) < c.shift(1)) & (c <= o.shift(1)) & (o >= c.shift(1)) & up_before
    else:  # pin bar при 20-барово дъно/връх
        lw = pd.concat([o, c], axis=1).min(axis=1) - l
        uw = h - pd.concat([o, c], axis=1).max(axis=1)
        bull = (lw > 2 * body) & (lw > 0.6 * rng) & (l <= l.rolling(20).min())
        bear = (uw > 2 * body) & (uw > 0.6 * rng) & (h >= h.rolling(20).max())
    return hold(np.where(bull, 1, np.where(bear, -1, 0)), n)


# ---------------------------------------------------------------- 2. Market Structure
def market_structure(df, ctx, k=3):
    """Break of Structure: затваряне над последния потвърден връх -> бича структура, под последното
    потвърдено дъно -> меча (Dow theory; SMC/ICT 'BOS/CHoCH'). Винаги в пазара."""
    sh, sl = swings(df, k)
    last_hi = sh.ffill()
    last_lo = sl.ffill()
    c = df.close
    up = (c > last_hi).values
    dn = (c < last_lo).values
    return state_machine(up, dn, dn, up)


# ---------------------------------------------------------------- 3. Support & Resistance
def support_resistance(df, ctx, k=3, n=12, tol=0.3):
    """Отскок от ниво с поне 2 потвърдени докосвания (клъстер от фрактални нива). Класическа техника
    (Edwards & Magee). Купува при отхвърляне на подкрепа, продава при отхвърляне на съпротива."""
    sh, sl = swings(df, k)
    a = atr(df, 14).values
    lv = []  # (bar, level)
    shv, slv = sh.values, sl.values
    lo, hi, cl, op = df.low.values, df.high.values, df.close.values, df.open.values
    out = np.zeros(len(df))
    for i in range(len(df)):
        if not np.isnan(shv[i]):
            lv.append((i, shv[i]))
        if not np.isnan(slv[i]):
            lv.append((i, slv[i]))
        if len(lv) > 60:
            lv = lv[-60:]
        if np.isnan(a[i]) or len(lv) < 3:
            continue
        t = tol * a[i]
        levels = np.array([x[1] for x in lv if i - x[0] < 400])
        if len(levels) < 3:
            continue
        # подкрепа: ниво под затварянето, докоснато от ниското на бара, с >=2 нива в клъстера
        near_lo = levels[np.abs(levels - lo[i]) <= t]
        if len(near_lo) >= 2 and cl[i] > near_lo.mean() + t * 0.5 and cl[i] > op[i]:
            out[i] = 1
            continue
        near_hi = levels[np.abs(levels - hi[i]) <= t]
        if len(near_hi) >= 2 and cl[i] < near_hi.mean() - t * 0.5 and cl[i] < op[i]:
            out[i] = -1
    return hold(out, n)


# ---------------------------------------------------------------- 4. Breakouts
def breakout(df, ctx, n=55):
    """Donchian пробив (правилата на 'Костенурките', Richard Dennis / Curtis Faith 'Way of the Turtle'):
    вход при затваряне извън n-барения канал, изход при противоположния n/2 канал."""
    c = df.close
    hi = df.high.rolling(n).max().shift(1)
    lo = df.low.rolling(n).min().shift(1)
    xhi = df.high.rolling(n // 2).max().shift(1)
    xlo = df.low.rolling(n // 2).min().shift(1)
    return state_machine((c > hi).values, (c < lo).values, (c < xlo).values, (c > xhi).values)


# ---------------------------------------------------------------- 5. Momentum
def momentum(df, ctx, lb=60):
    """Time-series momentum (Moskowitz, Ooi, Pedersen 2012, 'Time Series Momentum', JFE):
    знакът на доходността за последните lb бара."""
    r = np.log(df.close).diff(lb)
    return np.sign(r.fillna(0)).values


# ---------------------------------------------------------------- 6. Trend
def trend(df, ctx, fast=50, slow=200, adx_min=20):
    """Пресичане на EMA с ADX филтър (Wilder 1978; класически трендови системи).
    Вход само при ADX > adx_min, изход при обратно пресичане."""
    f, s = ema(df.close, fast), ema(df.close, slow)
    ad = adx(df, 14)
    up = ((f > s) & (ad > adx_min)).values
    dn = ((f < s) & (ad > adx_min)).values
    return state_machine(up, dn, (f < s).values, (f > s).values)


# ---------------------------------------------------------------- 7. Mean Reversion
def mean_reversion(df, ctx, kind="rsi2", z=2.0):
    """RSI(2) на Larry Connors ('Short Term Trading Strategies That Work', 2008) с филтър SMA200,
    или връщане към средната от Bollinger лентите (John Bollinger)."""
    c = df.close
    if kind == "rsi2":
        r = rsi(c, 2)
        m200, m5 = sma(c, 200), sma(c, 5)
        return state_machine(((r < 10) & (c > m200)).values, ((r > 90) & (c < m200)).values,
                             (c > m5).values, (c < m5).values)
    m, sd = sma(c, 20), c.rolling(20).std()
    zz = (c - m) / sd
    return state_machine((zz < -z).values, (zz > z).values, (zz > 0).values, (zz < 0).values)


# ---------------------------------------------------------------- 8. Volume
def volume(df, ctx, mode="follow", n=6):
    """Тиков обем (на форекс няма централен обем - Dukascopy дава брой тикове, който е приблизителен
    заместител). Бар с обем > 2x средния и тяло > 1 ATR: следва посоката ('усилие = резултат', Wyckoff)
    или я обръща (изтощение / 'climax')."""
    v = df.volume
    rel = v / v.rolling(50).mean()
    a = atr(df, 14)
    body = df.close - df.open
    big = (rel > 2) & (body.abs() > a.shift(1))
    d = np.sign(body).where(big, 0).fillna(0).values
    if mode == "fade":
        d = -d
    return hold(d, n)


# ---------------------------------------------------------------- 9. Liquidity
def liquidity(df, ctx, n=6, lb=24):
    """Liquidity sweep (ICT/SMC 'stop hunt'): цената минава над последния lb-барен връх (там стоят
    стоповете) и затваря обратно под него -> продажба; огледално за дъното."""
    hi = df.high.rolling(lb).max().shift(1)
    lo = df.low.rolling(lb).min().shift(1)
    c = df.close
    short = (df.high > hi) & (c < hi)
    long_ = (df.low < lo) & (c > lo)
    return hold(np.where(long_, 1, np.where(short, -1, 0)), n)


# ---------------------------------------------------------------- 10. Fundamental (лихви)
def _rate(macro, cur):
    for k in (f"rate3m_{cur}", f"rate10y_{cur}"):
        if macro.get(k) is not None and len(macro[k]) > 24:
            return macro[k]
    return None


def fundamental(df, ctx, kind="carry", lb=3):
    """Лихвен диференциал (uncovered interest parity пъзел; Lustig & Verdelhan; 'carry trade'):
      carry  - дълго във валутата с по-висока лихва;
      change - в посоката на промяната на диференциала за lb месеца (очаквания за централните банки).
    За злато/сребро/Nasdaq: обратно на промяната на 10-годишната реална лихва (TIPS)."""
    s = C.SYMBOLS[ctx["sym"]]
    macro = ctx["macro"]
    idx = df.index
    if s["base"] in ("XAU", "XAG", "NDX"):
        rr = macro.get("real10y")
        if rr is None:
            return np.zeros(len(df))
        rr = rr.reindex(idx, method="ffill")
        d = rr - rr.shift(lb * 21)
        return (-np.sign(d)).fillna(0).values
    rb, rq = _rate(macro, s["base"]), _rate(macro, s["quote"])
    if rb is None or rq is None:
        return np.zeros(len(df))
    diff = (rb.reindex(idx, method="ffill") - rq.reindex(idx, method="ffill"))
    if kind == "carry":
        return np.sign(diff).fillna(0).values
    d = diff - diff.shift(lb * 21)
    return np.sign(d.where(d.abs() > 0.05, 0)).fillna(0).values


# ---------------------------------------------------------------- 11. COT позициониране
def cot(df, ctx, kind="contrarian", zmax=1.5):
    """Позиции на спекулантите (CFTC Commitments of Traders, non-commercial):
      contrarian - срещу крайното позициониране (z-score за 3 години > zmax), Briese 'The Commitments of Traders Bible';
      trend      - в посоката на 4-седмичната промяна в нетната позиция."""
    s = C.SYMBOLS[ctx["sym"]]
    cur, sign = (s["base"], 1) if s["base"] != "USD" else (s["quote"], -1)
    net = ctx["cot"].get(cur)
    if net is None or len(net) < 60:
        return np.zeros(len(df))
    if kind == "contrarian":
        z = (net - net.rolling(156, min_periods=52).mean()) / net.rolling(156, min_periods=52).std()
        sig = pd.Series(np.where(z > zmax, -1, np.where(z < -zmax, 1, 0)), index=net.index)
    else:
        sig = np.sign(net.diff(4))
    return (sign * sig.reindex(df.index, method="ffill")).fillna(0).values


# ---------------------------------------------------------------- 12. Новини (икономически календар)
_INVERSE = ("unemployment", "jobless", "claims", "claimant")
_CUR_SIGN = {  # как поскъпването на валутата движи инструмента
    "EURUSD": {"EUR": 1, "USD": -1}, "GBPUSD": {"GBP": 1, "USD": -1}, "USDJPY": {"USD": 1, "JPY": -1},
    "AUDUSD": {"AUD": 1, "USD": -1}, "USDCAD": {"USD": 1, "CAD": -1}, "XAUUSD": {"USD": -1},
    "XAGUSD": {"USD": -1}, "NAS100": {},
}


def _num(x):
    x = (x or "").strip().replace("%", "").replace(",", "")
    mult = 1.0
    if x[-1:] in "KMBT" and x:
        mult = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}[x[-1]]
        x = x[:-1]
    try:
        return float(x) * mult
    except ValueError:
        return None


def news(df, ctx, mode="follow", n=4):
    """Изненада в икономическите данни (actual - forecast) от календара на Forex Factory.
    Решението е при затварянето на часа, в който е новината (изпълнение на следващия час: реалистично
    за скрипт, а не за HFT). 'follow' = в посоката на изненадата (post-announcement drift,
    Andersen et al. 2003), 'fade' = срещу първоначалната реакция."""
    m = _CUR_SIGN[ctx["sym"]]
    out = pd.Series(0.0, index=df.index)
    for e in ctx["calendar"]:
        if e.get("impact") != "high" or e.get("cur") not in m:
            continue
        a, f = _num(e.get("actual")), _num(e.get("forecast"))
        if a is None or f is None or a == f:
            continue
        sur = 1 if a > f else -1
        if any(w in e["name"].lower() for w in _INVERSE):
            sur = -sur
        t = pd.Timestamp(e["t"], unit="s", tz="UTC").floor("1h")
        if t in out.index:
            out[t] += sur * m[e["cur"]]
    sig = np.sign(out.values)
    if mode == "fade":
        sig = -sig
    return hold(sig, n)


# ---------------------------------------------------------------- 13. Корелации (relative value)
PARTNER = {"EURUSD": ("GBPUSD", 1), "GBPUSD": ("EURUSD", 1), "AUDUSD": ("USDCAD", -1), "USDCAD": ("AUDUSD", -1),
           "XAUUSD": ("XAGUSD", 1), "XAGUSD": ("XAUUSD", 1), "USDJPY": ("NAS100", 1), "NAS100": ("USDJPY", 1)}


def correlation(df, ctx, z_in=2.0, win=200):
    """Статистически арбитраж между силно корелирани инструменти (Gatev, Goetzmann, Rouwenhorst 2006,
    'Pairs Trading'): отклонение на остатъка log(P) - beta*log(P_партньор) > z_in сигми -> връщане.
    Търгува се само собственият инструмент."""
    p, sgn = PARTNER[ctx["sym"]]
    o = ctx["other"].get(p)
    if o is None:
        return np.zeros(len(df))
    x = np.log(df.close)
    y = sgn * np.log(o.close.reindex(df.index).ffill())
    rx, ry = x.diff(), y.diff()
    beta = (rx.rolling(win * 3).cov(ry) / ry.rolling(win * 3).var()).clip(-3, 3)
    spread = x - beta * y
    # остатъкът се стандартизира с минали стойности на същия beta (без поглед напред)
    zz = (spread - spread.rolling(win).mean()) / spread.rolling(win).std()
    return state_machine((zz < -z_in).values, (zz > z_in).values, (zz > -0.3).values, (zz < 0.3).values)


# ---------------------------------------------------------------- 0. Контрола: случайни входове
def random_entries(df, ctx, n=12, p=0.02, seed=7):
    """Контролна група: случайни входове със същия порядък на честота. Трябва да губи ~разходите.
    Ако системата 'хареса' този модул, значи валидацията е сбъркана."""
    rng = np.random.default_rng(seed + sum(map(ord, ctx["sym"])))
    e = rng.random(len(df))
    d = np.where(e < p / 2, 1, np.where(e > 1 - p / 2, -1, 0))
    return hold(d, n)


# ------------------------------------------------------------------ регистър
# name -> (функция, семейство (BG), интервали, решетка от параметри)
MODULES = {
    "price_action": (price_action, "Price Action", ["H1", "H4", "D1"],
                     [dict(pattern="engulf", n=6), dict(pattern="pin", n=6), dict(pattern="engulf", n=12)]),
    "market_structure": (market_structure, "Пазарна структура", ["H1", "H4", "D1"], [dict(k=2), dict(k=3), dict(k=5)]),
    "support_resistance": (support_resistance, "Подкрепа и съпротива", ["H1", "H4", "D1"],
                           [dict(n=6), dict(n=12), dict(n=24)]),
    "breakout": (breakout, "Пробиви", ["H1", "H4", "D1"], [dict(n=20), dict(n=55), dict(n=100)]),
    "momentum": (momentum, "Моментум", ["H1", "H4", "D1"], [dict(lb=20), dict(lb=60), dict(lb=120)]),
    "trend": (trend, "Тренд", ["H1", "H4", "D1"],
              [dict(fast=20, slow=50), dict(fast=50, slow=200), dict(fast=10, slow=30)]),
    "mean_reversion": (mean_reversion, "Връщане към средното", ["H1", "H4", "D1"],
                       [dict(kind="rsi2"), dict(kind="bb", z=2.0), dict(kind="bb", z=2.5)]),
    "volume": (volume, "Обем (тиков)", ["H1", "H4"],
               [dict(mode="follow", n=6), dict(mode="fade", n=6), dict(mode="follow", n=12)]),
    "liquidity": (liquidity, "Ликвидност (sweep)", ["H1", "H4"],
                  [dict(n=6, lb=24), dict(n=12, lb=24), dict(n=6, lb=72)]),
    "fundamental": (fundamental, "Фундамент (лихви)", ["D1"],
                    [dict(kind="carry"), dict(kind="change", lb=3), dict(kind="change", lb=1)]),
    "cot": (cot, "COT позициониране", ["D1"], [dict(kind="contrarian", zmax=1.5), dict(kind="contrarian", zmax=2.0),
                                              dict(kind="trend")]),
    "news": (news, "Икономически новини", ["H1"], [dict(mode="follow", n=4), dict(mode="fade", n=4),
                                                   dict(mode="follow", n=12)]),
    "correlation": (correlation, "Валутни корелации", ["H1", "H4", "D1"],
                    [dict(z_in=2.0), dict(z_in=2.5), dict(z_in=1.5)]),
    "random": (random_entries, "Контрола (случайно)", ["H1"], [dict(n=12)]),
}


def pkey(params):
    return ",".join(f"{k}={v}" for k, v in params.items())
