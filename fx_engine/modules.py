"""Независимите аналитични модули (версия 2, след одита - виж fx_engine/AUDIT.md).

Всеки модул е хипотеза от публичен източник. Модулът връща ЕДНО от двете:
  * масив позиции (-1/0/+1) на своя интервал, решени при затварянето на бара (позиционни модули);
  * dict "сделки": entry (-1/0/+1), stop, target (цени), max_bars (брой бара на интервала),
    по желание exit_long/exit_short (булеви, изход при затваряне). Изпълнението е в streams.py.
ctx = {"sym", "tf", "macro", "cot", "calendar", "other": {sym: df на същия интервал}}.

METHOD[name] описва какво точно е реализирано, колко вярно е спрямо източника и какво е опростено.
"""
import numpy as np
import pandas as pd

from . import config as C
from .data import session_day
from .indicators import adx, atr, ema, efficiency_ratio, hold, rsi, sma, state_machine, swings

NAN = np.nan


def _bracket(df, long_, short_, stop_long, stop_short, rr, max_bars):
    """Вход в посоката на сигнала, стоп зад структурата, цел = rr x риска (класическото управление)."""
    c = df.close.values
    e = np.where(long_, 1.0, np.where(short_, -1.0, 0.0))
    stop = np.where(e > 0, stop_long, np.where(e < 0, stop_short, NAN))
    risk = np.abs(c - stop)
    tgt = np.where(e > 0, c + rr * risk, np.where(e < 0, c - rr * risk, NAN))
    bad = (risk <= 0) | np.isnan(risk)
    e[bad & (e != 0)] = 0
    return {"entry": e, "stop": stop, "target": tgt, "max_bars": max_bars}


# ---------------------------------------------------------------- 1. Price Action
def price_action(df, ctx, pattern="pin", context="trend", rr=2.0):
    """Свещни модели (Nison 1991; Al Brooks 'Trading Price Action'). Пин бар: опашка > 2/3 от бара и
    > 2 тела; поглъщане: тялото поглъща предходното обратно тяло.
    context='trend': само по посоката на тренда (цена спрямо EMA(50), наклон на EMA(50)) и при отдръпване
    до 10-барово дъно/връх - "with-trend signal bar at a pullback" на Brooks.
    context='reversal': обратен модел на 20-барова крайност.
    Стоп зад края на сигналния бар (+0.1 ATR), цел rr x риска, таван 20 бара."""
    o, h, l, c = df.open, df.high, df.low, df.close
    body = (c - o).abs()
    rng = (h - l).replace(0, NAN)
    lo_b = pd.concat([o, c], axis=1).min(axis=1)
    hi_b = pd.concat([o, c], axis=1).max(axis=1)
    a = atr(df, 14)
    if pattern == "pin":
        bull = ((lo_b - l) > 2 * body) & ((lo_b - l) > 0.66 * rng)
        bear = ((h - hi_b) > 2 * body) & ((h - hi_b) > 0.66 * rng)
    else:
        bull = (c > o) & (o.shift(1) > c.shift(1)) & (c >= o.shift(1)) & (o <= c.shift(1)) & (body > 0.5 * a)
        bear = (c < o) & (o.shift(1) < c.shift(1)) & (c <= o.shift(1)) & (o >= c.shift(1)) & (body > 0.5 * a)
    if context == "trend":
        e50 = ema(c, 50)
        up = (c > e50) & (e50 > e50.shift(10))
        dn = (c < e50) & (e50 < e50.shift(10))
        bull &= up & (l <= l.rolling(10).min())
        bear &= dn & (h >= h.rolling(10).max())
    else:
        bull &= l <= l.rolling(20).min()
        bear &= h >= h.rolling(20).max()
    return _bracket(df, bull.values, bear.values, (l - 0.1 * a).values, (h + 0.1 * a).values, rr, 20)


