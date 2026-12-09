#!/usr/bin/env python3
"""FVG / ICT day trading: стратегии + честен бектест на 5-минутни свещи (bid) от Dukascopy.

Правила за честност:
  * Всеки сигнал ползва само затворени свещи (FVG се знае едва след затварянето на 3-тата свещ).
  * Лимитна поръчка се пълни само ако цената стигне нивото СЛЕД сигнала.
  * Ако в една свещ са ударени и стопът, и целта, броим стопа (песимистично).
  * Всяка сделка плаща спред + комисионна + приплъзване (COST, кръгъл курс, в цена).
  * Day trading: всичко се затваря до 16:00 Ню Йорк; без суап.
  * Параметрите се избират само върху 2019-2022 (in-sample), а се отчита 2023-2026 (out-of-sample).
"""
import gzip, glob, os
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# кръгъл курс (спред + комисионна + приплъзване), в единици цена: типичен ECN/raw брокер
COST = {"EURUSD": 0.00012, "GBPUSD": 0.00015, "USDJPY": 0.012, "AUDUSD": 0.00012, "USDCAD": 0.00016,
        "XAUUSD": 0.35, "NAS100": 2.0, "SPX500": 0.6, "GER40": 1.5}
GROUP = {"EURUSD": "FX", "GBPUSD": "FX", "USDJPY": "FX", "AUDUSD": "FX", "USDCAD": "FX",
         "XAUUSD": "Злато", "NAS100": "Индекси", "SPX500": "Индекси", "GER40": "Индекси"}


def load(sym):
    fs = sorted(glob.glob(f"{ROOT}/data/m5fx/{sym}/*.csv.gz"))
    df = pd.concat([pd.read_csv(f) for f in fs], ignore_index=True)
    df = df.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    ts = pd.to_datetime(df.t, unit="s", utc=True)
    ny = ts.dt.tz_convert("America/New_York")
    df["ts"] = ts
    df["mins"] = (ny.dt.hour * 60 + ny.dt.minute).values            # минути от полунощ, Ню Йорк
    # търговски ден = NY дата, денят започва в 18:00 NY (както при брокерите)
    df["day"] = (ny + pd.Timedelta(hours=6)).dt.date.astype(str).values
    df["year"] = (ny + pd.Timedelta(hours=6)).dt.year.values
    # ATR(14) на M5
    h, l, c = df.h.values, df.l.values, df.c.values
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    df["atr"] = pd.Series(tr).rolling(14).mean().values
    # H1 тенденция: EMA(50) на затворени часови свещи; за M5 свещ i ползваме последния час,
    # затворил се до края на свещ i.
    h1 = df.set_index("ts").c.resample("1h", label="right", closed="left").last().dropna()
    ema = h1.ewm(span=50, adjust=False).mean()
    bias = np.sign(h1 - ema)
    end_i = df.ts + pd.Timedelta(minutes=5)
    idx = np.searchsorted(bias.index.values, end_i.values, side="right") - 1
    b = np.where(idx >= 0, bias.values[np.clip(idx, 0, None)], 0)
    df["bias"] = b
    # дневна тенденция: вчерашно затваряне спрямо EMA(20) на дневните затваряния
    d = df.groupby("day").c.last()
    dema = d.ewm(span=20, adjust=False).mean()
    dbias = np.sign(d - dema).shift(1)
    df["dbias"] = df.day.map(dbias).fillna(0).values
    return df


# ---------- откриване на сетъпи ----------
# Всеки сетъп: (i_сигнал, посока, вход, стоп, срок_до_индекс). Цел = вход + RR * риск.

def fvgs(df, min_gap_atr):
    """Bullish FVG при свещ i: low[i] > high[i-2]; bearish: high[i] < low[i-2]. Връща масиви."""
    h, l, atr = df.h.values, df.l.values, df.atr.values
    bull = np.zeros(len(df), bool); bear = np.zeros(len(df), bool)
    gap_b = l[2:] - h[:-2]; gap_s = l[:-2] - h[2:]
    thr = min_gap_atr * atr[2:]
    bull[2:] = (gap_b > 0) & (gap_b >= thr)
    bear[2:] = (gap_s > 0) & (gap_s >= thr)
    return bull, bear


def in_window(mins, windows):
    m = np.zeros(len(mins), bool)
    for a, b in windows:
        m |= (mins >= a) & (mins < b)
    return m


KZ = {"london": [(120, 300)], "ny": [(510, 660)], "both": [(120, 300), (510, 660)]}  # NY време


