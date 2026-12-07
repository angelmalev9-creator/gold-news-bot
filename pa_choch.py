#!/usr/bin/env python3
"""
Price action по видеото на Craig Percoco „Once You Master Price Action, Trading Becomes Ridiculously Simple“
(YouTube jVs9BMIWyn4). Без индикатори, само структура на цената:
  Рамка (15 мин): посока по структурата. Връх над връх = купувачите водят (BOS нагоре), дъно под дъно = продавачите.
  Вход (1 мин), всеки ден:
    0. чака отварянето на Ню Йорк (9:30 NY);
    1. първия CHoCH на сесията в посоката на 15-мин структурата: затваряне над последния връх, докато 1-мин
       структурата е надолу (или обратното);
    2. FVG в посоката на CHoCH, образуван от същия импулс (3 свещи, фитилите на 1-вата и 3-тата не се застъпват);
    3. лимитна поръчка в средата на FVG;
    4. стоп зад свещта, която е направила FVG; цел 3 пъти риска (във видеото 1:3-4).
  Затваря най-късно в 16:00 NY. Най-много една сделка на ден (първият CHoCH).

  python pa_choch.py bt         # тест на 1-мин свещи за последните ~30 дни (Yahoo пази само толкова), data/pa_report.json
  python pa_choch.py            # една стъпка на живо (Yahoo GC=F, 1 мин)
"""
import bisect
import json
import os
import sys
import time
from datetime import datetime, timezone

import gold_bot as gb
from silver_bullet import ny_offset
from strategy_lab import COST, RISK

STATE = os.path.join(gb.DATA, "pa_state.json")
REPORT = os.path.join(gb.DATA, "pa_report.json")

VIDEO = dict(open="09:30", k=2, pre=120, win=120, fvg_after=3, fill_min=60, tp_r=3.0, htf=True, k15=2, min_stop=0.0)
SHOW = [("Както във видеото: 15м посока + 1м CHoCH + FVG, цел 1:3", VIDEO),
        ("Същото, цел 1:4", dict(VIDEO, tp_r=4.0)),
        ("Без филтъра за 15-мин посока", dict(VIDEO, htf=False)),
        ("Само по-ясни върхове (3 свещи от всяка страна)", dict(VIDEO, k=3)),
        ("Стоп поне $1.5 (без съвсем малки FVG)", dict(VIDEO, min_stop=1.5)),
        ("Отваряне 8:30 NY (новините и COMEX)", dict(VIDEO, open="08:30"))]
LIVE = VIDEO


