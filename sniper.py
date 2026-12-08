#!/usr/bin/env python3
"""
Снайпер система на 5 мин за златото (по идеите от Smart Money: ликвидност, order block, breaker block)
+ новините от Forex Factory. Само демо, без истински пари.

Правила за покупка (продажбата е огледална):
  1. Ликвидност: местата, където стоят стоповете на другите. Вчерашното дъно, дъното на азиатската сесия
     (22:00-07:00 UTC) и дъната от последните 24 часа, които цената още не е взела.
  2. Прибиране на ликвидността (sweep): 5-мин свещ слиза под такова дъно и затваря обратно над него.
     Големите играчи са купили от стоповете на другите.
  3. Смяна на структурата (MSS): до 1 час след това свещ затваря над последния връх преди прибирането.
  4. Order block: последната червена свещ преди хода нагоре. Breaker block: последната зелена свещ преди
     спускането към дъното, вече пробита отгоре. Снайперът поставя лимитна поръчка на горния край на блока
     и чака цената да се върне (до 2 часа).
  5. Стоп под дъното на прибирането. Цел: следващата ликвидност отгоре (връх, който цената още не е взела),
     поне 2 пъти риска. Ако няма такава, цел 3 пъти риска.
  6. Без вход 30 мин преди и след червена новина за долара; търгува 07:00-20:00 UTC (Лондон и Ню Йорк).
"""
import bisect
import json
import os
import sys
import time

import gold_bot as gb

STATE = os.path.join(gb.DATA, "sn_state.json")
REPORT = os.path.join(gb.DATA, "sn_report.json")
YEAR = os.path.join(gb.DATA, "sn_year.json")
RISK = 100.0
COST = 0.40
DAY0 = 22 * 3600                                   # търговският ден на златото започва в 22:00 UTC

BASE = dict(block="ob", stop="sweep", tp="liq", min_rr=2.0, tp_r=3.0, piv=3, ipiv=2, liq_h=24, mss_bars=12,
            wait=24, disp=0.0, news=True, news_min=30, hours=(7, 20), bias=None, tm=False, tm_n=10000,
            max_day=3, buf=0.1)
LIVE = BASE
SHOW = [("Снайпер: ликвидност + смяна на структурата + order block", LIVE),
        ("Снайпер с breaker block", dict(LIVE, block="breaker")),
        ("Order block или breaker, който дойде пръв", dict(LIVE, block="any")),
        ("Стоп под order block (по-тесен, по-голяма сделка)", dict(LIVE, stop="block")),
        ("Само със силна свещ при смяната на структурата (тяло >= 1 ATR)", dict(LIVE, disp=1.0)),
        ("Само в посоката на HalfTrend (15 мин)", dict(LIVE, bias="ht")),
        ("С Time Machine (10 000 повторения)", dict(LIVE, tm=True)),
        ("Цел винаги 3 пъти риска", dict(LIVE, tp="r")),
        ("Без филтъра за новини", dict(LIVE, news=False))]


def day_key(t):
    return (t + 86400 - DAY0) // 86400


def atr(bars, n=14):
    out, a = [], None
    for i, b in enumerate(bars):
        tr = b["h"] - b["l"] if i == 0 else max(b["h"] - b["l"], abs(b["h"] - bars[i - 1]["c"]), abs(b["l"] - bars[i - 1]["c"]))
        a = tr if a is None else (a * (n - 1) + tr) / n
        out.append(a)
    return out


def pivots(bars, k):
    """Върхове и дъна с k свещи от всяка страна. Потвърдени са k свещи по-късно."""
    hi, lo = [], []
    for i in range(k, len(bars) - k):
        h, l = bars[i]["h"], bars[i]["l"]
        if all(h > bars[j]["h"] for j in range(i - k, i)) and all(h >= bars[j]["h"] for j in range(i + 1, i + k + 1)):
            hi.append(i)
        if all(l < bars[j]["l"] for j in range(i - k, i)) and all(l <= bars[j]["l"] for j in range(i + 1, i + k + 1)):
            lo.append(i)
    return hi, lo


