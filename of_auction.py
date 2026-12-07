#!/usr/bin/env python3
"""
Стратегията на Chris Creamer (шампион на Robbins World Cup, видео „Trading WORLD CHAMPION Reveals the Orderflow
Strategy That Won the Robbins Cup“, IQCapital, YouTube PL7LKUsCgIQ). Той търгува MNQ; тук правилата са пренесени
на злато. Описано за покупка, продажбата е огледална:

  1. Среда: стойността се гради все по-нагоре (value up): вчерашният POC е над онзи от предишния ден,
     и 1-часовата структура е нагоре (връх над връх).
     При „встрани“ не търгува.
  2. Място („отстъпка“): под долната граница на стойността, в която е цената преди отварянето
     (профилът на нощната сесия, Азия + Лондон, 18:00-9:30 NY). Зоната е Фибоначи от дъното до върха
     на последния ход (връх от последните 18 ч, дъно от 2-та дни преди него): 0.705 / 0.788 / 0.886.
     Цялата зона трябва да е извън стойността (под VAL).
     Ако 5-мин свещ затвори под 0.886, идеята отпада за деня.
  3. Потвърждение (5 мин, само първите 90 мин след отварянето на Ню Йорк):
     a) поглъщане: свещ в зоната с дълъг долен фитил (продавачите натискат на дъното, но не получават резултат)
        и бича затваряне (доминацията се обръща);
     b) втори опит на продавачите: следваща свещ пак се връща надолу, но спира по-високо и затваря бича.
     Вход при затварянето ѝ. Стоп под провалилите се продавачи (дъното на свещта с поглъщането).
  4. Управление: цел е последният връх (swing). Когато купувачите върнат цената в стойността (над VAL),
     стопът отива на входа. След +1R стопът следва дъната на последните 3 свещи. Ако за 1 час цената не се
     върне в стойността, сделката се затваря. Най-много 2 сделки на ден, спира след 2 загуби.

Без данни: обемът по цени (delta, bid/ask) и гама експозицията (GEX) за златото не са безплатни. Затова
профилът е по време на цената (TPO от 5-мин свещи), а поглъщането се вижда по формата на свещта.

  python of_auction.py year     # тест за последната година (Dukascopy 5 мин от data/m5), пише data/oa_year.json
  python of_auction.py          # една стъпка на живо (Yahoo GC=F, 5 мин)
"""
import bisect
import json
import os
import sys
import time
from datetime import datetime, timezone

import gold_bot as gb
from pa_choch import swings, agg
from silver_bullet import ny_offset
from strategy_lab import COST, RISK

STATE = os.path.join(gb.DATA, "oa_state.json")
REPORT = os.path.join(gb.DATA, "oa_report.json")         # последния месец, GC=F, обновява се всеки час
YEAR = os.path.join(gb.DATA, "oa_year.json")             # последната година, Dukascopy 5 мин

VIDEO = dict(env="both", va="overnight", fib=(0.705, 0.886), va_out=True, wick=0.4, b_max=3, stop="absorb", tgt="swing", min_rr=1.0,
             be_va=True, trail_r=1.0, cut=12, win=("09:30", "11:00"), max_tr=2, max_loss=2, leg_h=18, leg_l=48, min_leg=0.004)
SHOW = [("Както във видеото: стойност нагоре/надолу + Фибоначи под стойността + поглъщане и втори неуспех", VIDEO),
        ("Същото, фиксирана цел 1.5R (както за проп фирми)", dict(VIDEO, tgt=1.5, trail_r=None)),
        ("Същото, фиксирана цел 2R", dict(VIDEO, tgt=2.0, trail_r=None)),
        ("Стоп под втория неуспех (по-къс)", dict(VIDEO, stop="second")),
        ("Без 1-часовата структура (само профилите)", dict(VIDEO, env="value")),
        ("По-строга среда: и трите нива на стойността по-високо", dict(VIDEO, env="strict")),
        ("Без изискването зоната да е извън стойността", dict(VIDEO, va_out=False)),
        ("Стойност = вчерашния профил (вместо нощната сесия)", dict(VIDEO, va="prev"))]
LIVE = VIDEO


# ------------------------------------------------------------------ профил и среда
def ny(t):
    return datetime.fromtimestamp(t + ny_offset(t) * 3600, tz=timezone.utc)


def tday(t):
    """Търговски ден: от 18:00 NY предната вечер до 17:00 NY."""
    return ny(t + 6 * 3600).date()