def setups_fvg_trend(df, p):
    """FVG в посоката на часовата тенденция, в убийствените зони (London/NY), вход на ръба или средата."""
    bull, bear = fvgs(df, p["gap"])
    h, l = df.h.values, df.l.values
    bias = df.dbias.values if p.get("bias") == "d1" else df.bias.values
    win = in_window(df.mins.values, KZ[p["kz"]])
    out = []
    for i in np.flatnonzero((bull | bear) & win):
        if bull[i] and bias[i] > 0:
            top, bot = l[i], h[i - 2]
            e = top if p["entry"] == "edge" else (top + bot) / 2
            out.append((i, 1, e, l[i - 2], i + p["exp"]))
        elif bear[i] and bias[i] < 0:
            bot, top = h[i], l[i - 2]
            e = bot if p["entry"] == "edge" else (top + bot) / 2
            out.append((i, -1, e, h[i - 2], i + p["exp"]))
    return out


def setups_silver_bullet(df, p):
    """ICT Silver Bullet: 10:00-11:00 NY. Първо обира на ликвидност (над/под екстремума от 08:30 до 10:00),
    после първата FVG в обратна посока = вход; стоп зад екстремума след обира."""
    bull, bear = fvgs(df, p["gap"])
    h, l, mins, day = df.h.values, df.l.values, df.mins.values, df.day.values
    out = []
    for d, g in df.groupby("day", sort=False).indices.items():
        pre = g[(mins[g] >= 510) & (mins[g] < 600)]
        sb = g[(mins[g] >= 600) & (mins[g] < 660)]
        if len(pre) < 10 or len(sb) < 3:
            continue
        hi, lo = h[pre].max(), l[pre].min()
        swept_hi = swept_lo = False; ext_hi = -np.inf; ext_lo = np.inf
        for i in sb:
            if h[i] > hi: swept_hi = True
            if l[i] < lo: swept_lo = True
            ext_hi = max(ext_hi, h[i]); ext_lo = min(ext_lo, l[i])
            if swept_hi and bear[i]:
                e = h[i] if p["entry"] == "edge" else (h[i] + l[i - 2]) / 2
                out.append((i, -1, e, max(ext_hi, h[i - 2]), min(i + p["exp"], sb[-1] + 1))); break
            if swept_lo and bull[i]:
                e = l[i] if p["entry"] == "edge" else (l[i] + h[i - 2]) / 2
                out.append((i, 1, e, min(ext_lo, l[i - 2]), min(i + p["exp"], sb[-1] + 1))); break
    return out


def setups_ifvg(df, p):
    """Inverse FVG: FVG, която цената пробива със затваряне от другата страна, сменя ролята си.
    Вход при връщане до зоната, в посоката на пробива; стоп зад свещта на пробива."""
    bull, bear = fvgs(df, p["gap"])
    h, l, c = df.h.values, df.l.values, df.c.values
    win = in_window(df.mins.values, KZ[p["kz"]])
    active = []  # (посока на FVG, долу, горе, създадена при)
    out = []
    for i in range(2, len(df)):
        if bull[i]: active.append((1, h[i - 2], l[i], i))
        if bear[i]: active.append((-1, h[i], l[i - 2], i))
        keep = []
        for dirn, bot, top, k in active:
            if i - k > 48:  # FVG по-стара от 4 часа се забравя
                continue
            if dirn == 1 and c[i] < bot and i > k:          # бичата FVG пробита надолу -> къса
                if win[i]: out.append((i, -1, bot, h[i], i + p["exp"]))
                continue
            if dirn == -1 and c[i] > top and i > k:         # мечата FVG пробита нагоре -> дълга
                if win[i]: out.append((i, 1, top, l[i], i + p["exp"]))
                continue
            keep.append((dirn, bot, top, k))
        active = keep
    return out


def setups_orb_fvg(df, p):
    """Opening range (09:30-09:45 NY) + пробив с FVG извън диапазона -> вход при връщане в FVG."""
    bull, bear = fvgs(df, p["gap"])
    h, l, mins = df.h.values, df.l.values, df.mins.values
    out = []
    for d, g in df.groupby("day", sort=False).indices.items():
        orr = g[(mins[g] >= 570) & (mins[g] < 585)]
        aft = g[(mins[g] >= 585) & (mins[g] < 720)]
        if len(orr) < 3 or len(aft) < 3:
            continue
        hi, lo = h[orr].max(), l[orr].min()
        for i in aft:
            if bull[i] and l[i] > hi:
                e = l[i] if p["entry"] == "edge" else (l[i] + h[i - 2]) / 2
                out.append((i, 1, e, l[i - 2], i + p["exp"])); break
            if bear[i] and h[i] < lo:
                e = h[i] if p["entry"] == "edge" else (h[i] + l[i - 2]) / 2
                out.append((i, -1, e, h[i - 2], i + p["exp"])); break
    return out