class Liq:
    """Нивата на ликвидност към свещ i (само това, което ботът знае в момента)."""

    def __init__(self, bars, P):
        self.b = bars
        self.T = [b["t"] for b in bars]
        self.P = P
        self.hi, self.lo = pivots(bars, P["piv"])
        days = {}
        for i, b in enumerate(bars):
            d = days.setdefault(day_key(b["t"]), [b["h"], b["l"], None, None])
            d[0] = max(d[0], b["h"])
            d[1] = min(d[1], b["l"])
            if (b["t"] + 7200) % 86400 < 9 * 3600:     # Азия: 22:00-07:00 UTC
                d[2] = b["h"] if d[2] is None else max(d[2], b["h"])
                d[3] = b["l"] if d[3] is None else min(d[3], b["l"])
        self.days = days

    def levels(self, i, side):
        """side=+1: дъната отдолу (там са стоповете на купувачите), -1: върховете отгоре.
        Връща [(цена, име, от коя свещ е в сила)] за нивата, известни към свещ i."""
        b = self.b
        t = b[i]["t"]
        k = self.P["piv"]
        out = []
        dk = day_key(t)
        d0i = bisect.bisect_left(self.T, (dk - 1) * 86400 + DAY0)       # началото на днешния ден
        d = self.days.get(dk - 1)
        if d:
            out.append((d[1] if side > 0 else d[0], "вчерашното дъно" if side > 0 else "вчерашния връх", d0i))
        d0 = self.days.get(dk)
        if d0 and d0[2] is not None and (t + 7200) % 86400 >= 9 * 3600:
            a7 = bisect.bisect_left(self.T, (dk - 1) * 86400 + DAY0 + 9 * 3600)
            if a7 < i:
                out.append((d0[3] if side > 0 else d0[2], "дъното на Азия" if side > 0 else "върха на Азия", a7))
        lst = self.lo if side > 0 else self.hi
        a = bisect.bisect_left(lst, bisect.bisect_left(self.T, t - self.P["liq_h"] * 3600))
        z = bisect.bisect_right(lst, i - 1 - k)
        for j in lst[a:z]:
            out.append((b[j]["l"] if side > 0 else b[j]["h"],
                        ("дъно от " if side > 0 else "връх от ") + time.strftime("%d.%m %H:%M", time.gmtime(b[j]["t"])), j + 1))
        return out


def taken(bars, a, z, p, side):
    """Взето ли е нивото p между свещи a и z-1 (за дъно: low < p)."""
    for j in range(max(0, a), z):
        if (bars[j]["l"] < p) if side > 0 else (bars[j]["h"] > p):
            return True
    return False


def news_near(red, t, minutes):
    k = bisect.bisect_left(red, t - minutes * 60)
    return red[k] if k < len(red) and red[k] <= t + minutes * 60 else None