# ------------------------------------------------------------------ структура
def agg(bars, sec):
    out = []
    for b in bars:
        k = b["t"] - b["t"] % sec
        if out and out[-1]["t"] == k:
            o = out[-1]
            o["h"], o["l"], o["c"] = max(o["h"], b["h"]), min(o["l"], b["l"]), b["c"]
        else:
            out.append({"t": k, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
    return out


def swings(bars, k, i0=0, i1=None):
    """Пробиви на структурата. Връх/дъно се потвърждава k свещи по-късно (без поглед напред).
    Затваряне над последния непробит връх = пробив нагоре: BOS, ако вече е нагоре, CHoCH, ако е било надолу.
    Връща събития (i, посока, вид, начало на импулса, пробито ниво) и посоката след всеки бар."""
    i1 = len(bars) if i1 is None else i1
    ph = pl = None
    state, ev, st = 0, [], []
    for i in range(i0, i1):
        j = i - k
        if j - k >= i0:
            h, lo = bars[j]["h"], bars[j]["l"]
            if all(h > bars[x]["h"] for x in range(j - k, j)) and all(h >= bars[x]["h"] for x in range(j + 1, i + 1)):
                ph = (j, h)
            if all(lo < bars[x]["l"] for x in range(j - k, j)) and all(lo <= bars[x]["l"] for x in range(j + 1, i + 1)):
                pl = (j, lo)
        c = bars[i]["c"]
        if ph and c > ph[1]:
            leg = min(range(ph[0], i + 1), key=lambda x: bars[x]["l"])
            ev.append((i, 1, "choch" if state == -1 else "bos", leg, ph[1]))
            state, ph = 1, None
        elif pl and c < pl[1]:
            leg = max(range(pl[0], i + 1), key=lambda x: bars[x]["h"])
            ev.append((i, -1, "choch" if state == 1 else "bos", leg, pl[1]))
            state, pl = -1, None
        st.append(state)
    return ev, st


class HTF:
    """Посоката на 15 мин към даден момент (само затворени 15-мин свещи)."""
    def __init__(self, bars1, k15):
        self.b = agg(bars1, 900)
        self.T = [x["t"] + 900 for x in self.b]
        _, self.st = swings(self.b, k15)

    def at(self, t):
        i = bisect.bisect_right(self.T, t) - 1
        return self.st[i] if i >= 0 else 0


def ny_ts(day, hhmm):
    """UTC време за даден час в Ню Йорк на дата day (date)."""
    h, m = map(int, hhmm.split(":"))
    t = int(datetime(day.year, day.month, day.day, h, m, tzinfo=timezone.utc).timestamp())
    return t - ny_offset(t + 5 * 3600) * 3600


# ------------------------------------------------------------------ един ден
def session(bars, T, day, P, htf, fx, last_closed=None):
    """Връща описание на деня: статус и (ако има) сделка."""
    o_t, c_t = ny_ts(day, P["open"]), ny_ts(day, "16:00")
    a = bisect.bisect_left(T, o_t - P["pre"] * 60)
    s = bisect.bisect_left(T, o_t)
    z = bisect.bisect_left(T, c_t) - 1
    out = {"day": day.isoformat(), "open_t": o_t, "close_t": c_t, "status": "wait_open"}
    if s >= len(T) or T[s] >= c_t or s - a < 30:
        return out
    ev, _ = swings(bars, P["k"], a, z + 1)
    chs = [e for e in ev if e[2] == "choch" and o_t <= T[e[0]] <= o_t + P["win"] * 60]
    out["htf"] = htf.at(o_t)
    if P["htf"]:                                     # първият CHoCH в посоката на 15-мин структурата
        ch = next((e for e in chs if htf.at(T[e[0]]) == e[1]), None)
    else:
        ch = chs[0] if chs else None
    out["status"] = "wait_choch"
    if not ch:
        if T[z] >= o_t + P["win"] * 60:
            out["status"] = "htf_against" if chs else "no_choch"
        return out
    i, d, _, leg, lvl = ch
    out.update(choch_t=T[i], choch_lvl=round(lvl, 2), dir=d, leg_t=T[leg], htf=htf.at(T[i]))
    cands = []
    for m in range(max(leg, a) + 2, min(i + P["fvg_after"], z) + 1):
        x, y = bars[m - 2], bars[m]
        if d == 1 and y["l"] > x["h"]:
            cands.append((m, x["h"], y["l"]))
        elif d == -1 and y["h"] < x["l"]:
            cands.append((m, y["h"], x["l"]))
    before = [c for c in cands if c[0] <= i]
    fv = before[-1] if before else (cands[0] if cands else None)
    if not fv:
        out["status"] = "wait_fvg" if z < i + P["fvg_after"] else "no_fvg"
        return out
    m, lo, hi = fv
    mid = (lo + hi) / 2
    stop = bars[m - 1]["l"] if d == 1 else bars[m - 1]["h"]
    risk = abs(mid - stop)
    tp = mid + d * P["tp_r"] * risk
    out.update(fvg_t=T[m - 2], fvg=[round(lo, 2), round(hi, 2)], entry=round(mid, 2), sl=round(stop, 2), tp=round(tp, 2))
    if d * (mid - stop) <= 0 or risk < max(P["min_stop"], 0.05):
        out["status"] = "tiny"
        return out
    exp_t = T[i] + P["fill_min"] * 60
    fill = None
    for j in range(max(m, i) + 1, z + 1):
        b = bars[j]
        if T[j] > exp_t:
            out["status"] = "expired"
            return out
        if (d == 1 and b["l"] <= mid) or (d == -1 and b["h"] >= mid):
            fill = j
            break
        if (d == 1 and b["h"] >= tp) or (d == -1 and b["l"] <= tp):
            out["status"] = "ran_away"
            return out
    if fill is None:
        out["status"] = "wait_fill" if T[z] <= exp_t else "expired"
        return out
    b = bars[fill]
    e = min(b["o"], mid) if d == 1 else max(b["o"], mid)
    oz = round(RISK * fx / abs(e - stop), 2)
    ex = None
    for x in range(fill, z + 1):
        b = bars[x]
        if (d == 1 and b["l"] <= stop) or (d == -1 and b["h"] >= stop):
            ex = (x, (min(b["o"], stop) if d == 1 else max(b["o"], stop)) if x > fill else stop, "стоп")
            break
        if x > fill and ((d == 1 and b["h"] >= tp) or (d == -1 and b["l"] <= tp)):
            ex = (x, tp, f"цел 1:{P['tp_r']:g}")
            break
    is_open = False
    if ex is None:
        if last_closed is not None and last_closed < c_t - 60:
            is_open = True
            ex = (z, bars[z]["c"], "отворена")
        else:
            ex = (z, bars[z]["c"], "16:00 NY")
    x, px, why = ex
    pnl = ((px - e) * d * oz - COST * oz) / fx
    out["status"] = "open" if is_open else "done"
    out["trade"] = {"entry_t": T[fill], "exit_t": T[x] + 60, "side": "BUY" if d == 1 else "SELL", "entry": round(e, 2),
                    "exit": round(px, 2), "sl": round(stop, 2), "tp": round(tp, 2), "oz": oz, "pnl": round(pnl, 2),
                    "r": round((px - e) * d / abs(e - stop), 2), "reason": why, "open": is_open,
                    "choch_t": T[i], "fvg": [round(lo, 2), round(hi, 2)]}
    return out


def run(bars, P, fx, last_closed=None):
    """Всички дни в данните. Връща (сделки, дни)."""
    T = [b["t"] for b in bars]
    htf = HTF(bars, P["k15"])
    seen, days = set(), []
    for t in T:
        d = datetime.fromtimestamp(t + ny_offset(t) * 3600, tz=timezone.utc).date()
        if d.weekday() < 5 and d not in seen:
            seen.add(d)
            days.append(session(bars, T, d, P, htf, fx, last_closed))
    return [x["trade"] for x in days if "trade" in x], days


# ------------------------------------------------------------------ данни: 1-мин свещи от Yahoo (пазят ги ~30 дни, по 7 дни на заявка)
YF_RANGE = "https://query1.finance.yahoo.com/v8/finance/chart/GC=F?period1={a}&period2={b}&interval=1m"


def load_1m(days=29):
    now = int(time.time())
    a0 = now - days * 86400
    out = {}
    a = a0
    while a < now:
        b = min(a + 7 * 86400, now)
        try:
            d = gb.http_json(YF_RANGE.format(a=a, b=b))["chart"]["result"][0]
            q = d["indicators"]["quote"][0]
            for i, t in enumerate(d.get("timestamp") or []):
                o, h, lo, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                if None not in (o, h, lo, c) and h >= lo:
                    out[t] = {"t": t, "o": o, "h": h, "l": lo, "c": c}
        except Exception as e:
            print("Yahoo 1m", time.strftime("%Y-%m-%d", time.gmtime(a)), "грешка", e)
        a = b
    bars = [out[t] for t in sorted(out) if t + 60 <= now]
    print(f"Yahoo GC=F 1 мин: {len(bars)} свещи, {gb.ts(bars[0]['t'])} .. {gb.ts(bars[-1]['t'])}")
    return bars


def months(trades):
    m = {}
    for t in trades:
        k = datetime.fromtimestamp(t["entry_t"], tz=timezone.utc).strftime("%Y-%m")
        m[k] = round(m.get(k, 0) + t["pnl"], 2)
    return dict(sorted(m.items()))


def backtest(bars=None, fx=None):
    bars = bars or load_1m()
    fx = fx or gb.eurusd()
    t0, t1 = bars[0]["t"], bars[-1]["t"]
    mid = t0 + (t1 - t0) // 2
    var = []
    for name, P in SHOW:
        tr, days = run(bars, P, fx)
        per = {}
        for pn, a, b in (("Последната седмица", t1 - 7 * 86400, t1 + 1), ("Последните 2 седмици", t1 - 14 * 86400, t1 + 1),
                         ("1-ва половина", t0, mid), ("2-ра половина", mid, t1 + 1), ("Целият месец", t0, t1 + 1)):
            tt = [t for t in tr if a <= t["entry_t"] < b]
            per[pn] = dict(gb.stats(tt, 10000.0), per_month=round(len(tt) / max((b - a) / 86400 / 30.4, 0.1), 1))
        st = {}
        for x in days:
            st[x["status"]] = st.get(x["status"], 0) + 1
        var.append({"name": name, "params": P, "periods": per, "months": months(tr), "days": st,
                    "trades": tr[-120:] if P is VIDEO else []})
        print(f"{name[:58]:58} " + " | ".join(f"{p['n']:>3} сд {p['winrate']:>5}% {p['pnl']:>9} PF {p['pf']}" for p in per.values()))
        print("   дни:", st)
        if P is VIDEO:
            for t in tr:
                print("   ", gb.ts(t["entry_t"]), t["side"], t["entry"], "->", t["exit"], t["reason"], t["r"], t["pnl"])
    rep = {"generated": int(time.time()), "from": t0, "to": t1, "split": mid, "source": "Yahoo GC=F 1 мин",
           "gold_pct": round(100 * (bars[-1]["c"] / bars[0]["o"] - 1), 1), "variants": var}
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)
    return rep


# ------------------------------------------------------------------ на живо
def run_step(cfg=gb.CFG, px=None, fx=None):
    """Отделна демо сметка на 1-мин бари (Yahoo GC=F, последните 7 дни). Сделките след старта се смятат наново."""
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
    bars = [b for b in wsb.fetch("7d", "1m") if b["t"] + 60 <= now]
    px = px or bars[-1]["c"]
    allt, days = run(bars, LIVE, fx, last_closed=bars[-1]["t"])
    live = [t for t in allt if t["entry_t"] >= st["started"]]
    done = [t for t in live if not t["open"]]
    opn = next((t for t in live if t["open"]), None)
    if opn:
        side = 1 if opn["side"] == "BUY" else -1
        opn["float"] = round(((px - opn["entry"]) * side * opn["oz"] - COST * opn["oz"]) / fx, 2)
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if not rep or now - rep.get("generated", 0) > 3600:
        try:
            rep = backtest(fx=fx)
        except Exception as e:
            print("pa_choch бектест грешка", e)
    today = next((x for x in reversed(days) if x["open_t"] - LIVE["pre"] * 60 <= bars[-1]["t"]), days[-1] if days else None)
    k0 = bisect.bisect_left([b["t"] for b in bars], (today["open_t"] if today else now) - 90 * 60)
    htf = HTF(bars, LIVE["k15"])
    return {"params": LIVE, "started": st["started"], "trades": done, "open": opn,
            "stats": gb.stats(done, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in done), 2), "bt": rep,
            "week": [t for t in allt if not t["open"]], "days": days[-7:], "today": today, "htf_now": htf.at(now),
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2)] for b in bars[k0:]]}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "bt":
        backtest()
    else:
        r = run_step()
        print(r["balance"], r["open"], r["htf_now"], r["today"])
        print([(d["day"], d["status"]) for d in r["days"]])
        for t in r["week"]:
            print(gb.ts(t["entry_t"]), t["side"], t["entry"], t["exit"], t["reason"], t["pnl"])