STRATS = {
    "FVG по тенденцията": (setups_fvg_trend, dict(kz=["london", "ny"], entry=["edge", "mid"], gap=[0.0, 0.5],
                                                  rr=[1.5, 2.0, 3.0], exp=[12], bias=["h1", "d1"])),
    "Silver Bullet (ICT)": (setups_silver_bullet, dict(entry=["edge", "mid"], gap=[0.0, 0.5], rr=[1.5, 2.0, 3.0], exp=[12])),
    "Inverse FVG": (setups_ifvg, dict(kz=["london", "ny"], gap=[0.0, 0.5], rr=[1.5, 2.0, 3.0], exp=[6], entry=["edge"])),
    "Opening range + FVG": (setups_orb_fvg, dict(entry=["edge", "mid"], gap=[0.0, 0.5], rr=[1.5, 2.0, 3.0], exp=[12])),
}


# ---------- симулатор ----------

def simulate(df, setups, rr, cost, max_per_day=2, flip=False, rng=None, pen=0.0):
    """pen: лимитът се пълни само ако цената мине с pen отвъд него (опашката пред нас), вход пак на нивото."""
    """Връща списък сделки: (година, ден, R нето, R бруто, посока)."""
    h, l, c, mins, day, year = df.h.values, df.l.values, df.c.values, df.mins.values, df.day.values, df.year.values
    n = len(df)
    trades = []; busy_until = -1; per_day = {}
    for i0, dirn, e, s, exp in setups:
        fd = dirn                         # посоката, от която цената идва до нивото (пълненето не се мени при контролата)
        if flip:
            dirn = -dirn if rng is None else (1 if rng.random() < .5 else -1)
            if dirn == 1:
                s = e - abs(e - s)
            else:
                s = e + abs(e - s)
        risk = (e - s) * dirn
        if risk <= 0 or i0 <= busy_until or per_day.get(day[i0], 0) >= max_per_day:
            continue
        if cost > 0.25 * risk:            # стоп, по-малък от 4x разходите, не се търгува (както и реален трейдър)
            continue
        tp = e + dirn * rr * risk
        d0 = day[i0]
        # чакаме пълнене
        j = i0 + 1; fill = -1
        while j < n and j <= exp and day[j] == d0 and mins[j] < 960:
            if (fd == 1 and l[j] <= e - pen) or (fd == -1 and h[j] >= e + pen):
                fill = j; break
            j += 1
        if fill < 0:
            continue
        # управление
        res = None; j = fill; last = fill
        while j < n and day[j] == d0 and mins[j] < 960:
            last = j
            hit_s = (l[j] <= s) if dirn == 1 else (h[j] >= s)
            hit_t = (h[j] >= tp) if dirn == 1 else (l[j] <= tp)
            if j == fill:                 # в свещта на пълнене: стопът се брои, целта само ако затварянето я потвърждава
                hit_t = hit_t and ((c[j] >= tp) if dirn == 1 else (c[j] <= tp))
            if hit_s:
                res = -1.0; break
            if hit_t:
                res = rr; break
            j += 1
        if res is None:                   # затваряне в края на деня (16:00 NY)
            j = last
            res = (c[j] - e) * dirn / risk
        busy_until = j
        per_day[d0] = per_day.get(d0, 0) + 1
        trades.append((year[i0], d0, res - cost / risk, res, dirn))
    return trades


def stats(tr, risk_pct=0.5):
    if not tr:
        return dict(n=0, wr=0, avgR=0, avgR_gross=0, totR=0, pf=0, eq=10000, dd=0, sharpe=0, t=0)
    r = np.array([x[2] for x in tr]); g = np.array([x[3] for x in tr])
    eq = 10000 * np.cumprod(1 + r * risk_pct / 100)
    peak = np.maximum.accumulate(np.r_[10000, eq])
    dd = (1 - np.r_[10000, eq] / peak).max()
    days = pd.Series(r, index=[x[1] for x in tr]).groupby(level=0).sum()
    sh = days.mean() / days.std() * np.sqrt(252) if len(days) > 2 and days.std() > 0 else 0
    pos, neg = r[r > 0].sum(), -r[r < 0].sum()
    return dict(n=len(r), wr=float((r > 0).mean()), avgR=float(r.mean()), avgR_gross=float(g.mean()),
                totR=float(r.sum()), pf=float(pos / neg) if neg > 0 else 99, eq=float(eq[-1]), dd=float(dd),
                sharpe=float(sh), t=float(r.mean() / r.std() * np.sqrt(len(r))) if r.std() > 0 else 0)