def setups(bars, P, red=None, bias=None):
    """Намира setup-ите: прибиране на ликвидност -> смяна на структурата -> блок за вход."""
    A = atr(bars)
    L = Liq(bars, P)
    ihi, ilo = pivots(bars, P["ipiv"])
    out = []
    i = 20
    n = len(bars)
    while i < n:
        b = bars[i]
        found = None
        for side in (1, -1):
            lv = L.levels(i, side)
            # прибиране: свещ i минава нивото и затваря обратно
            hit = []
            for p, name, since in lv:
                if (b["l"] < p < b["c"]) if side > 0 else (b["h"] > p > b["c"]):
                    if not taken(bars, since, i, p, side):          # нивото не е взето по-рано
                        hit.append((p, name))
            if not hit:
                continue
            # връх (за покупка) преди прибирането: последният вътрешен връх
            lst = ihi if side > 0 else ilo
            z = bisect.bisect_right(lst, i - 1 - P["ipiv"])
            if z == 0:
                continue
            sh = lst[z - 1]
            if i - sh > 48:
                continue
            lvl = bars[sh]["h"] if side > 0 else bars[sh]["l"]
            ext = b["l"] if side > 0 else b["h"]
            for m in range(i + 1, min(n, i + 1 + P["mss_bars"])):
                bm = bars[m]
                ext = min(ext, bm["l"]) if side > 0 else max(ext, bm["h"])
                if (bm["c"] > lvl) if side > 0 else (bm["c"] < lvl):
                    if P["disp"] and abs(bm["c"] - bm["o"]) < P["disp"] * A[m]:
                        break
                    found = dict(side=side, sweep_i=i, mss_i=m, sweep=ext, liq=hit, swing_i=sh, level=lvl, atr=A[m])
                    break
                if (bm["l"] < ext - 3 * A[m]) if side > 0 else (bm["h"] > ext + 3 * A[m]):
                    break
            if found:
                break
        if not found:
            i += 1
            continue
        s = found
        side, m = s["side"], s["mss_i"]
        # order block: последната свещ срещу посоката между прибирането и смяната
        ob = None
        for j in range(m - 1, s["sweep_i"] - 1, -1):
            if (bars[j]["c"] < bars[j]["o"]) if side > 0 else (bars[j]["c"] > bars[j]["o"]):
                ob = j
                break
        if ob is None:
            ob = s["sweep_i"]
        # breaker: последната свещ в посоката на сделката преди спускането от върха към прибирането
        br = None
        lo_i = min(range(s["swing_i"], m + 1), key=lambda j: bars[j]["l"] if side > 0 else -bars[j]["h"])
        for j in range(lo_i - 1, s["swing_i"] - 1, -1):
            if (bars[j]["c"] > bars[j]["o"]) if side > 0 else (bars[j]["c"] < bars[j]["o"]):
                br = j
                break
        zones = []
        if P["block"] in ("ob", "any"):
            zones.append(("order block", ob))
        if P["block"] in ("breaker", "any") and br is not None:
            # breaker-ът трябва вече да е пробит от затварянето при смяната на структурата
            if (bars[m]["c"] > bars[br]["h"]) if side > 0 else (bars[m]["c"] < bars[br]["l"]):
                zones.append(("breaker block", br))
        sl0 = s["sweep"] - P["buf"] * s["atr"] * side
        for name, j in zones:
            top = bars[j]["h"] if side > 0 else bars[j]["l"]
            bot = bars[j]["l"] if side > 0 else bars[j]["h"]
            entry = top
            sl = sl0 if P["stop"] == "sweep" else bot - P["buf"] * s["atr"] * side
            if (entry - sl) * side <= 0.5:
                continue
            if (bars[m]["c"] - entry) * side < 0:
                continue                               # цената вече е под блока
            out.append(dict(s, block=name, bi=j, zone=(round(min(top, bot), 2), round(max(top, bot), 2)), entry=entry, sl=sl,
                            t=bars[m]["t"] + 300, skip=[]))
        i = m + 1
    # цели: следващата ликвидност отгоре, поне min_rr
    for s in out:
        side, entry, sl = s["side"], s["entry"], s["sl"]
        r = (entry - sl) * side
        tp = None
        if P["tp"] == "liq":
            cands = sorted(p for p, _, since in L.levels(s["mss_i"] + 1, -side)
                           if (p - entry) * side >= P["min_rr"] * r and not taken(bars, since, s["mss_i"] + 1, p, -side))
            if cands:
                tp = cands[0] if side > 0 else cands[-1]
        s["tp"] = tp if tp is not None else entry + P["tp_r"] * r * side
        g = time.gmtime(s["t"])
        if not (P["hours"][0] <= g.tm_hour < P["hours"][1]):
            s["skip"].append(f"извън часовете {P['hours'][0]}:00-{P['hours'][1]}:00 UTC")
        if P["news"] and red:
            nt = news_near(red, s["t"], P["news_min"])
            if nt:
                s["skip"].append("червена новина за USD " + time.strftime("%d.%m %H:%M UTC", time.gmtime(nt)))
        if bias is not None:
            d = bias(s["t"])
            if d and d != side:
                s["skip"].append("срещу HalfTrend")
    return out


