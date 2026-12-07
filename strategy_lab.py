#!/usr/bin/env python3
"""
Лаборатория за стратегии на злато (GC=F). Честен тест:
  - 1ч бари за 2 години: параметрите се избират САМО по първата година (in-sample),
    а резултатът се гледа на втората година (out-of-sample), която стратегията не е "виждала".
  - Дневни бари от 2000 г.: избор на параметри по 2005-2015, проверка 2016-днес.
  - Портфейл от стратегиите, които са на плюс И в двете части; дневна/седмична/месечна статистика.
Риск €100 на сделка (1% от €10 000), разходи $0.40/oz.
  python strategy_lab.py        # пише data/lab_report.json
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

import gold_bot as gb
from million_moves import atr, ema, sma, supertrend

RISK = 100.0
COST = 0.40


def rsi(c, n):
    out, ag, al = [None] * len(c), None, None
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]
        g, l = max(ch, 0), max(-ch, 0)
        if i < n:
            ag = (ag or 0) + g / n
            al = (al or 0) + l / n
            continue
        if i == n:
            ag, al = (ag or 0) + g / n, (al or 0) + l / n
        else:
            ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out[i] = 100 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def hour(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).hour


def day(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ общ симулатор
def simulate(bars, sigs, A, fx, max_bars=200):
    """sigs: dict(i, side, sl_atr | stop, tp_r, trail_atr, exit(j)->bool, eod_hour). Една позиция наведнъж."""
    trades, busy = [], -1
    for s in sigs:
        i = s["i"] + 1
        if i >= len(bars) or i <= busy or A[s["i"]] is None:
            continue
        side, entry = s["side"], bars[i]["o"]
        a = A[s["i"]]
        sl = s["stop"] if "stop" in s else entry - side * s.get("sl_atr", 2.0) * a
        dist = (entry - sl) * side
        if dist <= 0.05 * a:
            continue
        tp = entry + side * s["tp_r"] * dist if s.get("tp_r") else s.get("tp")
        if tp is not None and (tp - entry) * side <= 0:
            continue
        tr = s.get("trail_atr")
        oz = RISK * fx / (dist + COST)
        best = entry
        ex = None
        for j in range(i, min(len(bars), i + s.get("max_bars", max_bars))):
            b = bars[j]
            o = b["o"] if j > i else entry
            if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
                ex = (j, min(sl, o) if side > 0 else max(sl, o), "стоп")
                break
            if tp is not None and ((b["h"] >= tp) if side > 0 else (b["l"] <= tp)):
                ex = (j, max(tp, o) if side > 0 else min(tp, o), "цел")
                break
            if s.get("eod_hour") is not None and hour(b["t"]) >= s["eod_hour"] and j > i:
                ex = (j, b["c"], "край на сесията")
                break
            if s.get("exit") and s["exit"](j):
                ex = (j, b["c"], "изход")
                break
            if tr:
                best = max(best, b["h"]) if side > 0 else min(best, b["l"])
                nsl = best - side * tr * a
                sl = max(sl, nsl) if side > 0 else min(sl, nsl)
        still_open = False
        if ex is None:
            j = min(len(bars), i + s.get("max_bars", max_bars)) - 1
            still_open = i + s.get("max_bars", max_bars) > len(bars)
            ex = (j, bars[j]["c"], "отворена" if still_open else "време")
        j, px, why = ex
        pnl = ((px - entry) * side * oz - COST * oz) / fx
        trades.append({"entry_t": bars[i]["t"], "exit_t": bars[j]["t"], "side": "BUY" if side > 0 else "SELL",
                       "entry": round(entry, 2), "exit": round(px, 2), "reason": why, "pnl": round(pnl, 2),
                       "r": round(pnl / RISK, 2), "open": still_open, "sl": round(sl, 2), "oz": round(oz, 2)})
        busy = j
    return trades


# ------------------------------------------------------------------ стратегии (1ч)
def ctx(bars):
    c = [b["c"] for b in bars]
    return {"c": c, "A": atr(bars, 14), "e20": ema(c, 20), "e50": ema(c, 50), "e200": ema(c, 200),
            "s5": sma(c, 5), "r2": rsi(c, 2), "r14": rsi(c, 14), "h": [hour(b["t"]) for b in bars]}


def s_donchian(bars, X, n=20, trail=3.0, trend=False):
    out = []
    for i in range(n, len(bars)):
        hi = max(b["h"] for b in bars[i - n:i])
        lo = min(b["l"] for b in bars[i - n:i])
        c = X["c"][i]
        if c > hi and (not trend or (X["e200"][i] and c > X["e200"][i])):
            out.append({"i": i, "side": 1, "sl_atr": 2.0, "trail_atr": trail})
        elif c < lo and (not trend or (X["e200"][i] and c < X["e200"][i])):
            out.append({"i": i, "side": -1, "sl_atr": 2.0, "trail_atr": trail})
    return out


def s_ema_cross(bars, X, f=20, s=50, trail=3.0):
    ef, es = ema(X["c"], f), ema(X["c"], s)
    out = []
    for i in range(1, len(bars)):
        if None in (ef[i], es[i], ef[i - 1], es[i - 1]):
            continue
        if ef[i - 1] <= es[i - 1] and ef[i] > es[i]:
            out.append({"i": i, "side": 1, "sl_atr": 2.5, "trail_atr": trail})
        elif ef[i - 1] >= es[i - 1] and ef[i] < es[i]:
            out.append({"i": i, "side": -1, "sl_atr": 2.5, "trail_atr": trail})
    return out


def s_rsi2(bars, X, lo=10, both=True, mb=10):
    c, r2, e200, s5 = X["c"], X["r2"], X["e200"], X["s5"]
    out = []
    for i in range(1, len(bars)):
        if None in (r2[i], e200[i], s5[i]):
            continue
        if r2[i] < lo and c[i] > e200[i]:
            out.append({"i": i, "side": 1, "sl_atr": 3.0, "max_bars": mb, "exit": (lambda j: s5[j] is not None and c[j] > s5[j])})
        elif both and r2[i] > 100 - lo and c[i] < e200[i]:
            out.append({"i": i, "side": -1, "sl_atr": 3.0, "max_bars": mb, "exit": (lambda j: s5[j] is not None and c[j] < s5[j])})
    return out


def s_pullback(bars, X, tp_r=2.0):
    """Тренд (EMA50 > EMA200), свещта докосва EMA20 и затваря над нея -> купува (и обратното)."""
    c, e20, e50, e200 = X["c"], X["e20"], X["e50"], X["e200"]
    out = []
    for i in range(1, len(bars)):
        if None in (e20[i], e50[i], e200[i]):
            continue
        b = bars[i]
        if e50[i] > e200[i] and b["l"] <= e20[i] < c[i] and c[i - 1] > e20[i - 1]:
            out.append({"i": i, "side": 1, "sl_atr": 1.5, "tp_r": tp_r, "max_bars": 48})
        elif e50[i] < e200[i] and b["h"] >= e20[i] > c[i] and c[i - 1] < e20[i - 1]:
            out.append({"i": i, "side": -1, "sl_atr": 1.5, "tp_r": tp_r, "max_bars": 48})
    return out


def s_session_bo(bars, X, r0=0, r1=7, until=12, eod=20, tp_r=2.0):
    """Диапазон r0-r1 ч UTC (Азия), пробив със затваряне до `until` ч -> вход, стоп = другия край, затваря в eod ч."""
    out, cur, rng, done = [], None, None, set()
    for i, b in enumerate(bars):
        d, h = day(b["t"]), X["h"][i]
        if d != cur:
            cur, rng = d, [None, None]
        if r0 <= h < r1:
            rng = [b["h"] if rng[0] is None else max(rng[0], b["h"]), b["l"] if rng[1] is None else min(rng[1], b["l"])]
            continue
        if rng[0] is None or d in done or not (r1 <= h < until):
            continue
        if X["c"][i] > rng[0]:
            out.append({"i": i, "side": 1, "stop": rng[1], "tp_r": tp_r, "eod_hour": eod, "max_bars": 24})
            done.add(d)
        elif X["c"][i] < rng[1]:
            out.append({"i": i, "side": -1, "stop": rng[0], "tp_r": tp_r, "eod_hour": eod, "max_bars": 24})
            done.add(d)
    return out


def s_hour_drift(bars, X, h_in=0, h_out=8, side=1):
    """Сезонност в рамките на деня: влиза в h_in ч UTC, излиза в h_out ч (стоп 3xATR)."""
    out = []
    for i, b in enumerate(bars):
        if X["h"][i] == (h_in - 1) % 24:
            hh = h_out
            out.append({"i": i, "side": side, "sl_atr": 3.0, "max_bars": 24,
                        "exit": (lambda j, hh=hh: X["h"][j] == (hh - 1) % 24)})
    return out


def s_supertrend(bars, X, sens=2.5, n=11, smart=True):
    st, _ = supertrend(bars, sens, n)
    c, e200, s13 = X["c"], X["e200"], sma(X["c"], 13)
    out = []
    for i in range(1, len(bars)):
        if None in (st[i], st[i - 1], s13[i], e200[i]):
            continue
        up = c[i - 1] > e200[i - 1] and c[i] > e200[i] if e200[i - 1] else False
        if c[i - 1] <= st[i - 1] and c[i] > st[i] and c[i] >= s13[i] and (up or not smart):
            out.append({"i": i, "side": 1, "sl_atr": 3.0, "trail_atr": 3.0})
        elif c[i - 1] >= st[i - 1] and c[i] < st[i] and c[i] <= s13[i] and (not up or not smart):
            out.append({"i": i, "side": -1, "sl_atr": 3.0, "trail_atr": 3.0})
    return out


def s_bb_mr(bars, X, k=2.0):
    c, e200 = X["c"], X["e200"]
    m = sma(c, 20)
    sd = [None] * len(c)
    for i in range(19, len(c)):
        w = c[i - 19:i + 1]
        mu = sum(w) / 20
        sd[i] = (sum((x - mu) ** 2 for x in w) / 20) ** .5
    out = []
    for i in range(20, len(bars)):
        if None in (m[i], sd[i], e200[i]):
            continue
        if c[i] < m[i] - k * sd[i] and c[i] > e200[i]:
            out.append({"i": i, "side": 1, "sl_atr": 2.5, "max_bars": 24, "exit": (lambda j: m[j] is not None and c[j] >= m[j])})
        elif c[i] > m[i] + k * sd[i] and c[i] < e200[i]:
            out.append({"i": i, "side": -1, "sl_atr": 2.5, "max_bars": 24, "exit": (lambda j: m[j] is not None and c[j] <= m[j])})
    return out


def s_wsb(bars, X):
    import wsb
    sigs, _ = wsb.signals(bars)
    return [{"i": s["i"], "side": s["side"], "sl_atr": 2.0, "tp_r": None, "trail_atr": 2.0} for s in sigs]


# ------------------------------------------------------------------ "Trade with Pat": 3 индикатора
def pivots(bars, k):
    """Потвърдени върхове/дъна: (индекс на потвърждаване, индекс на върха, цена, тип)."""
    out = []
    for i in range(k, len(bars) - k):
        w = bars[i - k:i + k + 1]
        if bars[i]["h"] == max(b["h"] for b in w):
            out.append((i + k, i, bars[i]["h"], "H"))
        if bars[i]["l"] == min(b["l"] for b in w):
            out.append((i + k, i, bars[i]["l"], "L"))
    return sorted(out)


def s_fib_pullback(bars, X, piv=3, stop="swing", tgt="high", min_red=3, min_leg_atr=2.0):
    """EMA200 = посока. Импулс от дъно до връх (Фибоначи), чака отдръпване под 50% (discount, до 78.6%)
    с поне `min_red` червени свещи, и бича свещ там -> купува. Стоп под дъното (или под 78.6%),
    цел върхът на импулса (или 2R). Огледално за продажби под EMA200."""
    c, e200, A = X["c"], X["e200"], X["A"]
    pv = pivots(bars, piv)
    out, p = [], 0
    lastL = lastH = None
    leg = None                                  # (side, start_px, end_px, end_idx)
    used = set()
    for j in range(len(bars)):
        while p < len(pv) and pv[p][0] <= j:
            _, idx, px, typ = pv[p]
            p += 1
            if typ == "L":
                if lastH and lastL and lastH[0] > lastL[0]:
                    pass
                lastL = (idx, px)
                if lastH and lastH[0] < idx:     # падащ импулс: връх -> дъно
                    leg = (-1, lastH[1], px, idx)
            else:
                lastH = (idx, px)
                if lastL and lastL[0] < idx:     # растящ импулс: дъно -> връх
                    leg = (1, lastL[1], px, idx)
        if not leg or e200[j] is None or A[j] is None or j <= leg[3]:
            continue
        side, a, b, end = leg
        size = (b - a) * side
        if size < min_leg_atr * A[j] or (end, side) in used:
            continue
        if side > 0 and not c[j] > e200[j] or side < 0 and not c[j] < e200[j]:
            continue
        f50, f786 = b - side * 0.5 * size, b - side * 0.786 * size
        bar = bars[j]
        if (bar["l"] <= a) if side > 0 else (bar["h"] >= a):      # счупи началото на импулса -> невалидно
            used.add((end, side))
            continue
        red = sum(1 for x in bars[end + 1:j + 1] if (x["c"] < x["o"]) == (side > 0))
        in_zone = (bar["l"] <= f50 and bar["c"] > f786) if side > 0 else (bar["h"] >= f50 and bar["c"] < f786)
        confirm = (bar["c"] > bar["o"]) if side > 0 else (bar["c"] < bar["o"])
        if in_zone and confirm and red >= min_red:
            st = (a - 0.1 * A[j] * side) if stop == "swing" else (f786 - 0.3 * A[j] * side)
            sig = {"i": j, "side": side, "stop": st, "max_bars": 72}
            if tgt == "high":
                sig["tp"] = b
            else:
                sig["tp_r"] = 2.0
            out.append(sig)
            used.add((end, side))
    return out


def s_session_reversal(bars, X, tight=1.0, push=1.0, trend=True, tgt="2r", eod=21):
    """Тесен Токио (00-09 UTC) -> агресивен Лондон (07-13) -> обръщане в началото на Ню Йорк (13:00)
    в посоката на EMA200. Стоп зад екстремума на Лондон, цел 2R или обратно в Токио диапазона."""
    c, e200, A = X["c"], X["e200"], X["A"]
    days = {}
    for i, b in enumerate(bars):
        days.setdefault(day(b["t"]), []).append(i)
    hist, out = [], []
    for d in sorted(days):
        idx = days[d]
        tk = [i for i in idx if X["h"][i] < 9]
        ld = [i for i in idx if 7 <= X["h"][i] < 13]
        sig_i = [i for i in idx if X["h"][i] == 12]
        if len(tk) < 6 or len(ld) < 4 or not sig_i:
            continue
        thi, tlo = max(bars[i]["h"] for i in tk), min(bars[i]["l"] for i in tk)
        tr = thi - tlo
        med = sorted(hist[-20:])[len(hist[-20:]) // 2] if len(hist) >= 10 else None
        hist.append(tr)
        if med is None or tr > tight * med:
            continue
        lhi, llo = max(bars[i]["h"] for i in ld), min(bars[i]["l"] for i in ld)
        up, dn = lhi - thi, tlo - llo
        i = sig_i[0]
        if e200[i] is None or A[i] is None:
            continue
        if up >= push * tr and up > dn:
            side, st = -1, lhi + 0.2 * A[i]
        elif dn >= push * tr and dn > up:
            side, st = 1, llo - 0.2 * A[i]
        else:
            continue
        if trend and ((side > 0 and c[i] < e200[i]) or (side < 0 and c[i] > e200[i])):
            continue
        sig = {"i": i, "side": side, "stop": st, "eod_hour": eod, "max_bars": 12}
        if tgt == "2r":
            sig["tp_r"] = 2.0
        else:
            sig["tp"] = thi if side < 0 else tlo
        out.append(sig)
    return out


def s_ema200_bounce(bars, X, tp_r=2.0, above=20):
    """Цената е над EMA200 поне `above` свещи, докосва я и затваря над нея -> купува (EMA като подкрепа)."""
    c, e200 = X["c"], X["e200"]
    out = []
    for i in range(above + 1, len(bars)):
        if e200[i] is None or e200[i - above] is None:
            continue
        b = bars[i]
        if all(c[k] > e200[k] for k in range(i - above, i)) and b["l"] <= e200[i] < c[i]:
            out.append({"i": i, "side": 1, "sl_atr": 1.5, "tp_r": tp_r, "max_bars": 48})
        elif all(c[k] < e200[k] for k in range(i - above, i)) and b["h"] >= e200[i] > c[i]:
            out.append({"i": i, "side": -1, "sl_atr": 1.5, "tp_r": tp_r, "max_bars": 48})
    return out


PAT_1H = {
    "Pat: Фибоначи отдръпване (discount) + EMA200": (s_fib_pullback, [dict(piv=p, stop=s, tgt=t, min_red=r) for p in (3, 5) for s in ("swing", "786") for t in ("high", "2r") for r in (2, 3)]),
    "Pat: тесен Токио -> Лондон -> обръщане в NY": (s_session_reversal, [dict(tight=t, push=p, trend=tr, tgt=g) for t in (0.8, 1.0) for p in (0.5, 1.0) for tr in (True, False) for g in ("2r", "tokyo")]),
    "Pat: отскок от EMA200": (s_ema200_bounce, [dict(tp_r=r, above=a) for r in (1.5, 2.0, 3.0) for a in (10, 20)]),
}


FAMILIES_1H = {
    "Donchian пробив (тренд)": (s_donchian, [dict(n=n, trail=t, trend=f) for n in (20, 50, 100) for t in (2.0, 3.0) for f in (False, True)]),
    "EMA кросоувър + трейлинг": (s_ema_cross, [dict(f=f, s=s, trail=t) for f, s in ((10, 30), (20, 50), (50, 200)) for t in (2.0, 3.0)]),
    "RSI(2) връщане по тренда": (s_rsi2, [dict(lo=lo, both=b, mb=mb) for lo in (5, 10, 20) for b in (True, False) for mb in (10, 24)]),
    "Отдръпване до EMA20 в тренд": (s_pullback, [dict(tp_r=r) for r in (1.0, 1.5, 2.0, 3.0)]),
    "Азиатски диапазон -> пробив в Лондон": (s_session_bo, [dict(r0=0, r1=r1, until=u, eod=e, tp_r=tp) for r1 in (6, 7, 8) for u in (11, 13) for e in (16, 20) for tp in (1.0, 2.0)]),
    "Пробив на първия час в Ню Йорк": (s_session_bo, [dict(r0=13, r1=14, until=u, eod=e, tp_r=tp) for u in (16, 18) for e in (19, 21) for tp in (1.0, 2.0, 3.0)]),
    "Сезонност по часове (вход/изход)": (s_hour_drift, [dict(h_in=a, h_out=b, side=sd) for a in range(0, 24, 2) for b in range(2, 25, 2) if 2 <= (b - a) % 24 <= 12 for sd in (1, -1)]),
    "Supertrend (Million Moves) + трейлинг": (s_supertrend, [dict(sens=s, n=n, smart=sm) for s in (2.0, 2.5, 3.0) for n in (11, 14) for sm in (True, False)]),
    "Bollinger връщане по тренда": (s_bb_mr, [dict(k=k) for k in (2.0, 2.5, 3.0)]),
    "WSB (кутия от фитили)": (s_wsb, [dict()]),
}
FAMILIES_1H.update(PAT_1H)


def score(st):
    if st["n"] < 15 or not st["pf"]:
        return -9
    return st["pf"]


def run_lab(bars, families, fx, split_t, min_is=15):
    X = ctx(bars)
    rows = []
    for name, (fn, grid) in families.items():
        res = []
        for g in grid:
            tr = simulate(bars, fn(bars, X, **g), X["A"], fx)
            ins = [t for t in tr if t["entry_t"] < split_t]
            oos = [t for t in tr if t["entry_t"] >= split_t]
            res.append((g, gb.stats(ins, 10000), gb.stats(oos, 10000), oos))
        best = max(res, key=lambda r: score(r[1]))
        oos_pfs = sorted((r[2]["pf"] or 0) for r in res if r[2]["n"] >= 10)
        pos_share = round(100 * sum(1 for r in res if r[2]["pnl"] > 0) / len(res))
        is_share = round(100 * sum(1 for r in res if r[1]["pnl"] > 0) / len(res))
        rows.append({"name": name, "params": best[0], "is": best[1], "oos": best[2], "trades_oos": best[3],
                     "grid": len(grid), "oos_pos_share": pos_share, "is_pos_share": is_share,
                     "oos_median_pf": oos_pfs[len(oos_pfs) // 2] if oos_pfs else None})
        b = best
        print(f"{name:40} IS: {b[1]['n']:>4} сд PF {str(b[1]['pf']):>5} {b[1]['pnl']:>+8.0f} | OOS: {b[2]['n']:>4} сд PF {str(b[2]['pf']):>5} "
              f"{b[2]['pnl']:>+8.0f} DD {b[2]['dd']:>5.0f} | вариантите на +: IS {is_share}% OOS {pos_share}% | {b[0]}", flush=True)
    return rows


def portfolio(rows, start_t, end_t, robust=False):
    # изборът е САМО по първата година (иначе е гледане в бъдещето)
    pick = [r for r in rows if r["is"]["pf"] and r["is"]["pf"] > 1.1 and r["is"]["n"] >= 30
            and (not robust or r["is_pos_share"] >= 60)]
    daily = {}
    for r in pick:
        for t in r["trades_oos"]:
            d = day(t["exit_t"])
            daily[d] = daily.get(d, 0) + t["pnl"]
    days_all = []
    t = start_t - start_t % 86400
    while t < end_t:
        if datetime.fromtimestamp(t, tz=timezone.utc).weekday() < 5:
            days_all.append(day(t))
        t += 86400
    days_all = sorted(set(days_all) | set(daily))          # + неделните вечери (Sunday open), ако има изходи тогава
    series = [daily.get(d, 0.0) for d in days_all]
    eq = peak = dd = 0.0
    for v in series:
        eq += v
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    weeks, months = {}, {}
    for d, v in zip(days_all, series):
        dt = datetime.strptime(d, "%Y-%m-%d")
        weeks[dt.strftime("%G-%V")] = weeks.get(dt.strftime("%G-%V"), 0) + v
        months[d[:7]] = months.get(d[:7], 0) + v
    corr = {}
    for a in pick:
        for b in pick:
            if a["name"] >= b["name"]:
                continue
            da, db = {}, {}
            for t in a["trades_oos"]:
                da[day(t["exit_t"])] = da.get(day(t["exit_t"]), 0) + t["pnl"]
            for t in b["trades_oos"]:
                db[day(t["exit_t"])] = db.get(day(t["exit_t"]), 0) + t["pnl"]
            xa = [da.get(d, 0) for d in days_all]
            xb = [db.get(d, 0) for d in days_all]
            ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
            cov = sum((p - ma) * (q - mb) for p, q in zip(xa, xb))
            va = sum((p - ma) ** 2 for p in xa) ** .5
            vb = sum((q - mb) ** 2 for q in xb) ** .5
            corr[f"{a['name']} | {b['name']}"] = round(cov / (va * vb), 2) if va and vb else None
    active = [v for v in series if v != 0]
    return {"strategies": [r["name"] for r in pick], "total": round(eq, 2), "max_dd": round(dd, 2),
            "days": len(series), "active_days": len(active),
            "pos_days_pct": round(100 * sum(1 for v in series if v > 0) / len(series), 1),
            "pos_active_days_pct": round(100 * sum(1 for v in active if v > 0) / max(1, len(active)), 1),
            "pos_weeks_pct": round(100 * sum(1 for v in weeks.values() if v > 0) / len(weeks), 1),
            "pos_months_pct": round(100 * sum(1 for v in months.values() if v > 0) / len(months), 1),
            "months": {k: round(v, 2) for k, v in sorted(months.items())},
            "worst_day": round(min(series), 2), "best_day": round(max(series), 2),
            "avg_day": round(eq / len(series), 2), "trades": sum(r["oos"]["n"] for r in pick), "corr": corr}


# ------------------------------------------------------------------ дневни данни (20+ години)
def daily_families():
    def tsmom(bars, X, look=126, hold=21):
        out = []
        c = X["c"]
        for i in range(look, len(bars), hold):
            side = 1 if c[i] > c[i - look] else -1
            out.append({"i": i, "side": side, "sl_atr": 4.0, "max_bars": hold})
        return out
    return {
        "Donchian пробив (дневни)": (s_donchian, [dict(n=n, trail=t, trend=f) for n in (20, 55, 100) for t in (3.0, 4.0) for f in (False, True)]),
        "EMA кросоувър (дневни)": (s_ema_cross, [dict(f=f, s=s, trail=t) for f, s in ((20, 50), (50, 200)) for t in (3.0, 5.0)]),
        "RSI(2) връщане (дневни)": (s_rsi2, [dict(lo=lo, both=b, mb=mb) for lo in (5, 10) for b in (True, False) for mb in (5, 10)]),
        "Моментум 6 месеца (дневни)": (tsmom, [dict(look=l, hold=h) for l in (63, 126, 252) for h in (21, 63)]),
    }


def main():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    import wsb
    fx = gb.eurusd()
    now = int(time.time())
    h1 = [b for b in wsb.fetch("730d", "60m") if b["t"] + 3600 <= now]
    split = h1[0]["t"] + (h1[-1]["t"] - h1[0]["t"]) // 2
    print(f"1ч: {len(h1)} бара, {gb.ts(h1[0]['t'])} .. {gb.ts(h1[-1]['t'])}, граница IS/OOS {gb.ts(split)}")
    print(f"злато IS: {h1[0]['o']:.0f} -> {min(h1, key=lambda b: abs(b['t'] - split))['c']:.0f}, OOS -> {h1[-1]['c']:.0f}")
    rows = run_lab(h1, FAMILIES_1H, fx, split)
    port = portfolio(rows, split, h1[-1]["t"])
    rport = portfolio(rows, split, h1[-1]["t"], robust=True)
    print("\nСТАБИЛЕН ПОРТФЕЙЛ (по 1-вата година: PF>1.1 и >=60% от вариантите на +):", json.dumps({k: v for k, v in rport.items() if k not in ("corr",)}, ensure_ascii=False))
    print("\nПОРТФЕЙЛ (само out-of-sample):", json.dumps({k: v for k, v in port.items() if k not in ("months", "corr")}, ensure_ascii=False))
    print("корелации:", port["corr"])
    print("по месеци:", port["months"])
    for k in (1, 2, 3):
        print(f"риск €{100 * k}/сделка: за година {port['total'] * k:+.0f} €, макс. просадка {port['max_dd'] * k:.0f} € ({port['max_dd'] * k / 100:.0f}% от €10 000)")
    d1 = [b for b in wsb.fetch("20y", "1d") if b["t"] + 86400 <= now]
    dsplit = int(datetime(2016, 1, 1, tzinfo=timezone.utc).timestamp())
    print(f"\nДневни: {len(d1)} бара от {gb.ts(d1[0]['t'])}, IS до 2016, OOS 2016-днес")
    drows = run_lab(d1, daily_families(), fx, dsplit)
    for r in rows + drows:
        r.pop("trades_oos", None)
    rep = {"generated": now, "split": split, "h1_from": h1[0]["t"], "h1_to": h1[-1]["t"], "rows": rows,
           "portfolio": port, "robust_portfolio": rport, "daily_rows": drows}
    with open(os.path.join(gb.DATA, "lab_report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