# ---------------------------------------------------------------- 2. Market Structure
def market_structure(df, ctx, k=3):
    """Теория на Дау / пазарна структура: възходящ тренд = последните два потвърдени върха и дъна
    се покачват (HH + HL); низходящ = LH + LL. Вход при потвърждаване на структурата, изход при
    затваряне под последното по-високо дъно (за дълга) - т.е. счупване на структурата (CHoCH)."""
    sh, sl = swings(df, k)
    h1v = sh.ffill()
    h0v = sh.dropna().shift(1).reindex(df.index).ffill()
    l1v = sl.ffill()
    l0v = sl.dropna().shift(1).reindex(df.index).ffill()
    c = df.close
    up = (h1v > h0v) & (l1v > l0v) & (c > l1v)
    dn = (h1v < h0v) & (l1v < l0v) & (c < h1v)
    return state_machine(up.values, dn.values, (c < l1v).values, (c > h1v).values)


# ---------------------------------------------------------------- 3. Support & Resistance
def support_resistance(df, ctx, k=3, rr=2.0):
    """Зони подкрепа/съпротива (Edwards & Magee): зона = поне 2 потвърдени фрактални върха/дъна в
    рамките на 0.5 ATR, докоснати в различни моменти (>= 10 бара разлика), от последните 300 бара.
    Вход: цената идва в зоната отвън, затваря обратно извън нея със свещ в посоката на отскока
    (отхвърляне). Стоп зад зоната (+0.25 ATR), цел rr x риска, таван 30 бара."""
    sh, sl = swings(df, k)
    a = atr(df, 14).values
    shv, slv = sh.values, sl.values
    lo, hi, cl, op = df.low.values, df.high.values, df.close.values, df.open.values
    n = len(df)
    ent = np.zeros(n)
    stl = np.full(n, NAN)
    sts = np.full(n, NAN)
    pts = []          # (бар, ниво)
    last_sig = -99
    for i in range(1, n):
        if not np.isnan(shv[i]):
            pts.append((i - k, shv[i]))
        if not np.isnan(slv[i]):
            pts.append((i - k, slv[i]))
        pts = [p for p in pts if i - p[0] <= 300]
        if np.isnan(a[i]) or len(pts) < 2 or i - last_sig < 10:
            continue
        tol = 0.5 * a[i]
        arr = np.array(pts)
        # подкрепа: нива под предишното затваряне, ударени от ниското на текущия бар
        cand = arr[(arr[:, 1] < cl[i - 1]) & (np.abs(arr[:, 1] - lo[i]) <= tol)]
        if len(cand) >= 2 and cand[:, 0].max() - cand[:, 0].min() >= 10:
            top, bot = cand[:, 1].max(), cand[:, 1].min()
            if cl[i] > top and cl[i] > op[i] and bot - lo[i] < tol:
                ent[i], stl[i], last_sig = 1, bot - 0.25 * a[i], i
                continue
        cand = arr[(arr[:, 1] > cl[i - 1]) & (np.abs(arr[:, 1] - hi[i]) <= tol)]
        if len(cand) >= 2 and cand[:, 0].max() - cand[:, 0].min() >= 10:
            top, bot = cand[:, 1].max(), cand[:, 1].min()
            if cl[i] < bot and cl[i] < op[i] and hi[i] - top < tol:
                ent[i], sts[i], last_sig = -1, top + 0.25 * a[i], i
    return _bracket(df, ent > 0, ent < 0, stl, sts, rr, 30)


# ---------------------------------------------------------------- 4. Breakouts
def breakout(df, ctx, n=20, x=10):
    """Правилата на 'Костенурките' (Curtis Faith, 'Way of the Turtle'): вход при пробив на n-барения
    връх/дъно, изход при противоположния x-барен канал, защитен стоп 2N (N = ATR(20)).
    Система 1 = 20/10, Система 2 = 55/20 (дневни бари - оригиналът; H1/H4 са адаптация)."""
    c = df.close
    hi = df.high.rolling(n).max().shift(1)
    lo = df.low.rolling(n).min().shift(1)
    xhi = df.high.rolling(x).max().shift(1)
    xlo = df.low.rolling(x).min().shift(1)
    N = atr(df, 20)
    long_ = (c > hi).values
    short_ = (c < lo).values
    out = _bracket(df, long_, short_, (c - 2 * N).values, (c + 2 * N).values, 0, 0)
    out["target"] = np.full(len(df), NAN)
    out["exit_long"] = (c < xlo).values
    out["exit_short"] = (c > xhi).values
    return out