def simulate(bars, sig, P, fx, b5=None, T5=None, cache=None):
    """Една позиция наведнъж. Лимитна поръчка на блока, валидна P['wait'] свещи. Ако в свещта на входа
    е и стопът, се брои стоп. После: първо стопът, после целта."""
    import halftrend as H
    T = [b["t"] for b in bars]
    trades, busy_until = [], 0
    for s in sorted(sig, key=lambda x: x["t"]):
        if s["skip"] or s["t"] < busy_until:
            continue
        side, entry, sl, tp = s["side"], s["entry"], s["sl"], s["tp"]
        i0 = bisect.bisect_left(T, s["t"])
        fill = None
        for j in range(i0, min(len(bars), i0 + P["wait"])):
            b = bars[j]
            if (b["h"] >= tp) if side > 0 else (b["l"] <= tp):
                break                                  # целта дойде преди входа
            if (b["l"] <= entry) if side > 0 else (b["h"] >= entry):
                fill = j
                break
        if fill is None:
            s["skip"].append("цената не се върна до блока")
            continue
        day = [x for x in trades if day_key(x["entry_t"]) == day_key(bars[fill]["t"])]
        if len(day) >= P["max_day"]:
            s["skip"].append(f"вече {len(day)} сделки днес")
            continue
        if P["tm"]:
            r = H.tm_for(b5, T5, bars[fill]["t"], entry, side, sl, tp, P["tm_n"], cache)
            s["tm"] = r
            if r is None or r["exp_r"] <= 0:
                s["skip"].append("Time Machine против" if r else "Time Machine: няма 20 дни данни")
                continue
        px0 = min(entry, bars[fill]["o"]) if side > 0 else max(entry, bars[fill]["o"])
        dist = (px0 - sl) * side
        oz = RISK * fx / (dist + COST)
        ex = None
        for j in range(fill, len(bars)):
            b = bars[j]
            if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
                ex = (j, min(sl, b["o"]) if side > 0 and j > fill else (max(sl, b["o"]) if j > fill else sl), "стоп")
                break
            if j > fill and ((b["h"] >= tp) if side > 0 else (b["l"] <= tp)):
                ex = (j, max(tp, b["o"]) if side > 0 else min(tp, b["o"]), "цел")
                break
        opn = ex is None
        if opn:
            ex = (len(bars) - 1, bars[-1]["c"], "отворена")
        j, px, why = ex
        pnl = ((px - px0) * side * oz - COST * oz) / fx
        trades.append({"entry_t": bars[fill]["t"], "exit_t": bars[j]["t"] + (300 if not opn else 0),
                       "side": "BUY" if side > 0 else "SELL", "entry": round(px0, 2), "exit": round(px, 2),
                       "sl": round(sl, 2), "tp": round(tp, 2), "reason": why, "pnl": round(pnl, 2),
                       "r": round(pnl / RISK, 2), "open": opn, "oz": round(oz, 2), "block": s["block"],
                       "liq": s["liq"][0][1]})
        busy_until = bars[j]["t"] + 300
    return trades


def ht_bias(bars5):
    import halftrend as H
    b15 = H.resample(bars5, 15)
    _, _, trend = H.signals(b15, H.VIDEO)
    T = [b["t"] for b in b15]

    def f(t):
        k = bisect.bisect_right(T, t - 900) - 1
        return (1 if trend[k] == 0 else -1) if k >= 0 and trend[k] is not None else 0
    return f


def run(bars5, P, fx, red=None, cache=None, bias=None):
    if P["bias"] == "ht" and bias is None:
        bias = ht_bias(bars5)
    sig = setups(bars5, P, red, bias if P["bias"] else None)
    T5 = [b["t"] for b in bars5]
    return simulate(bars5, sig, P, fx, bars5, T5, cache), sig
