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
"""
import bisect
import json
import os
import sys
import time

import gold_bot as gb

STATE = os.path.join(gb.DATA, "ht_state.json")
REPORT = os.path.join(gb.DATA, "ht_report.json")          # последните ~60 дни (Yahoo GC=F)
YEAR = os.path.join(gb.DATA, "ht_year.json")              # последните 3 години (Dukascopy XAUUSD)
RISK = 100.0                                              # € риск на сделка (1% от €10 000)
COST = 0.40                                               # $ на унция спред + комисионна

VIDEO = dict(tf=15, amp=20, dev=2.0, base=3.0, tp=2, swing=True, piv=5, look=96, flip_exit=True)
SHOW = [("Както във видеото: 15 мин, цел TP2 (1:2), пропуска сигнали с връх/дъно на пътя", VIDEO),
        ("Всеки сигнал, без проверката за връх/дъно на пътя", dict(VIDEO, swing=False)),
        ("Цел TP1 (1:1)", dict(VIDEO, tp=1)),
        ("Цел TP3 (1:3), както я брои таблицата на индикатора", dict(VIDEO, tp=3)),
        ("Същите правила на 1-часова графика", dict(VIDEO, tf=60)),
        ("Същите правила на 5-мин графика", dict(VIDEO, tf=5))]
LIVE = VIDEO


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


# ------------------------------------------------------------------ сигнали и сделки
def signals(bars, P):
    line, trend, atr2 = halftrend(bars, P["amp"], P["dev"])
    ph, pl = pivots(bars, P["piv"]) if P["swing"] else ([], [])
    out = []
    for i in range(1, len(bars)):
        if atr2[i] is None or line[i] is None or trend[i] == trend[i - 1]:
            continue
        side = 1 if trend[i] == 0 else -1
        e = bars[i]["c"]
        d = atr2[i] * P["base"]
        s = {"i": i, "side": side, "entry": e, "sl": e - side * d,
             "tps": [e + side * d * k for k in (1, 2, 3)], "line": line[i]}
        if P["swing"]:
            s["block"] = blocker(bars, ph if side > 0 else pl, i, side, e, s["tps"][P["tp"] - 1], P["piv"], P["look"])
        out.append(s)
    return out, line, trend


def simulate(bars, sigs, P, fx, last_t=None):
    """Една позиция наведнъж. Вход на отварянето на следващата свещ (ботът вижда затворената свещ),
    стоп и цели където ги е сложил индикаторът. Ако в една свещ са и стопът, и целта, се брои стопът."""
    trades, busy = [], -1
    flips = [s["i"] for s in sigs]
    for s in sigs:
        i = s["i"] + 1
        if s.get("block") is not None or i >= len(bars) or s["i"] < busy:
            continue
        side, entry = s["side"], bars[i]["o"]
        sl, tp = s["sl"], s["tps"][P["tp"] - 1]
        if (entry - sl) * side <= 0 or (tp - entry) * side <= 0:
            continue                                       # цената отвори зад стопа или целта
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


def run(bars5, P, fx):
    bars = resample(bars5, P["tf"])
    sigs, line, trend = signals(bars, P)
    return simulate(bars, sigs, P, fx), sigs, bars, line, trend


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


def report(bars5, fx, src, spans):
    t1 = bars5[-1]["t"] + 300
    var = []
    for name, P in SHOW:
        tr, sigs, bars, _, _ = run(bars5, P, fx)
        tr = [t for t in tr if not t["open"]]
        skipped = sum(1 for s in sigs if s.get("block") is not None and s["i"] + 1 < len(bars) and bars[s["i"]]["t"] >= t1 - spans[-1][1] * 86400)
        per = periods(tr, t1, 10000.0, spans)
        var.append({"name": name, "params": P, "periods": per, "months": months(tr) if P is VIDEO else {},
                    "skipped": skipped, "trades": tr[-200:] if P is VIDEO else []})
        print(f"{name[:60]:60} " + " | ".join(f"{k[:12]} {p['n']:>4} сд {p['winrate']:>5}% {p['pnl']:>10} PF {p['pf']}" for k, p in per.items()))
    k0 = bisect.bisect_left([b["t"] for b in bars5], t1 - spans[-1][1] * 86400)
    return {"generated": int(time.time()), "from": bars5[k0]["t"], "to": t1, "source": src,
            "gold_pct": round(100 * (bars5[-1]["c"] / bars5[k0]["o"] - 1), 1), "variants": var}


LONG = (("Последния месец", 30), ("Последните 3 месеца", 91), ("Последната година", 366), ("Последните 3 години", 1096))
SHORT = (("Последната седмица", 7), ("Последния месец", 30), ("Всичките ~60 дни", 59))


def year_report(fx=None):
    import m5_cache
    bars = m5_cache.load(int(time.time()) - 1100 * 86400)
    rep = report(bars, fx or gb.eurusd(), "Dukascopy XAUUSD (спот)", LONG)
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
    allt, sigs, bars, line, trend = run(bars5, LIVE, fx)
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
        rep = report(bars5, fx, "Yahoo GC=F (фючърс)", SHORT)
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    yr = None
    if os.path.exists(YEAR):
        with open(YEAR, encoding="utf-8") as f:
            yr = json.load(f)
    if not yr or now - yr.get("generated", 0) > 7 * 86400:
        try:
            yr = year_report(fx)
        except Exception as e:
            print("ht година грешка", e)
    k0 = max(0, len(bars) - 300)                       # последните ~3 търговски дни (15-мин свещи)
    T = [b["t"] for b in bars]
    cut = T[k0] if T else now
    marks = [{"t": T[s["i"]], "side": s["side"], "entry": round(s["entry"], 2), "sl": round(s["sl"], 2),
              "tps": [round(x, 2) for x in s["tps"]], "block": round(s["block"], 2) if s.get("block") is not None else None}
             for s in sigs if s["i"] >= k0]
    last = sigs[-1] if sigs else None
    return {"params": LIVE, "started": st["started"], "trades": done, "open": opn, "px": round(px, 2) if px else None,
            "stats": gb.stats(done, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in done), 2), "bt": rep, "year": yr,
            "dir": (1 if trend[-1] == 0 else -1) if trend else 0,
            "last_sig": {"t": T[last["i"]], "side": last["side"], "entry": round(last["entry"], 2), "sl": round(last["sl"], 2),
                         "tps": [round(x, 2) for x in last["tps"]],
                         "block": round(last["block"], 2) if last.get("block") is not None else None} if last else None,
            "recent": [t for t in allt if t["entry_t"] >= cut],
            "marks": marks,
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2)] for b in bars[k0:]],
            "line": [round(x, 2) if x is not None else None for x in line[k0:]],
            "dirs": [1 if x == 0 else -1 for x in trend[k0:]]}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "year":
        year_report()
    else:
        r = run_step()
        print(r["balance"], r["open"], r["last_sig"])