# ---------------------------------------------------------------- 5. Momentum
def momentum(df, ctx, lb=252):
    """Time-series momentum (Moskowitz, Ooi, Pedersen 2012, JFE): позиция = знакът на доходността за
    последните lb дни (12 месеца в оригинала), ребалансиране веднъж месечно, размер по волатилност."""
    r = np.log(df.close).diff(lb)
    sig = np.sign(r.fillna(0))
    # последен работен ден на месеца - по календара (а не по следващия бар, което би било поглед напред)
    nxt = df.index + pd.offsets.BDay(1)
    month_end = np.asarray(nxt.month != df.index.month)
    s = sig.where(month_end).ffill().fillna(0)
    return s.values


# ---------------------------------------------------------------- 6. Trend
def trend(df, ctx, fast=50, slow=200, adx_min=20):
    """Пресичане на експоненциални средни с ADX филтър (Wilder 1978). Вход само при ADX > adx_min,
    изход при обратно пресичане. Класическа трендова система."""
    f, s = ema(df.close, fast), ema(df.close, slow)
    ad = adx(df, 14)
    up = ((f > s) & (ad > adx_min)).values
    dn = ((f < s) & (ad > adx_min)).values
    return state_machine(up, dn, (f < s).values, (f > s).values)


# ---------------------------------------------------------------- 7. Mean Reversion
def mean_reversion(df, ctx, kind="rsi2", lvl=10, z=2.0):
    """RSI(2) на Larry Connors ('Short Term Trading Strategies That Work', 2008): купува при RSI(2) < lvl
    над SMA(200), излиза при затваряне над SMA(5); огледално за къси. Bollinger (20, z): вход извън
    лентата, изход при средната."""
    c = df.close
    if kind == "rsi2":
        r = rsi(c, 2)
        m200, m5 = sma(c, 200), sma(c, 5)
        return state_machine(((r < lvl) & (c > m200)).values, ((r > 100 - lvl) & (c < m200)).values,
                             (c > m5).values, (c < m5).values)
    m, sd = sma(c, 20), c.rolling(20).std()
    zz = (c - m) / sd
    return state_machine((zz < -z).values, (zz > z).values, (zz > 0).values, (zz < 0).values)


# ---------------------------------------------------------------- 8. Volume
def volume(df, ctx, mode="climax", rr=2.0):
    """Wyckoff: 'climax' = кулминация на продажбите/покупките - бар с тиков обем > 2.5x средния (50),
    обхват > 1.5 ATR, на 20-барово дъно/връх, затваря в горната/долната половина -> обрат.
    'effort' = 'усилие = резултат': голям обем + голямо тяло в посоката на бара -> продължение.
    Стоп зад края на бара, цел rr x риска. На форекс няма централен обем: Dukascopy дава тиков обем
    на един доставчик - приблизителен заместител."""
    v = df.volume
    rel = v / v.rolling(50).mean()
    a = atr(df, 14)
    o, h, l, c = df.open, df.high, df.low, df.close
    rng = h - l
    if mode == "climax":
        big = (rel > 2.5) & (rng > 1.5 * a.shift(1))
        long_ = big & (l <= l.rolling(20).min()) & (c > l + 0.5 * rng)
        short_ = big & (h >= h.rolling(20).max()) & (c < h - 0.5 * rng)
    else:
        big = (rel > 2) & ((c - o).abs() > a.shift(1))
        long_ = big & (c > o)
        short_ = big & (c < o)
    return _bracket(df, long_.values, short_.values, (l - 0.1 * a).values, (h + 0.1 * a).values, rr, 20)


