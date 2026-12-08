#!/usr/bin/env python3
"""
„This FREE TradingView Indicator Should Be illegal“ (TikTok, tradingdata2): индикаторът
HalfTrend Long/Short Signal Engine [BigBeluga] с настройките по подразбиране (Amplitude 20,
Channel Deviation 2, Base Risk 3). Във видеото е на 15-мин графика.

Индикаторът (логиката на HalfTrend от everget, както е в кода на BigBeluga):
  - ATR(100)/2, най-високият връх и най-ниското дъно за последните 20 свещи, SMA(20) на върховете и дъната;
  - линията става зелена (LONG), когато SMA на дъната мине над най-ниския връх от низходящата фаза и свещта
    затвори над върха на предишната; става червена (SHORT) обратно;
  - при смяната индикаторът рисува: вход = затварянето на свещта, стоп = вход -/+ 3 x ATR(100)/2,
    TP1 = 1 x това разстояние, TP2 = 2 x, TP3 = 3 x.

Правилата от видеото:
  - сигналът е етикетът, който се появява ЕДВА когато свещта затвори (не смяната на цвета по време на свещта);
  - вход на бялата линия, стопът стои там, където го е сложил индикаторът;
  - той затваря на втората цел (риск 1:2);
  - ако между входа и целта има връх (за покупка) или дъно (за продажба), от което цената вече е била
    отблъсната, сигналът се пропуска.

Добавено от видеото за day-trader-skill (Jake Schincariol), написано наново за златото:
  - Time Machine (timemachine.py): преди вход сделката се пуска 10 000 пъти върху продължения, сглобени от
    5-мин свещите на последните 60 дни в същото време на деня. Влиза само ако средният резултат е над 0 R;
  - риск мениджър: до 3 сделки на ден, спира за деня след -€200, без вход 21-23 UTC (паузата на борсата)
    и в петък след 19 UTC.
"""
import bisect
import json
import os
import sys
import time

import gold_bot as gb

STATE = os.path.join(gb.DATA, "ht_state.json")
REPORT = os.path.join(gb.DATA, "ht_report.json")          # последните ~60 дни (Yahoo GC=F)
YEAR = os.path.join(gb.DATA, "ht_year.json")              # годината на Binance + 3 години Dukascopy (пуска се ръчно)
TMC = os.path.join(gb.DATA, "ht_tm.json")                 # кеш на Time Machine по сигнал (за да не се смята на всеки 5 мин)
RISK = 100.0                                              # € риск на сделка (1% от €10 000)
COST = 0.40                                               # $ на унция спред + комисионна

VIDEO = dict(tf=15, amp=20, dev=2.0, base=3.0, tp=2, swing=True, piv=5, look=96, flip_exit=True,
             news=False, news_min=30,                                   # без вход +-30 мин около червени новини за USD
             hvn=None, hvn_k=1.5, bin=1.0, prof_h=24,                   # HVN: "block" = на пътя до целта, "support" = между стопа и входа
             absorb=False, abs_k=2.5, abs_wick=0.5, abs_look=120, abs_delta=False,
             tm=False, tm_n=2000,                                       # Time Machine: влиза само ако очакваният резултат е > 0
             risk=False, max_day=3, max_daily_loss=200.0, no_entry=((21, 23),), fri_stop=19)
LIVE = dict(VIDEO, news=True, hvn="block", tm=True, tm_n=10000, risk=True)
SHOW = [("Всичко заедно: HalfTrend + новини от Forex Factory + HVN + Time Machine + риск мениджър", LIVE),
        ("Само видеото (HalfTrend, връх/дъно на пътя, цел TP2)", VIDEO),
        ("Видеото + Time Machine (10 000 повторения, влиза само при очакван плюс)", dict(VIDEO, tm=True, tm_n=10000)),
        ("Видеото + риск мениджър (до 3 сделки и до -€200 на ден, без вход 21-23 UTC и в петък вечер)", dict(VIDEO, risk=True)),
        ("Всичко заедно без Time Machine (новини + HVN + риск)", dict(LIVE, tm=False)),
        ("Всичко заедно + тежко поглъщане (предишната версия + Time Machine)", dict(LIVE, absorb=True)),
        ("Предишната версия: новини + HVN + тежко поглъщане", dict(VIDEO, news=True, hvn="block", absorb=True)),
        ("Всичко заедно, цел TP3 (не е от видеото)", dict(LIVE, tp=3))]