# ---------- Order flow система от видеото (Where / When / When to get out) ----------
# За spot FX няма истински order flow (няма централна борса, няма delta/footprint). Ползваме тиковия обем
# на Dukascopy като заместител: обемен профил на вчерашния ден (POC, VAH, VAL), голям обем = агресия/абсорбция.

def day_profiles(df, bins=60):
    """За всеки търговски ден: high, low, POC, VAH, VAL (70% от обема) от M5 свещите."""
    h, l, v = df.h.values, df.l.values, df.v.values
    prof = {}
    for d, g in df.groupby("day", sort=False).indices.items():
        if len(g) < 100:
            continue
        hi, lo = h[g].max(), l[g].min()
        if hi <= lo:
            continue
        edges = np.linspace(lo, hi, bins + 1)
        vol = np.zeros(bins)
        a = np.clip(((l[g] - lo) / (hi - lo) * bins).astype(int), 0, bins - 1)
        b = np.clip(((h[g] - lo) / (hi - lo) * bins).astype(int), 0, bins - 1)
        for x, y, vv in zip(a, b, v[g]):
            vol[x:y + 1] += vv / (y - x + 1)
        poc = int(vol.argmax()); lo_i = hi_i = poc; tot = vol[poc]
        while tot < 0.7 * vol.sum():
            up = vol[hi_i + 1] if hi_i + 1 < bins else -1
            dn = vol[lo_i - 1] if lo_i > 0 else -1
            if up >= dn: hi_i += 1; tot += up
            else: lo_i -= 1; tot += dn
        mid = (edges[:-1] + edges[1:]) / 2
        prof[d] = dict(hi=hi, lo=lo, poc=mid[poc], vah=edges[hi_i + 1], val=edges[lo_i])
    return prof


def _prev_days(df):
    days = list(dict.fromkeys(df.day.values))
    return {d: (days[k - 1] if k >= 1 else None, days[k - 2] if k >= 2 else None) for k, d in enumerate(days)}


def setups_orderflow(df, p, _cache={}):
    """WHERE: зони от вчера (high/low, VAH/VAL). Тенденция: вчерашната стойност (POC) спрямо онази преди нея
    ('никога не се бий с тенденцията'). WHEN:
      mode=accept  - агресия през зоната в посоката на тенденцията: затваряне отвъд нея с обем > k x средния,
                     и следващата свещ се задържа отвъд (holding) -> вход на затварянето ѝ.
      mode=absorb  - цената натиска в зоната срещу тенденцията с голям обем, но свещта затваря обратно
                     (абсорбция / хванати трейдъри) -> вход в посоката на тенденцията.
    Стоп: зад екстремума на сетъпа. Изход: следящ стоп зад последното дъно/връх (стълбата) или 16:00 NY."""
    key = id(df)
    if key not in _cache:
        _cache.clear(); _cache[key] = (day_profiles(df), _prev_days(df))
    prof, prev = _cache[key]
    h, l, c, o, v, mins, day = df.h.values, df.l.values, df.c.values, df.o.values, df.v.values, df.mins.values, df.day.values
    vavg = pd.Series(v).rolling(48).mean().shift(1).values
    win = in_window(mins, KZ[p["kz"]])
    out = []; done = set()
    for i in np.flatnonzero(win):
        d = day[i]
        if (d, "x") in done and p["one"]:
            continue
        y1, y2 = prev[d]
        if y1 not in prof or y2 not in prof or not vavg[i] > 0:
            continue
        P, P2 = prof[y1], prof[y2]
        tr = 1 if P["poc"] > P2["poc"] and P["val"] > P2["val"] else (-1 if P["poc"] < P2["poc"] and P["vah"] < P2["vah"] else 0)
        if p["trend"] and tr == 0:
            continue
        big = v[i] > p["k"] * vavg[i]
        if p["mode"] == "accept":
            if i + 1 >= len(df) or day[i + 1] != d:
                continue
            for lvl in (P["vah"], P["hi"]) if tr >= 0 else ():
                if c[i - 1] <= lvl < c[i] and big and l[i + 1] > lvl and c[i + 1] > c[i] - 0.25 * (h[i] - l[i]):
                    out.append((i + 1, 1, c[i + 1], min(l[i], l[i + 1]), None)); done.add((d, "x")); break
            else:
                for lvl in (P["val"], P["lo"]) if tr <= 0 else ():
                    if c[i - 1] >= lvl > c[i] and big and h[i + 1] < lvl and c[i + 1] < c[i] + 0.25 * (h[i] - l[i]):
                        out.append((i + 1, -1, c[i + 1], max(h[i], h[i + 1]), None)); done.add((d, "x")); break
        else:  # absorb
            if tr >= 0:
                for lvl in (P["val"], P["poc"], P["lo"]):
                    if l[i] < lvl < c[i] and big and c[i] > o[i] and o[i - 1] > lvl:
                        out.append((i, 1, c[i], l[i], None)); done.add((d, "x")); break
                else:
                    pass
            if tr <= 0 and (d, "x") not in done:
                for lvl in (P["vah"], P["poc"], P["hi"]):
                    if h[i] > lvl > c[i] and big and c[i] < o[i] and o[i - 1] < lvl:
                        out.append((i, -1, c[i], h[i], None)); break
    return out