# ---------------------------------------------------------------- 9. Liquidity
def liquidity(df, ctx, kind="pdhl", rr=2.0):
    """ICT / Smart Money 'liquidity sweep': стоповете стоят над предишния дневен връх (PDH) и под
    предишното дневно дъно (PDL), или над/под азиатската сесия. Цената ги "обира" и затваря обратно
    в диапазона -> вход срещу пробива, само в Лондон/Ню Йорк (07-16 UTC). Стоп зад крайността на
    обира, цел rr x риска, таван 24 бара. kind='range' = общ вариант с 20-барова крайност."""
    h, l, c = df.high, df.low, df.close
    a = atr(df, 14)
    if kind == "range" or ctx["tf"] != "H1":
        hi = h.rolling(20).max().shift(1)
        lo = l.rolling(20).min().shift(1)
        sess = pd.Series(True, index=df.index)
    else:
        day = session_day(df.index)          # търговският ден (17:00 Ню Йорк), както при брокерите
        if kind == "pdhl":
            dh = h.groupby(day).max()
            dl = l.groupby(day).min()
            hi = pd.Series(day.map(dh.shift(1)), index=df.index)
            lo = pd.Series(day.map(dl.shift(1)), index=df.index)
        else:   # азиатска сесия 00-06 UTC
            asia = df.index.hour < 6
            ah = h.where(asia).groupby(day).max()
            al = l.where(asia).groupby(day).min()
            hi = pd.Series(day.map(ah), index=df.index).where(~asia)
            lo = pd.Series(day.map(al), index=df.index).where(~asia)
        hr = df.index.hour
        sess = pd.Series((hr >= 7) & (hr < 16), index=df.index)
    swept_hi = (h > hi) & (c < hi) & sess
    swept_lo = (l < lo) & (c > lo) & sess
    # първият обир за деня/диапазона
    return _bracket(df, swept_lo.values, swept_hi.values, (l - 0.1 * a).values, (h + 0.1 * a).values, rr, 24)


# ---------------------------------------------------------------- 10. Fundamental (лихви)
def _rate(macro, cur):
    for k in (f"policy_{cur}", f"rate3m_{cur}", f"rate10y_{cur}"):
        if macro.get(k) is not None and len(macro[k]) > 5:
            return macro[k]
    return None


def fundamental(df, ctx, kind="carry", lb=3):
    """Лихвен диференциал между централните банки (BIS, дневни решения; резервно OECD месечни):
      carry  - дълго във валутата с по-висока лихва (Lustig, Roussanov, Verdelhan 2011 - тук по двойки);
      change - в посоката на промяната на диференциала за lb месеца (цикъл на централните банки).
    За злато, сребро и Nasdaq: обратно на промяната на 10-годишната реална лихва (TIPS; Erb & Harvey 2013)."""
    s = C.SYMBOLS[ctx["sym"]]
    macro = ctx["macro"]
    idx = df.index
    if s["base"] in ("XAU", "XAG", "NDX"):
        rr = macro.get("real10y")
        if rr is None:
            return np.zeros(len(df))
        rr = rr[~rr.index.duplicated()].reindex(idx, method="ffill")
        d = rr - rr.shift(lb * 21)
        return (-np.sign(d.where(d.abs() > 0.1, 0))).fillna(0).values
    rb, rq = _rate(macro, s["base"]), _rate(macro, s["quote"])
    if rb is None or rq is None:
        return np.zeros(len(df))
    rb, rq = rb[~rb.index.duplicated()], rq[~rq.index.duplicated()]
    diff = (rb.reindex(idx, method="ffill") - rq.reindex(idx, method="ffill"))
    if kind == "carry":
        return np.sign(diff.where(diff.abs() > 0.25, 0)).fillna(0).values
    d = diff - diff.shift(lb * 21)
    return np.sign(d.where(d.abs() > 0.1, 0)).fillna(0).values


