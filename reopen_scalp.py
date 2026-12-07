#!/usr/bin/env python3
"""
Скалпинг на отварянето на златото в 18:00 Ню Йорк (по видеото "This Exact Setup Turned $10 Into
$10,627 in Only 21 Days", IQ Capital, трейдър "315").

Какво прави трейдърът (от видеото):
  - Само злато, само в 18:00 NY (отварянето след дневната пауза 17-18 ч.), сделки до ~1 мин 14 с.
  - Гледа първите секунди. Ако цената "изстреля" няколко тика нагоре -> купува малко, надолу -> продава.
  - Ако върви в негова полза -> добавя (понякога удвоява). Затваря всичко наведнъж, когато движението спре.
  - Ако тръгне срещу него -> излиза веднага и влиза малко в обратната посока. Ако и това не стане -> спира за деня.
  - Без индикатори. 68% печеливши сесии, средна печалба ~17 пъти по-голяма от средната загуба.

Механичната версия тук работи върху реални тикове (bid/ask) от Dukascopy, затова спредът при отварянето
е включен. Всички прагове са в % от цената, за да важат и при злато $1800, и при $4500:
  trig  - колко трябва да се движи цената от първия тик, за да влезе (в първите `watch` секунди)
  stop  - загуба на крак, при която излиза (и обръща, ако е първият крак)
  add   - печалба, при която добавя още 1 единица (до `max_adds` пъти)
  trail - отдръпване от най-добрата цена, при което затваря всичко
  hold  - най-много секунди в сделка (75 с, най-дългата му сделка е 1:14)
Риск: €50 на крак (най-много 2 губещи крака = €100 на ден).
"""
import json
import lzma
import os
import struct
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import gold_bot as gb
from silver_bullet import ny_offset

URL = "https://datafeed.dukascopy.com/datafeed/XAUUSD/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
P = dict(watch=60, trig=0.02, stop=0.02, add=0.02, max_adds=2, trail=0.02, hold=75, reverse=True,
         risk_leg_eur=50.0, commission=0.05)
STATE = os.path.join(gb.DATA, "reopen_state.json")
DEADLINE = [None]


def reopen_utc(d):
    """UTC момент на отварянето в 18:00 NY за NY-дата d."""
    noon = int(datetime(d.year, d.month, d.day, 17, tzinfo=timezone.utc).timestamp())
    return noon + (1 - ny_offset(noon)) * 3600            # 18:00 NY = 22:00 UTC (лято) / 23:00 UTC (зима)