# ------------------------------------------------------------------ свещи
def resample(bars, minutes):
    """5-мин свещи -> свещи по minutes минути (по UTC часовника, както в TradingView)."""
    if minutes == 5:
        return list(bars)
    sec, out = minutes * 60, []
    for b in bars:
        k = b["t"] - b["t"] % sec
        if out and out[-1]["t"] == k:
            o = out[-1]
            o["h"], o["l"], o["c"] = max(o["h"], b["h"]), min(o["l"], b["l"]), b["c"]
        else:
            out.append({"t": k, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
    return out


# ------------------------------------------------------------------ индикаторът
def halftrend(bars, amp=20, dev=2.0):
    """Линията на HalfTrend, посока (0 = нагоре, 1 = надолу, както в Pine) и ATR(100)/2 за всяка свещ."""
    n = len(bars)
    H = [b["h"] for b in bars]
    Lw = [b["l"] for b in bars]
    C = [b["c"] for b in bars]
    tr = [H[0] - Lw[0]] + [max(H[i], C[i - 1]) - min(Lw[i], C[i - 1]) for i in range(1, n)]
    atr = [None] * n                                       # ta.atr(100) = RMA на true range
    for i in range(n):
        if i == 99:
            atr[i] = sum(tr[:100]) / 100
        elif i >= 100:
            atr[i] = (atr[i - 1] * 99 + tr[i]) / 100
    trend = [0] * n
    line = [None] * n
    atr2 = [a / 2 if a is not None else None for a in atr]
    tr_, nxt = 0, 0
    max_low, min_high = Lw[0], H[0]
    up = down = 0.0
    sh = sl = 0.0
    for i in range(n):
        if i >= amp:
            sh -= H[i - amp]
            sl -= Lw[i - amp]
        sh += H[i]
        sl += Lw[i]
        if i < amp - 1:
            trend[i] = tr_
            continue
        hi_p = max(H[i - amp + 1:i + 1])
        lo_p = min(Lw[i - amp + 1:i + 1])
        hma, lma = sh / amp, sl / amp
        prev = tr_
        if nxt == 1:
            max_low = max(lo_p, max_low)
            if hma < max_low and C[i] < Lw[i - 1]:
                tr_, nxt, min_high = 1, 0, hi_p
        else:
            min_high = min(hi_p, min_high)
            if lma > min_high and C[i] > H[i - 1]:
                tr_, nxt, max_low = 0, 1, lo_p
        if tr_ == 0:
            up = down if prev != 0 else max(max_low, up)
        else:
            down = up if prev != 1 else min(min_high, down)
        trend[i] = tr_
        line[i] = up if tr_ == 0 else down
    return line, trend, atr2


def pivots(bars, k):
    """Върхове и дъна с k свещи от всяка страна: (индекс, цена). Потвърдени са k свещи по-късно."""
    ph, pl = [], []
    for p in range(k, len(bars) - k):
        h, l = bars[p]["h"], bars[p]["l"]
        if all(h > bars[q]["h"] for q in range(p - k, p)) and all(h >= bars[q]["h"] for q in range(p + 1, p + k + 1)):
            ph.append((p, h))
        if all(l < bars[q]["l"] for q in range(p - k, p)) and all(l <= bars[q]["l"] for q in range(p + 1, p + k + 1)):
            pl.append((p, l))
    return ph, pl


def blocker(bars, piv, i, side, entry, target, k, look):
    """Непробит връх (за покупка) / дъно (за продажба) от последните look свещи между входа и целта."""
    idx = [p for p, _ in piv]
    a = bisect.bisect_left(idx, i - look)
    b = bisect.bisect_right(idx, i - k)
    for p, lvl in piv[a:b]:
        if side > 0:
            if entry < lvl < target and max(x["h"] for x in bars[p + 1:i + 1]) < lvl:
                return lvl
        else:
            if target < lvl < entry and min(x["l"] for x in bars[p + 1:i + 1]) > lvl:
                return lvl
    return None



# ------------------------------------------------------------------ обем: HVN профил и тежко поглъщане
class Vol:
    """5-мин свещи с обем. mv = среден обем на предишните 20 свещи (както при обикновения индикатор за обем),
    mr = медианата на размера на свещите за последните 24 часа."""
    def __init__(self, bars5, nv=20):
        self.b = bars5
        self.T = [x["t"] for x in bars5]
        n, W = len(bars5), 288
        self.mv, self.mr = [None] * n, [None] * n
        wr, sv = [], 0.0
        for k in range(n):
            if k >= nv:
                self.mv[k] = sv / nv
            if len(wr) >= 100:
                self.mr[k] = wr[len(wr) // 2]
            x = bars5[k]
            sv += x.get("v", 0)
            if k >= nv:
                sv -= bars5[k - nv].get("v", 0)
            bisect.insort(wr, x["h"] - x["l"])
            if k >= W:
                y = bars5[k - W]
                del wr[bisect.bisect_left(wr, y["h"] - y["l"])]

    def absorb(self, t, side, P):
        """Тежко поглъщане в последните abs_look минути преди t: 5-мин свещ с обем поне abs_k пъти над медианата
        за 24 часа и дълъг фитил срещу сделката (за покупка долен фитил поне половината от свещта: продавачите
        натискат с голям обем, но цената се връща). С abs_delta: и delta на свещта е срещу сделката."""
        a, z = bisect.bisect_left(self.T, t - P["abs_look"] * 60), bisect.bisect_left(self.T, t)
        for k in range(z - 1, a - 1, -1):
            x = self.b[k]
            rng = x["h"] - x["l"]
            if not self.mv[k] or not self.mr[k] or rng <= 0 or x.get("v", 0) < P["abs_k"] * self.mv[k] or rng < 0.5 * self.mr[k]:
                continue
            wick = (min(x["o"], x["c"]) - x["l"]) if side > 0 else (x["h"] - max(x["o"], x["c"]))
            if wick < P["abs_wick"] * rng:
                continue
            if P["abs_delta"] and ("d" not in x or x["d"] * side >= 0):
                continue
            return x["t"]
        return None

    def hvns(self, t, P):
        """Профил на обема за последните prof_h часа (обемът на всяка свещ разпределен по цените ѝ),
        HVN = локални върхове поне hvn_k пъти над средното."""
        a, z = bisect.bisect_left(self.T, t - P["prof_h"] * 3600), bisect.bisect_left(self.T, t)
        if z - a < 50:
            return []
        st = P["bin"]
        acc = {}
        for x in self.b[a:z]:
            v = x.get("v", 0)
            if v <= 0:
                continue
            i0, i1 = int(x["l"] // st), int(x["h"] // st)
            q = v / (i1 - i0 + 1)
            for i in range(i0, i1 + 1):
                acc[i] = acc.get(i, 0.0) + q
        if not acc:
            return []
        i0, i1 = min(acc), max(acc)
        raw = [acc.get(i, 0.0) for i in range(i0, i1 + 1)]
        sm = [sum(raw[max(0, j - 1):j + 2]) / len(raw[max(0, j - 1):j + 2]) for j in range(len(raw))]
        avg = sum(sm) / len(sm)
        return [round((i0 + j + 0.5) * st, 2) for j in range(1, len(sm) - 1)
                if sm[j] >= P["hvn_k"] * avg and sm[j] >= sm[j - 1] and sm[j] > sm[j + 1]]


def news_near(red, t, minutes):
    k = bisect.bisect_left(red, t - minutes * 60)
    return red[k] if k < len(red) and red[k] <= t + minutes * 60 else None


# ------------------------------------------------------------------ сигнали и сделки
def signals(bars, P, red=None, vol=None):
    line, trend, atr2 = halftrend(bars, P["amp"], P["dev"])
    ph, pl = pivots(bars, P["piv"]) if P["swing"] else ([], [])
    out = []
    for i in range(1, len(bars)):
        if atr2[i] is None or line[i] is None or trend[i] == trend[i - 1]:
            continue
        side = 1 if trend[i] == 0 else -1
        e = bars[i]["c"]
        d = atr2[i] * P["base"]
        tc = bars[i]["t"] + P["tf"] * 60                  # етикетът се появява при затварянето на свещта
        s = {"i": i, "side": side, "entry": e, "sl": e - side * d,
             "tps": [e + side * d * k for k in (1, 2, 3)], "line": line[i], "skip": []}
        tp = s["tps"][P["tp"] - 1]
        if P["swing"]:
            s["block"] = blocker(bars, ph if side > 0 else pl, i, side, e, tp, P["piv"], P["look"])
            if s["block"] is not None:
                s["skip"].append(f"{'връх' if side > 0 else 'дъно'} {round(s['block'], 2)} на пътя")
        if P["news"] and red is not None:
            nt = news_near(red, tc, P["news_min"])
            if nt is not None:
                s["news"] = nt
                s["skip"].append("червена новина за USD " + time.strftime("%d.%m %H:%M UTC", time.gmtime(nt)))
        if vol is not None and (P["hvn"] or P["absorb"]):
            if P["hvn"]:
                hv = vol.hvns(tc, P)
                s["hvn"] = hv
                if P["hvn"] == "block":
                    x = [h for h in hv if min(e, tp) < h < max(e, tp)]
                    if x:
                        s["skip"].append(f"HVN {x[0]} на пътя до целта")
                else:
                    x = [h for h in hv if min(e, s["sl"]) < h < max(e, s["sl"])]
                    if not x:
                        s["skip"].append("няма HVN опора между стопа и входа")
            if P["absorb"]:
                s["abs_t"] = vol.absorb(tc, side, P)
                if s["abs_t"] is None:
                    s["skip"].append("няма тежко поглъщане преди сигнала")
        elif P["hvn"] or P["absorb"]:
            s["skip"].append("няма данни за обема")
        out.append(s)
    return out, line, trend


def risk_check(P, t, trades):
    """Риск мениджърът (по идеята на day-trader-skill): часове за вход, сделки на ден, дневен лимит на загубата.
    trades: вече затворените сделки (една позиция наведнъж, затова всички са приключили преди t)."""
    g = time.gmtime(t)
    for a, b in P["no_entry"]:
        if a <= g.tm_hour < b:
            return f"риск: без вход {a}:00-{b}:00 UTC (паузата на борсата)"
    if g.tm_wday == 4 and g.tm_hour >= P["fri_stop"]:
        return f"риск: без вход в петък след {P['fri_stop']}:00 UTC"
    if g.tm_wday >= 5:
        return "риск: уикенд"
    d0 = t - t % 86400
    today = [x for x in trades if x["entry_t"] >= d0]
    if len(today) >= P["max_day"]:
        return f"риск: вече {len(today)} сделки днес"
    day = sum(x["pnl"] for x in trades if x["exit_t"] >= d0)
    if day - RISK < -P["max_daily_loss"] - 1e-6:
        return f"риск: днес {day:+.0f} €, още една загуба минава дневния лимит €{P['max_daily_loss']:.0f}"
    return None


def tm_for(b5, T5, t, price, side, sl, tp, n, cache=None):
    """Time Machine за един вход (кешира се по време и посока, за да не се смята наново на всеки 5 мин)."""
    import timemachine as TM
    key = f"{t}:{side}:{n}:{price:.2f}:{sl:.2f}:{tp:.2f}"
    if cache is not None and key in cache:
        return cache[key]
    r = None
    if b5 is not None:
        a = bisect.bisect_left(T5, t - 60 * 86400)
        if a < len(T5) and t - T5[a] >= 20 * 86400:
            r = TM.replay(TM.pool_before(b5, T5, t), t, price, side, sl, tp, replays=n)
    if cache is not None and r is not None:
        cache[key] = r
    return r


def simulate(bars, sigs, P, fx, b5=None, T5=None, cache=None):
    """Една позиция наведнъж. Вход на отварянето на следващата свещ (ботът вижда затворената свещ),
    стоп и цели където ги е сложил индикаторът. Ако в една свещ са и стопът, и целта, се брои стопът."""
    trades, busy = [], -1
    flips = [s["i"] for s in sigs]
    for s in sigs:
        i = s["i"] + 1
        if s["skip"] or i >= len(bars) or s["i"] < busy:
            continue
        side, entry = s["side"], bars[i]["o"]
        sl, tp = s["sl"], s["tps"][P["tp"] - 1]
        if (entry - sl) * side <= 0 or (tp - entry) * side <= 0:
            continue                                       # цената отвори зад стопа или целта
        if P["risk"]:
            r = risk_check(P, bars[i]["t"], trades)
            if r:
                s["skip"].append(r)
                continue
        if P["tm"]:
            r = tm_for(b5, T5, bars[i]["t"], entry, side, sl, tp, P["tm_n"], cache)
            s["tm"] = r
            if r is None:
                s["skip"].append("Time Machine: няма 20 дни данни")
                continue
            if r["exp_r"] <= 0:
                s["skip"].append(f"Time Machine против: цел първо {r['p_target'] * 100:.0f}%, стоп първо {r['p_stop'] * 100:.0f}%, очаквано {r['exp_r']:+.2f}R")
                continue
        dist = (entry - sl) * side
        oz = RISK * fx / (dist + COST)
        nxt = flips[bisect.bisect_right(flips, s["i"])] if bisect.bisect_right(flips, s["i"]) < len(flips) else None
        ex = None
        for j in range(i, len(bars)):
            b = bars[j]
            o = b["o"] if j > i else entry
            if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
                ex = (j, min(sl, o) if side > 0 else max(sl, o), "стоп")
                break
            if (b["h"] >= tp) if side > 0 else (b["l"] <= tp):
                ex = (j, max(tp, o) if side > 0 else min(tp, o), f"TP{P['tp']}")
                break
            if P["flip_exit"] and nxt is not None and j == nxt:
                ex = (j, b["c"], "обратен сигнал")
                break
        opn = ex is None
        if opn:
            j = len(bars) - 1
            ex = (j, bars[j]["c"], "отворена")
        j, px, why = ex
        pnl = ((px - entry) * side * oz - COST * oz) / fx
        trades.append({"entry_t": bars[i]["t"], "exit_t": bars[j]["t"] + (P["tf"] * 60 if not opn else 0),
                       "side": "BUY" if side > 0 else "SELL", "entry": round(entry, 2), "exit": round(px, 2),
                       "sl": round(sl, 2), "tp": round(tp, 2), "tps": [round(x, 2) for x in s["tps"]],
                       "reason": why, "pnl": round(pnl, 2), "r": round(pnl / RISK, 2), "open": opn, "oz": round(oz, 2)})
        busy = j if why != "обратен сигнал" else j - 1    # при обратен сигнал новата сделка тръгва веднага
    return trades


def run(bars5, P, fx, red=None, vol=None, cache=None):
    bars = resample(bars5, P["tf"])
    sigs, line, trend = signals(bars, P, red, vol)
    T5 = vol.T if vol is not None else [b["t"] for b in bars5]
    return simulate(bars, sigs, P, fx, bars5, T5, cache), sigs, bars, line, trend


def periods(tr, t1, start, spans):
    out = {}
    for pn, days in spans:
        tt = [t for t in tr if t["entry_t"] >= t1 - days * 86400]
        out[pn] = dict(gb.stats(tt, start), per_month=round(len(tt) / (days / 30.4), 1))
    return out


def months(tr):
    m = {}
    for t in tr:
        k = time.strftime("%Y-%m", time.gmtime(t["entry_t"]))
        m[k] = round(m.get(k, 0) + t["pnl"], 2)
    return dict(sorted(m.items()))


SKIP_CAT = {"връх": "връх/дъно на пътя", "дъно": "връх/дъно на пътя", "червена": "червена новина", "HVN": "HVN на пътя",
            "няма HVN": "няма HVN опора", "няма тежко": "няма поглъщане", "няма данни": "няма данни за обема",
            "Time Machine против:": "Time Machine против", "Time Machine:": "Time Machine: под 20 дни данни", "риск:": "риск мениджър"}


def skip_cat(r):
    for k in sorted(SKIP_CAT, key=len, reverse=True):
        if r.startswith(k):
            return SKIP_CAT[k]
    return r


def report(bars5, fx, src, spans, red=None, show=None, cache=None):
    t1 = bars5[-1]["t"] + 300
    cache = {} if cache is None else cache                 # вариантите имат едни и същи сигнали, Time Machine се смята веднъж
    vol = Vol(bars5) if any("v" in b for b in bars5[:50]) else None
    var = []
    for name, P in (show or SHOW):
        if P["abs_delta"] and not any("d" in b for b in bars5[:50]):
            continue                                       # delta има само в данните на Binance
        tr, sigs, bars, _, _ = run(bars5, P, fx, red, vol, cache)
        tr = [t for t in tr if not t["open"]]
        why = {}
        for x in sigs:
            if bars[x["i"]]["t"] >= t1 - spans[-1][1] * 86400:
                for r in (x["skip"] or ["взет"]):
                    r = skip_cat(r)
                    why[r] = why.get(r, 0) + 1
        per = periods(tr, t1, 10000.0, spans)
        var.append({"name": name, "params": P, "periods": per, "months": months(tr) if P is (show or SHOW)[0][1] else {},
                    "why": why, "trades": tr[-200:] if P is (show or SHOW)[0][1] else []})
        print(f"{name[:60]:60} " + " | ".join(f"{k[:12]} {p['n']:>4} сд {p['winrate']:>5}% {p['pnl']:>10} PF {p['pf']}" for k, p in per.items()))
    k0 = bisect.bisect_left([b["t"] for b in bars5], t1 - spans[-1][1] * 86400)
    return {"generated": int(time.time()), "from": bars5[k0]["t"], "to": t1, "source": src,
            "gold_pct": round(100 * (bars5[-1]["c"] / bars5[k0]["o"] - 1), 1), "variants": var}


LONG = (("Последния месец", 30), ("Последните 3 месеца", 91), ("Последната година", 366), ("Последните 3 години", 1096))
SHORT = (("Последната седмица", 7), ("Последния месец", 30), ("Всичките ~60 дни", 59))


YEAR_SPANS = (("Последния месец", 30), ("Последните 3 месеца", 91), ("Последните 6 месеца", 182), ("Последната година", 366))


def year_report(binance_dir, fx=1.0):
    """Годишният тест (пуска се ръчно): 5-мин свещи с обем и delta от Binance XAUUSDT (binance_of.py),
    новините от data/ff_calendar.json. За сравнение и само видеото на 3 години Dukascopy (без обем).
    P&L в € не зависи от курса: размерът е такъв, че стопът да е €100."""
    import m5_cache
    import ff_news
    from of_flow import load_dir, market_open
    bars = [{"t": b["t"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"], "d": b["d"]}
            for b in load_dir(binance_dir) if market_open(b["t"])]
    red = ff_news.red_usd(ff_news.load()["events"])
    rep = report(bars, fx, "Binance XAUUSDT (всички сделки, с обем и delta)", YEAR_SPANS, red)
    dk = m5_cache.load(int(time.time()) - 1100 * 86400)
    d3 = report(dk, fx, "Dukascopy XAUUSD", LONG, None, [SHOW[1], SHOW[2], ("Видеото + Time Machine + риск мениджър", dict(VIDEO, tm=True, tm_n=10000, risk=True))])
    rep["dk3"] = {"from": d3["from"], "to": d3["to"], "periods": d3["variants"][0]["periods"],
                  "variants": [{"name": v["name"], "periods": v["periods"], "why": v["why"]} for v in d3["variants"]]}
    with open(YEAR, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)
    return rep


# ------------------------------------------------------------------ демо сметка на живо
def run_step(cfg=gb.CFG, px=None, fx=None):
    """Отделна демо сметка на 15-мин свещи от Yahoo GC=F (5-мин данни за 60 дни, събрани по 15 мин)."""
    import wsb
    now = int(time.time())
    fx = fx or gb.eurusd()
    st = {"started": now}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    else:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    raw = wsb.fetch("60d", "5m")
    tf = LIVE["tf"] * 60
    bars5 = [b for b in raw if b["t"] - b["t"] % tf + tf <= now]   # само затворени 15-мин свещи
    px = px or (raw[-1]["c"] if raw else None)
    import ff_news
    cal = ff_news.refresh()
    red = ff_news.red_usd(cal["events"])
    vol = Vol(bars5)
    cache = {}
    if os.path.exists(TMC):
        with open(TMC, encoding="utf-8") as f:
            cache = json.load(f)
    n0 = len(cache)
    allt, sigs, bars, line, trend = run(bars5, LIVE, fx, red, vol, cache)
    live = [t for t in allt if t["entry_t"] >= st["started"]]
    done = [t for t in live if not t["open"]]
    opn = next((t for t in live if t["open"]), None)
    if opn and px:
        side = 1 if opn["side"] == "BUY" else -1
        opn["float"] = round(((px - opn["entry"]) * side * opn["oz"] - COST * opn["oz"]) / fx, 2)
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if not rep or now - rep.get("generated", 0) > 3600:
        rep = report(bars5, fx, "Yahoo GC=F (фючърс, обемът е на CME)", SHORT, red, None, cache)
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    yr = None
    if os.path.exists(YEAR):
        with open(YEAR, encoding="utf-8") as f:
            yr = json.load(f)
    k0 = max(0, len(bars) - 300)                       # последните ~3 търговски дни (15-мин свещи)
    T = [b["t"] for b in bars]
    cut = T[k0] if T else now
    def sig(x):
        return {"t": T[x["i"]], "side": x["side"], "entry": round(x["entry"], 2), "sl": round(x["sl"], 2),
                "tps": [round(v, 2) for v in x["tps"]], "block": round(x["block"], 2) if x.get("block") is not None else None,
                "skip": x["skip"], "hvn": x.get("hvn"), "abs_t": x.get("abs_t"), "tm": x.get("tm")}
    marks = [sig(x) for x in sigs if x["i"] >= k0]
    last = sigs[-1] if sigs else None
    t_end = bars[-1]["t"] + tf if bars else now
    absorbs = []                                       # тежките поглъщания в графиката (за покупка: долен фитил)
    k5 = bisect.bisect_left(vol.T, cut)
    for k in range(k5, len(bars5)):
        for sd in (1, -1):
            if vol.absorb(bars5[k]["t"] + 1, sd, dict(LIVE, abs_look=0.02)) == bars5[k]["t"]:
                absorbs.append({"t": bars5[k]["t"], "side": sd, "p": bars5[k]["l"] if sd > 0 else bars5[k]["h"],
                                "v": round(bars5[k]["v"] / vol.mv[k], 1)})
    # Time Machine за последния сигнал (и когато е пропуснат по друга причина) и за отворената сделка от сегашната цена
    tm_last = last.get("tm") if last else None
    if last and tm_last is None:
        tm_last = tm_for(bars5, vol.T, T[last["i"]] + tf, last["entry"], last["side"], last["sl"],
                         last["tps"][LIVE["tp"] - 1], LIVE["tm_n"], cache)
    tm_open = None
    if opn and px:
        side = 1 if opn["side"] == "BUY" else -1
        if (px - opn["sl"]) * side > 0 and (opn["tp"] - px) * side > 0:
            tm_open = tm_for(bars5, vol.T, now - now % 300, px, side, opn["sl"], opn["tp"], LIVE["tm_n"])
    old = now - 70 * 86400
    cache = {k: v for k, v in cache.items() if int(k.split(":")[0]) >= old}
    if len(cache) != n0 or not os.path.exists(TMC):
        with open(TMC, "w", encoding="utf-8") as f:
            json.dump(cache, f, separators=(",", ":"))
    d0 = now - now % 86400
    closed = [t for t in allt if not t["open"]]
    risk_now = {"t": now, "verdict": risk_check(LIVE, now, closed), "today_n": sum(1 for t in allt if t["entry_t"] >= d0),
                "today_pnl": round(sum(t["pnl"] for t in closed if t["exit_t"] >= d0), 2)}
    news = [e for e in cal["events"] if now - 2 * 86400 <= e["t"] <= now + 8 * 86400 and (e["impact"] == "high" or e["cur"] == "USD")]
    return {"params": LIVE, "started": st["started"], "trades": done, "open": opn, "px": round(px, 2) if px else None,
            "stats": gb.stats(done, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in done), 2), "bt": rep, "year": yr,
            "dir": (1 if trend[-1] == 0 else -1) if trend else 0,
            "last_sig": sig(last) if last else None, "tm_last": tm_last, "tm_open": tm_open, "risk_now": risk_now,
            "fx": round(fx, 4), "cost": COST, "risk_eur": RISK,
            "hvn_now": vol.hvns(t_end, LIVE), "absorbs": absorbs, "news": news,
            "red": [t for t in red if cut <= t <= now + 8 * 86400], "ff_updated": cal.get("updated"),
            "recent": [t for t in allt if t["entry_t"] >= cut],
            "marks": marks,
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2)] for b in bars[k0:]],
            "line": [round(x, 2) if x is not None else None for x in line[k0:]],
            "dirs": [1 if x == 0 else -1 for x in trend[k0:]]}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 2 and sys.argv[1] == "year":
        year_report(sys.argv[2])
    else:
        r = run_step()
        print(r["balance"], r["open"], r["last_sig"])