# ---------------------------------------------------------------- 11. COT позициониране
def cot(df, ctx, kind="index", hi=80):
    """CFTC Commitments of Traders (публикуван в петък за вторник; ползваме от понеделник).
      index - COT индекс на търговците (commercials) по Stephen Briese ('The Commitments of Traders Bible'):
              (нетна позиция - мин) / (макс - мин) за 3 години; > hi -> бичи, < 100-hi -> мечи (търговците
              са "умните пари" и купуват на дъното);
      spec  - срещу крайното позициониране на спекулантите (non-commercial), същия индекс."""
    s = C.SYMBOLS[ctx["sym"]]
    cur, sign = (s["base"], 1) if s["base"] != "USD" else (s["quote"], -1)
    d = ctx["cot"].get(cur)
    if d is None or len(d) < 60:
        return np.zeros(len(df))
    x = d["comm"] if kind == "index" else -d["spec"]
    if x.isna().all():
        return np.zeros(len(df))
    mn, mx = x.rolling(156, min_periods=104).min(), x.rolling(156, min_periods=104).max()
    ix = 100 * (x - mn) / (mx - mn).replace(0, NAN)
    sig = pd.Series(np.where(ix > hi, 1, np.where(ix < 100 - hi, -1, 0)), index=x.index)
    sig = sig.where(~ix.isna(), 0)
    sig = sig[~sig.index.duplicated()]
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
    """Изненада в икономическите данни (actual - forecast; Forex Factory, само силните новини).
    Решение при затварянето на часа с новината, изпълнение на следващия час (реалистично за скрипт,
    не за HFT). 'follow' = по посоката на изненадата (post-announcement drift, Andersen et al. 2003),
    'fade' = срещу нея. Изненадата трябва да е поне 10% от прогнозата (или > 0.1 п.п. при проценти)."""
    m = _CUR_SIGN[ctx["sym"]]
    out = pd.Series(0.0, index=df.index)
    for e in ctx["calendar"]:
        if e.get("impact") != "high" or e.get("cur") not in m:
            continue
        a, f = _num(e.get("actual")), _num(e.get("forecast"))
        if a is None or f is None or a == f:
            continue
        pct = "%" in (e.get("actual") or "")
        if (pct and abs(a - f) < 0.1) or (not pct and f != 0 and abs(a - f) < 0.1 * abs(f)):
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


# ---------------------------------------------------------------- 13. Корелации (pairs trading)
PARTNER = {"EURUSD": ("GBPUSD", 1), "GBPUSD": ("EURUSD", 1), "AUDUSD": ("USDCAD", -1), "USDCAD": ("AUDUSD", -1),
           "XAUUSD": ("XAGUSD", 1), "XAGUSD": ("XAUUSD", 1), "USDJPY": ("NAS100", 1), "NAS100": ("USDJPY", 1)}


def _adf_t(s):
    """t-статистика на Dickey-Fuller (без лагове) за ds_t = a + b*s_{t-1}."""
    y = np.diff(s)
    x = s[:-1]
    x = x - x.mean()
    b = (x * (y - y.mean())).sum() / (x * x).sum()
    res = y - y.mean() - b * x
    se = np.sqrt((res ** 2).sum() / (len(y) - 2) / (x * x).sum())
    return b / se if se > 0 else 0.0