def ticks_hour(t_hour, timeout=15, tries=5):
    """Тикове (t_ms, bid, ask) за UTC часа, който започва в t_hour. None = не успя да свали."""
    d = datetime.fromtimestamp(t_hour, tz=timezone.utc)
    url = URL.format(y=d.year, m=d.month - 1, d=d.day, h=d.hour)
    for a in range(tries):
        if DEADLINE[0] and time.time() > DEADLINE[0]:
            return None
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout).read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            time.sleep(3 * (a + 1) ** 1.5)
        except Exception:
            time.sleep(3 * (a + 1) ** 1.5)
    else:
        return None
    if not raw:
        return []
    r = lzma.decompress(raw)
    base = t_hour * 1000
    out = []
    for i in range(len(r) // 20):
        ms, ask, bid, av, bv = struct.unpack(">3I2f", r[i * 20:i * 20 + 20])
        out.append((base + ms, bid / 1000, ask / 1000))
    return out


def session(ticks, t0, p=P, fx=1.08):
    """Симулира една сесия от тиковете след отварянето t0 (unix s). Връща dict или None (няма сигнал)."""
    tk = [x for x in ticks if x[0] >= t0 * 1000]
    if len(tk) < 5:
        return None
    first_ms = tk[0][0]
    ref = (tk[0][1] + tk[0][2]) / 2
    trig, stop, add, trail = (ref * p[k] / 100 for k in ("trig", "stop", "add", "trail"))
    unit = p["risk_leg_eur"] * fx / stop
    legs, pos, side, best, start_ms, adds, j = [], [], 0, None, None, 0, 0
    pnl = 0.0
    events = []

    def close(i, why):
        nonlocal pnl, pos
        ms, bid, ask = tk[i]
        px = bid if side > 0 else ask
        g = sum((px - e) * side * oz for e, oz in pos) - p["commission"] * sum(oz for _, oz in pos)
        pnl += g
        legs.append({"side": "BUY" if side > 0 else "SELL", "entry_s": round((start_ms - first_ms) / 1000, 1),
                     "exit_s": round((ms - first_ms) / 1000, 1), "entry": round(pos[0][0], 2), "exit": round(px, 2),
                     "units": len(pos), "why": why, "usd": round(g, 2)})
        events.append((ms, px, why))
        pos = []

    i = 0
    while i < len(tk):
        ms, bid, ask = tk[i]
        mid = (bid + ask) / 2
        if not pos:
            if legs:                                    # след затворен крак
                break
            if ms - first_ms > p["watch"] * 1000:
                return None                             # няма "изстрелване" в първите секунди
            if abs(mid - ref) >= trig:
                side = 1 if mid > ref else -1
                pos = [(ask if side > 0 else bid, unit)]
                start_ms, best, adds = ms, mid, 0
                events.append((ms, pos[0][0], "вход"))
            i += 1
            continue
        best = max(best, mid) if side > 0 else min(best, mid)
        px_exit = bid if side > 0 else ask
        avg = sum(e * oz for e, oz in pos) / sum(oz for _, oz in pos)
        first_e = pos[0][0]
        if adds == 0 and (px_exit - first_e) * side <= -stop:
            close(i, "стоп")
            if p["reverse"] and len(legs) == 1:         # обръща: малко в другата посока
                side = -side
                pos = [(ask if side > 0 else bid, unit)]
                start_ms, best, adds = ms, mid, 0
                events.append((ms, pos[0][0], "обръщане"))
            else:
                break
        elif adds and (best - mid) * side >= trail:
            close(i, "трейлинг")
            break
        elif adds and (px_exit - avg) * side <= -stop / 2:
            close(i, "стоп след добавяне")
            break
        elif ms - start_ms >= p["hold"] * 1000:
            close(i, "време")
            break
        elif adds < p["max_adds"] and (mid - first_e) * side >= add * (adds + 1):
            pos.append((ask if side > 0 else bid, unit))
            adds += 1
            events.append((ms, pos[-1][0], "добавя"))
        i += 1
    if pos:
        close(len(tk) - 1, "край на данните")
    spread0 = tk[0][2] - tk[0][1]
    hi = max(x[2] for x in tk if x[0] - first_ms <= 60000)
    lo = min(x[1] for x in tk if x[0] - first_ms <= 60000)
    return {"t0": t0, "first_s": round(first_ms / 1000 - t0, 1), "first_px": round(ref, 2), "spread0": round(spread0, 2), "range60": round(hi - lo, 2),
            "legs": legs, "pnl": round(pnl / fx, 2), "trig_usd": round(trig, 2)}


GRID = {
    "видеото (0.02%, добавя 2 пъти, обръща)": {},
    "по-силен тригер 0.04%": dict(trig=0.04, stop=0.04, add=0.04, trail=0.04),
    "по-слаб тригер 0.01%": dict(trig=0.01, stop=0.01, add=0.01, trail=0.01),
    "без обръщане": dict(reverse=False),
    "без добавяне": dict(max_adds=0, hold=75),
    "широк трейлинг 0.04%": dict(trail=0.04),
}


def ny_days(a, b):
    today = datetime.now(timezone.utc).date()
    out = []
    for i in range(a, b):
        d = today - timedelta(days=i)
        if d.weekday() in (4, 5):                       # петък и събота вечер няма отваряне
            continue
        out.append(d)
    return out


def run_day(d, fx):
    t0 = reopen_utc(d)
    tk = ticks_hour(t0)
    if tk is None:
        return d, None
    res = {}
    for name, ov in GRID.items():
        s = session(tk, t0, dict(P, **ov), fx)
        res[name] = s
    return d, {"t0": t0, "ticks": len(tk), "res": res}


def chunk(a, b, out):
    DEADLINE[0] = time.time() + 40 * 60
    fx = gb.eurusd()
    days = ny_days(a, b)
    for d in days[:3]:                                  # проверка: има ли пауза преди 18:00 NY в данните
        t0 = reopen_utc(d)
        prev, cur = ticks_hour(t0 - 3600), ticks_hour(t0)
        last = prev[-1][0] / 1000 - t0 if prev else None
        first = cur[0][0] / 1000 - t0 if cur else None
        print(f"{d}: последен тик преди отварянето {last} s, първи тик след {first} s, тикове в часа {len(cur or [])}")
    got, miss = {}, 0
    with ThreadPoolExecutor(3) as ex:
        for k, (d, r) in enumerate(ex.map(lambda d: run_day(d, fx), days)):
            if r is None:
                miss += 1
            else:
                got[str(d)] = r
            if k % 25 == 0:
                print(f"{k}/{len(days)}", flush=True)
    print(f"дни {len(days)}, свалени {len(got)}, неуспешни {miss}")
    with open(out, "w") as f:
        json.dump(got, f)


def merge(files):
    now = int(time.time())
    days = {}
    for f in files:
        days.update(json.load(open(f)))
    rep = {"generated": now, "days": len(days), "first": min(days) if days else None, "last": max(days) if days else None,
           "params": P, "variants": {}}
    for name in GRID:
        trades = []
        for d, r in sorted(days.items()):
            s = r["res"].get(name)
            if s and s["legs"]:
                trades.append({"day": d, "entry_t": s["t0"], "exit_t": s["t0"] + int(s["legs"][-1]["exit_s"]),
                               "side": s["legs"][0]["side"], "entry": s["legs"][0]["entry"], "exit": s["legs"][-1]["exit"],
                               "legs": s["legs"], "pnl": s["pnl"], "spread0": s["spread0"], "range60": s["range60"]})
        per = {}
        for pname, nd in (("1 месец", 30), ("3 месеца", 91), ("1 година", 365), ("3 години", 1095), ("5 години", 1826)):
            tt = [t for t in trades if t["entry_t"] >= now - nd * 86400]
            s = gb.stats(tt, gb.CFG["start_balance"])
            s["per_month"] = round(len(tt) / (nd / 30.4), 1)
            per[pname] = s
            print(f"{name:42} {pname:9} {s['n']:>4} {s['winrate']:>5} {s['pnl']:>+9.0f} {s['dd']:>8.0f} {str(s['pf']):>5}")
        yrs = {}
        for t in trades:
            yrs.setdefault(t["day"][:4], []).append(t)
        rep["variants"][name] = {"periods": per, "years": {y: gb.stats(v, gb.CFG["start_balance"]) for y, v in sorted(yrs.items())},
                                 "trades": trades[-120:] if name.startswith("видеото") else []}
    sp = sorted(r["res"][next(iter(GRID))]["spread0"] for r in days.values() if r["res"].get(next(iter(GRID))))
    rg = sorted(r["res"][next(iter(GRID))]["range60"] for r in days.values() if r["res"].get(next(iter(GRID))))
    if sp:
        rep["median_spread0"], rep["median_range60"] = sp[len(sp) // 2], rg[len(rg) // 2]
    print("дни с данни:", len(days), "| медиана спред при отварянето", rep.get("median_spread0"), "| медиана диапазон 1-ва минута", rep.get("median_range60"))
    with open(os.path.join(gb.DATA, "reopen_report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)


def run_step(cfg=gb.CFG, fx=None):
    """Жива демо сметка: след като часът на отварянето приключи, сваля тиковете му и смята сесията
    по същите правила (ботът се пуска на 5 мин и не може да скалпира секунди на живо)."""
    now = int(time.time())
    fx = fx or gb.eurusd()
    st = {"started": now, "sessions": {}}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    start_d = datetime.fromtimestamp(st["started"] + ny_offset(st["started"]) * 3600, tz=timezone.utc).date()
    d = start_d
    tries = 0
    while True:
        t0 = reopen_utc(d)
        if t0 + 3600 + 600 > now:                       # часът още не е свършил / файлът не е готов
            break
        key = str(d)
        if d.weekday() not in (4, 5) and t0 >= st["started"] and key not in st["sessions"] and tries < 2:
            tries += 1
            tk = ticks_hour(t0, timeout=10, tries=1)
            if tk is not None:
                s = session(tk, t0, P, fx) if tk else None
                st["sessions"][key] = s or {"t0": t0, "legs": [], "pnl": 0, "note": "няма движение в първите 60 с" if tk else "няма данни"}
        d += timedelta(days=1)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    trades = [dict(s, day=k, entry_t=s["t0"], exit_t=s["t0"] + int(s["legs"][-1]["exit_s"]), side=s["legs"][0]["side"],
                   entry=s["legs"][0]["entry"], exit=s["legs"][-1]["exit"]) for k, s in sorted(st["sessions"].items()) if s.get("legs")]
    rep = None
    rp = os.path.join(gb.DATA, "reopen_report.json")
    if os.path.exists(rp):
        with open(rp, encoding="utf-8") as f:
            rep = json.load(f)
    nxt = None
    d = datetime.fromtimestamp(now + ny_offset(now) * 3600, tz=timezone.utc).date()
    for k in range(4):
        dd = d + timedelta(days=k)
        if dd.weekday() not in (4, 5) and reopen_utc(dd) > now:
            nxt = reopen_utc(dd)
            break
    return {"params": P, "started": st["started"], "sessions": st["sessions"], "trades": trades,
            "stats": gb.stats(trades, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in trades), 2), "report": rep, "next": nxt}


def main():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["chunk"]:
        return chunk(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
    if sys.argv[1:2] == ["merge"]:
        return merge(sys.argv[2:])
    if sys.argv[1:2] == ["step"]:
        print(run_step())


if __name__ == "__main__":
    main()