def simulate_trail(df, setups, cost, max_per_day=2, flip=False, rng=None, trail=True, rr=None):
    """Пазарен вход на затварянето на свещта-сигнал. Следящ стоп: щом се появи по-високо дъно (2 свещи от
    двете страни) над стопа, стопът отива под него ('стълбата'). Без следящ стоп: фиксирана цел rr."""
    h, l, c, mins, day, year = df.h.values, df.l.values, df.c.values, df.mins.values, df.day.values, df.year.values
    n = len(df); trades = []; busy = -1; per_day = {}
    for i0, dirn, e, s, _ in setups:
        if flip:
            dirn2 = 1 if rng.random() < .5 else -1
            if dirn2 != dirn:
                s = e + (e - s); dirn = dirn2
        risk = (e - s) * dirn
        if risk <= 0 or i0 <= busy or per_day.get(day[i0], 0) >= max_per_day or cost > 0.25 * risk:
            continue
        d0 = day[i0]; stop = s; res = None; j = i0 + 1; last = i0
        tp = e + dirn * rr * risk if rr else None
        while j < n and day[j] == d0 and mins[j] < 960:
            last = j
            if (dirn == 1 and l[j] <= stop) or (dirn == -1 and h[j] >= stop):
                res = (stop - e) * dirn / risk; break
            if tp is not None and ((dirn == 1 and h[j] >= tp) or (dirn == -1 and l[j] <= tp)):
                res = rr; break
            if trail and j - 2 > i0:      # потвърден фрактал на свещ j-2 (известен след затварянето на j)
                k = j - 2
                if dirn == 1 and l[k] < l[k - 1] and l[k] < l[k + 1] and l[k] < l[j] and l[k] > stop:
                    stop = l[k]
                if dirn == -1 and h[k] > h[k - 1] and h[k] > h[k + 1] and h[k] > h[j] and h[k] < stop:
                    stop = h[k]
            j += 1
        if res is None:
            res = (c[last] - e) * dirn / risk; j = last
        busy = j; per_day[d0] = per_day.get(d0, 0) + 1
        trades.append((year[i0], d0, res - cost / risk, res, dirn))
    return trades


STRATS["Order flow (видеото)"] = (setups_orderflow, dict(mode=["accept", "absorb"], kz=["london", "ny", "both"],
                                                         k=[1.5, 2.5], trend=[True, False], one=[True],
                                                         exit=["trail", "rr2"]))


def sim(df, setups, p, cost, flip=False, rng=None):
    if "exit" in p:
        return simulate_trail(df, setups, cost, flip=flip, rng=rng or np.random.default_rng(0),
                              trail=p["exit"] == "trail", rr=None if p["exit"] == "trail" else 2.0)
    # вход с лимит: на bid данни купувачът се пълни чак когато ask стигне нивото -> искаме цената да мине
    # отвъд нивото с половината от разходите (~спреда). Само докосване не е достатъчно.
    return simulate(df, setups, p["rr"], cost, flip=flip, rng=rng, pen=0.5 * cost)