def correlation(df, ctx, z_in=2.0, form=250):
    """Pairs trading (Gatev, Goetzmann, Rouwenhorst 2006; Engle-Granger коинтеграция): в обучителен
    прозорец от form бара се оценява hedge ratio (OLS на log цените) и се проверява дали остатъкът е
    стационарен (Dickey-Fuller t < -2.9). Само тогава: отклонение > z_in сигми -> вход към средата,
    изход при връщане. Параметрите се преоценяват на всеки form/5 бара, само с минали данни.
    Търгува се само собственият инструмент."""
    p, sgn = PARTNER[ctx["sym"]]
    o = ctx["other"].get(p)
    n = len(df)
    if o is None:
        return np.zeros(n)
    x = np.log(df.close.values)
    y = sgn * np.log(o.close.reindex(df.index).ffill().values)
    z = np.full(n, NAN)
    step = max(5, form // 5)
    # преоценка в блокове по АБСОЛЮТНО време (а не от началото на данните): иначе paper ботът, който вижда
    # само последните ~3 години, би преоценявал в други моменти от бектеста (техническият одит го хвана)
    hrs = {"H1": 1, "H4": 4, "D1": 24}.get(ctx.get("tf"), 1)
    blk = (df.index.values.astype("datetime64[h]").astype(np.int64) // (step * hrs))
    starts = np.flatnonzero(np.r_[True, blk[1:] != blk[:-1]])
    bounds = list(starts) + [n]
    for bi, st in enumerate(starts):
        if st < form:
            continue
        xs, ys = x[st - form:st], y[st - form:st]
        ok = ~np.isnan(ys)
        if ok.sum() < form * 0.9:
            continue
        xs, ys = xs[ok], ys[ok]
        b = np.cov(xs, ys)[0, 1] / np.var(ys)
        a0 = xs.mean() - b * ys.mean()
        r = xs - a0 - b * ys
        if _adf_t(r) > -2.9 or r.std() == 0:
            continue
        end = bounds[bi + 1]
        z[st:end] = (x[st:end] - a0 - b * y[st:end] - r.mean()) / r.std()
    zz = pd.Series(z)
    return state_machine((zz < -z_in).values, (zz > z_in).values,
                         ((zz > 0) | zz.isna()).values, ((zz < 0) | zz.isna()).values)


# ---------------------------------------------------------------- 0. Контрола: случайни входове
def random_entries(df, ctx, n=12, p=0.02, seed=7):
    """Контролна група: случайни входове. Трябва да губи ~разходите. Ако системата 'хареса' този модул,
    значи валидацията е сбъркана."""
    # случайно число, вързано за ВРЕМЕТО на бара (а не за поредния му номер), за да е еднакво в бектеста и paper
    t = df.index.values.astype("datetime64[h]").astype(np.uint64)
    x = (t * np.uint64(2654435761) + np.uint64(seed * 7919 + sum(map(ord, ctx["sym"])) * 104729)) % np.uint64(4294967291)
    x = (x ^ (x >> np.uint64(13))) * np.uint64(1274126177) % np.uint64(4294967291)
    e = x.astype(float) / 4294967291.0
    d = np.where(e < p / 2, 1, np.where(e > 1 - p / 2, -1, 0))
    return hold(d, n)


# ------------------------------------------------------------------ регистър
# name -> (функция, семейство (BG), интервали, решетка от параметри)
MODULES = {
    "price_action": (price_action, "Price Action", ["H1", "H4", "D1"],
                     [dict(pattern="pin", context="trend"), dict(pattern="engulf", context="trend"),
                      dict(pattern="pin", context="reversal")]),
    "market_structure": (market_structure, "Пазарна структура", ["H1", "H4", "D1"], [dict(k=2), dict(k=3), dict(k=5)]),
    "support_resistance": (support_resistance, "Подкрепа и съпротива", ["H1", "H4", "D1"],
                           [dict(k=3, rr=2.0), dict(k=5, rr=2.0), dict(k=3, rr=1.0)]),
    "breakout": (breakout, "Пробиви (Turtle)", ["H1", "H4", "D1"], [dict(n=20, x=10), dict(n=55, x=20), dict(n=100, x=50)]),
    "momentum": (momentum, "Моментум (TSMOM)", ["D1"], [dict(lb=252), dict(lb=126), dict(lb=63)]),
    "trend": (trend, "Тренд (EMA + ADX)", ["H1", "H4", "D1"],
              [dict(fast=20, slow=50), dict(fast=50, slow=200), dict(fast=10, slow=30)]),
    "mean_reversion": (mean_reversion, "Връщане към средното", ["H1", "H4", "D1"],
                       [dict(kind="rsi2", lvl=10), dict(kind="rsi2", lvl=5), dict(kind="bb", z=2.0)]),
    "volume": (volume, "Обем (Wyckoff)", ["H1", "H4"],
               [dict(mode="climax", rr=2.0), dict(mode="climax", rr=1.0), dict(mode="effort", rr=2.0)]),
    "liquidity": (liquidity, "Ликвидност (sweep)", ["H1", "H4"],
                  [dict(kind="pdhl", rr=2.0), dict(kind="asia", rr=2.0), dict(kind="range", rr=2.0)]),
    "fundamental": (fundamental, "Фундамент (лихви)", ["D1"],
                    [dict(kind="carry"), dict(kind="change", lb=3), dict(kind="change", lb=6)]),
    "cot": (cot, "COT позициониране", ["D1"], [dict(kind="index", hi=80), dict(kind="index", hi=90),
                                              dict(kind="spec", hi=80)]),
    "news": (news, "Икономически новини", ["H1"], [dict(mode="follow", n=4), dict(mode="fade", n=4),
                                                   dict(mode="follow", n=12)]),
    "correlation": (correlation, "Корелации (pairs)", ["H1", "H4", "D1"],
                    [dict(z_in=2.0), dict(z_in=2.5), dict(z_in=1.5)]),
    "random": (random_entries, "Контрола (случайно)", ["H1"], [dict(n=12)]),
}

# Одит: колко вярно модулът възпроизвежда източника (висока / средна / ниска) и какво е опростено
METHOD = {
    "price_action": ("средна", "Моделите и управлението (стоп зад сигналния бар, цел 2R) са като при практиците; "
                     "контекстът (тренд, отдръпване) е формализиран с EMA(50) - човек би го преценил по-гъвкаво."),
    "market_structure": ("висока", "HH/HL и LH/LL от потвърдени фрактали - директна формализация на теорията на Дау. "
                         "SMC входовете в 'order block' не са включени (нямат еднозначна дефиниция)."),
    "support_resistance": ("средна", "Зоните са клъстери от реални върхове/дъна; отскокът изисква отхвърляне. Хоризонталните "
                           "нива на ръчния анализ (кръгли числа, стари максимуми от години) не са включени."),
    "breakout": ("средна", "Каналите и стопът 2N на Системи 1 и 2 (20/10, 55/20) са като в оригинала, но входът е при "
                 "ЗАТВАРЯНЕ над канала (оригиналът е стоп поръчка вътре в деня), няма пирамидиране до 4 единици, няма "
                 "правилото за пропускане на сигнал след печеливш пробив (Система 1) и размерът е по волатилност, не 1% риск "
                 "на N. Техническият одит понижи оценката от 'висока' на 'средна'."),
    "momentum": ("висока", "TSMOM: 12/6/3-месечна доходност, месечно ребалансиране, размер по волатилност - като в статията. "
                 "До версия 3 'дневните' свещи включваха неделните стъбла (313 на година), така че 252 бара бяха ~9.7 месеца."),
    "trend": ("висока", "Класическо пресичане на EMA с ADX филтър."),
    "mean_reversion": ("висока", "RSI(2) по Connors (SMA200 филтър, изход над SMA5) и Bollinger. Оригиналът е за акции/индекси."),
    "volume": ("ниска", "Wyckoff е цял метод (фази на натрупване/разпределение); тук е само кулминацията и 'усилие = резултат'. "
               "Тиковият обем на един доставчик не е истински обем."),
    "liquidity": ("средна", "Обир на PDH/PDL и на азиатската сесия в Лондон/Ню Йорк. Липсват 'displacement' и вход във 'FVG' - "
                  "ICT концепциите нямат публична еднозначна дефиниция."),
    "fundamental": ("средна", "Дневни лихви на централните банки (BIS) за carry и промяна на диференциала; реални лихви за "
                    "златото. Академичният carry е кошница от много валути - тук е само по двойки с USD."),
    "cot": ("висока", "COT индекс на търговците по Briese (3-годишен мин/макс, 80/20) + вариант срещу спекулантите."),
    "news": ("ниска", "Само ~1 година исторически новини с прогноза; входът е на следващия час (без скорост под секунда). "
             "Не може да се оцени надеждно."),
    "correlation": ("висока", "Engle-Granger коинтеграция (Dickey-Fuller) в обучителен прозорец + z-score вход/изход, както при "
                    "Gatev et al. Търгува се само единият крак."),
    "random": ("-", "Контролна група."),
}


def pkey(params):
    return ",".join(f"{k}={v}" for k, v in params.items())