def profile(bars):
    """TPO профил: всяка 5-мин свещ добавя по 1 на всяко ниво, през което е минала. POC и 70% стойност."""
    lo, hi = min(b["l"] for b in bars), max(b["h"] for b in bars)
    step = max(round(bars[-1]["c"] * 0.00015, 2), 0.01)
    n = int((hi - lo) / step) + 1
    cnt = [0] * n
    for b in bars:
        for i in range(int((b["l"] - lo) / step), int((b["h"] - lo) / step) + 1):
            cnt[i] += 1
    mid = n / 2
    p = max(range(n), key=lambda i: (cnt[i], -abs(i - mid)))
    tot, va, a, z = sum(cnt), cnt[p], p, p
    while va < 0.7 * tot:
        up = cnt[z + 1] if z + 1 < n else -1
        dn = cnt[a - 1] if a > 0 else -1
        if up >= dn:
            z += 1
            va += up
        else:
            a -= 1
            va += dn
    return {"poc": lo + (p + 0.5) * step, "val": lo + a * step, "vah": lo + (z + 1) * step}


def mirror(bars):
    return [{"t": b["t"], "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]} for b in bars]


def mprof(p):
    return {"poc": -p["poc"], "val": -p["vah"], "vah": -p["val"]}


class Ctx:
    """Всичко, което зависи само от данните: профили по дни и 1-часова структура."""
    def __init__(self, bars):
        self.bars, self.T = bars, [b["t"] for b in bars]
        self.neg = mirror(bars)
        days = {}
        for b in bars:
            days.setdefault(tday(b["t"]), []).append(b)
        self.days = sorted(days)
        self.prof = {d: profile(v) for d, v in days.items() if len(v) >= 60}
        h1 = agg(bars, 3600)
        self.h1T = [x["t"] + 3600 for x in h1]
        _, self.h1st = swings(h1, 3)

    def h1(self, t):
        i = bisect.bisect_right(self.h1T, t) - 1
        return self.h1st[i] if i >= 0 else 0


def ny_ts(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    t = int(datetime(day.year, day.month, day.day, h, m, tzinfo=timezone.utc).timestamp())
    return t - ny_offset(t + 5 * 3600) * 3600


# ------------------------------------------------------------------ един ден
def day_run(C, di, P, fx, last_t=None):
    """Ден C.days[di]. Връща (сделки, бележка за деня)."""
    d = C.days[di]
    note = {"day": d.isoformat(), "status": "no_env"}
    prev = [x for x in C.days[max(0, di - 6):di] if x in C.prof][-2:]      # пропуска непълни дни (празници)
    if len(prev) < 2:
        return [], note
    p1, p2 = C.prof[prev[1]], C.prof[prev[0]]
    o_t, w_t, c_t = ny_ts(d, P["win"][0]), ny_ts(d, P["win"][1]), ny_ts(d, "16:00")
    if P["env"] == "strict":                        # и трите нива на стойността по-високо
        up = p1["poc"] > p2["poc"] and p1["val"] > p2["val"] and p1["vah"] > p2["vah"]
        dn = p1["poc"] < p2["poc"] and p1["val"] < p2["val"] and p1["vah"] < p2["vah"]
    else:                                            # стойността (POC) се гради по-високо
        up, dn = p1["poc"] > p2["poc"], p1["poc"] < p2["poc"]
    h = C.h1(o_t)
    if P["env"] in ("both", "strict"):
        up, dn = up and h == 1, dn and h == -1
    side = 1 if up else -1 if dn else 0
    note.update(env=side, poc=round(p1["poc"], 2), val=round(p1["val"], 2), vah=round(p1["vah"], 2), h1=h, open_t=o_t)
    if not side:
        return [], note
    T = C.T
    s, w, z = bisect.bisect_left(T, o_t), bisect.bisect_left(T, w_t), bisect.bisect_left(T, c_t) - 1
    ref = p1
    if P["va"] == "overnight":                       # стойността, в която е цената преди отварянето (Азия + Лондон)
        a0 = bisect.bisect_left(T, ny_ts(d, "09:30") - 15 * 3600 - 30 * 60)
        ov = C.bars[a0:s]
        if len(ov) < 60:
            note["status"] = "no_env"
            return [], note
        ref = profile(ov)
        note.update(ov_poc=round(ref["poc"], 2), ov_val=round(ref["val"], 2), ov_vah=round(ref["vah"], 2))
    B = C.bars if side == 1 else C.neg
    pr = ref if side == 1 else mprof(ref)
    note["status"] = "wait"
    if s >= len(T) or T[s] >= w_t:
        note["status"] = "wait_open"
        return [], note
    trades, losses, j, dead_h, A, zone = [], 0, s, None, None, None
    while j < min(w, len(T)) and len(trades) < P["max_tr"] and losses < P["max_loss"]:
        a = bisect.bisect_left(T, o_t - P["leg_h"] * 3600)
        if j - a < 12:
            j += 1
            continue
        k = max(range(a, j), key=lambda x: B[x]["h"])
        H = B[k]["h"]
        a2 = bisect.bisect_left(T, T[k] - P["leg_l"] * 3600)
        L = min(B[x]["l"] for x in range(a2, k + 1))
        f1, f2 = P["fib"]
        z705, z886 = H - f1 * (H - L), H - f2 * (H - L)
        zone = (round(abs(z705), 2), round(abs(z886), 2), round(abs(H), 2), round(abs(L), 2))
        ok = (H - L) >= P["min_leg"] * abs(B[j]["c"]) and (not P["va_out"] or z705 < pr["val"]) and dead_h != H
        b = B[j]
        if ok and b["c"] < z886:                      # затваряне под 0.886: идеята отпада, докато няма нов връх
            dead_h, A = H, None
            note["status"] = "below_886"
            j += 1
            continue
        if not ok:
            if note["status"] == "wait":
                note["status"] = "no_location" if (H - L) >= P["min_leg"] * abs(b["c"]) else "small_leg"
            A = None
            j += 1
            continue
        rng = b["h"] - b["l"]
        bull = b["c"] > b["o"]
        if A is not None and j - A <= P["b_max"]:
            a_ = B[A]
            if b["c"] < a_["l"]:
                A = None
            elif b["l"] > a_["l"] and b["l"] < b["o"] and bull and j + 1 < len(B) and T[j + 1] <= c_t:
                e = B[j + 1]["o"]
                stop = (a_["l"] if P["stop"] == "absorb" else b["l"]) - 0.0001 * abs(e)
                R = e - stop
                tp = H if P["tgt"] == "swing" else e + P["tgt"] * R
                note["status"] = "signal"
                if R > 0 and tp - e >= P["min_rr"] * R:
                    tr, x = manage(B, T, j + 1, e, stop, tp, R, pr["val"], z, P, fx, side, last_t, c_t)
                    tr.update(absorb_t=T[A], zone=list(zone))
                    trades.append(tr)
                    if tr["pnl"] < 0:
                        losses += 1
                    A = None
                    j = x + 1
                    continue
                A = None
        elif A is not None:
            A = None
        if A is None and rng > 0 and b["l"] <= z705 and bull and (min(b["o"], b["c"]) - b["l"]) >= P["wick"] * rng:
            A = j
            note["status"] = "absorb"
        j += 1
    note["zone"] = list(zone) if zone else None
    if trades:
        note["status"] = "trade"
    elif note["status"] in ("wait", "absorb", "signal") and T[min(z, len(T) - 1)] >= w_t:
        note["status"] = "no_signal"
    return trades, note


def manage(B, T, k, e, stop, tp, R, val, z, P, fx, side, last_t, close_t):
    """Управлява позицията от бар k (вход на отварянето му). Връща (сделка, индекс на изхода)."""
    oz = round(RISK * fx / R, 2)
    st, back, why, x, px = stop, False, None, k, None
    for x in range(k, min(z, len(B) - 1) + 1):
        b = B[x]
        if b["l"] <= st:
            px, why = (min(b["o"], st) if x > k else st), ("плъзгащ стоп" if st > e else "стоп на входа" if st == e else "стоп")
            break
        if b["h"] >= tp:
            px, why = tp, "цел (връх)" if P["tgt"] == "swing" else f"цел {P['tgt']}R"
            break
        if b["c"] >= val:
            back = True
            if P["be_va"]:
                st = max(st, e)
        if P["trail_r"] and b["c"] - e >= P["trail_r"] * R:
            st = max(st, min(B[y]["l"] for y in range(max(k, x - 2), x + 1)))
        if P["cut"] and not back and x - k + 1 >= P["cut"]:
            px, why = b["c"], "не се върна в стойността за 1 час"
            break
    is_open = False
    if px is None:
        px = B[x]["c"]
        if last_t is not None and x == len(B) - 1 and T[x] + 300 < close_t:
            why, is_open = "отворена", True
        else:
            why = "16:00 NY"
    pnl = ((px - e) * oz - COST * oz) / fx
    sg = side
    return ({"entry_t": T[k], "exit_t": T[x] + 300, "side": "BUY" if side == 1 else "SELL", "entry": round(sg * e, 2),
             "exit": round(sg * px, 2), "sl": round(sg * stop, 2), "tp": round(sg * tp, 2), "oz": oz, "pnl": round(pnl, 2),
             "r": round((px - e) / R, 2), "reason": why, "open": is_open}, x)


def run(bars, P, fx, last_t=None, ctx=None):
    C = ctx or Ctx(bars)
    trades, notes = [], []
    for di, d in enumerate(C.days):
        if d.weekday() >= 5:
            continue
        tr, n = day_run(C, di, P, fx, last_t)
        trades += tr
        notes.append(n)
    return trades, notes, C


def periods(tr, t1, start):
    out = {}
    for pn, days in (("Последния месец", 30), ("Последните 3 месеца", 91), ("Последните 6 месеца", 182), ("Последната година", 366)):
        tt = [t for t in tr if t["entry_t"] >= t1 - days * 86400]
        out[pn] = dict(gb.stats(tt, start), per_month=round(len(tt) / (days / 30.4), 1))
    return out


def months(tr):
    m = {}
    for t in tr:
        k = datetime.fromtimestamp(t["entry_t"], tz=timezone.utc).strftime("%Y-%m")
        m[k] = round(m.get(k, 0) + t["pnl"], 2)
    return dict(sorted(m.items()))


def report(bars, fx, src, keep):
    C = Ctx(bars)
    t1 = bars[-1]["t"]
    var = []
    for name, P in SHOW:
        tr, notes, _ = run(bars, P, fx, ctx=C)
        tr = [t for t in tr if not t["open"] and t["entry_t"] >= t1 - keep * 86400]
        per = periods(tr, t1, 10000.0)
        if keep < 100:
            per = {k: v for k, v in per.items() if k == "Последния месец"}
        st = {}
        for n in notes:
            st[n["status"]] = st.get(n["status"], 0) + 1
        var.append({"name": name, "params": P, "periods": per, "months": months(tr), "days": st,
                    "trades": tr[-150:] if P is VIDEO else []})
        print(f"{name[:60]:60} " + " | ".join(f"{k[:14]} {p['n']:>3} сд {p['winrate']:>5}% {p['pnl']:>9} PF {p['pf']}" for k, p in per.items()))
    t0 = max(bars[0]["t"], t1 - keep * 86400)
    k0 = bisect.bisect_left([b["t"] for b in bars], t0)
    return {"generated": int(time.time()), "from": t0, "to": t1, "source": src,
            "gold_pct": round(100 * (bars[-1]["c"] / bars[k0]["o"] - 1), 1), "variants": var}


def year_report(fx=None):
    import m5_cache
    now = int(time.time())
    bars = m5_cache.load(now - 400 * 86400)
    rep = report(bars, fx or gb.eurusd(), "Dukascopy XAUUSD 5 мин", 366)
    with open(YEAR, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)
    return rep


# ------------------------------------------------------------------ на живо
def run_step(cfg=gb.CFG, px=None, fx=None):
    """Отделна демо сметка на 5-мин бари (Yahoo GC=F, 60 дни). Сделките след старта се смятат наново."""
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
    bars = [b for b in wsb.fetch("60d", "5m") if b["t"] + 300 <= now]
    px = px or bars[-1]["c"]
    allt, notes, C = run(bars, LIVE, fx, last_t=bars[-1]["t"])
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
        rep = report(bars, fx, "Yahoo GC=F 5 мин", 30)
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
            print("of_auction годишен тест грешка", e)
    today = notes[-1] if notes else None
    cut = (today.get("open_t") if today and today.get("open_t") else now) - 20 * 3600
    k0 = bisect.bisect_left(C.T, cut)
    return {"params": LIVE, "started": st["started"], "trades": done, "open": opn,
            "stats": gb.stats(done, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in done), 2), "bt": rep, "year": yr,
            "recent": [t for t in allt if not t["open"] and t["entry_t"] >= cut], "days": notes[-10:], "today": today,
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2)] for b in bars[k0:]]}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "year":
        year_report()
    else:
        r = run_step()
        print(r["balance"], r["open"], r["today"])
        print([(d["day"], d["status"], d.get("env")) for d in r["days"]])
        for v in r["bt"]["variants"]:
            print(v["name"][:60], [(k, p["n"], p["winrate"], p["pnl"], p["pf"]) for k, p in v["periods"].items()])
