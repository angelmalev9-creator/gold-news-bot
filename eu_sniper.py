#!/usr/bin/env python3
"""
EUR/USD снайпер на новини (демо, без истински пари).

Правила:
  - търгува само силните новини на BLS за долара: заплатите (NFP, безработица, почасово заплащане),
    инфлацията (CPI) и цените на производител (PPI). В теста почти цялото предимство е там;
  - посоката: фактът срещу прогнозата от Forex Factory. По-силен долар от очакваното -> продава EUR/USD,
    по-слаб -> купува (безработицата е наобратно: по-висока = по-слаб долар). NFP, CPI m/m и Core CPI m/m тежат двойно;
  - вход 1 секунда след новината на истинската цена на брокера (купува на ask, продава на bid);
  - стоп 5 пипа. При +5 пипа стопът отива на входа, после се плъзга на 5 пипа зад най-добрата цена
    (трейлинг тейк профит, без фиксирана цел). Изход най-късно след 15 мин;
  - риск 0.5% от сметката на сделка (€50 от €10 000).

Как работи демото: GitHub пуска бота на всеки 5 мин, затова не може да влезе за 1 секунда. След всяка новина
ботът взима факта от официалното API на BLS и тиковете на EUR/USD (bid/ask) от Dukascopy и записва сделката
точно както би я направил снайпер, който влиза 1 секунда след новината. На живо това изисква платен
новинарски фийд и сървър до брокера.
"""
import bisect
import gzip
import json
import lzma
import os
import re
import struct
import sys
import time
import urllib.request

import gold_bot as gb
import ff_news

STATE = os.path.join(gb.DATA, "eu_state.json")
TICKS = os.path.join(gb.DATA, "snipe", "duka_EURUSD.json.gz")      # тиковете за бектеста
START = 10000.0
RISK_PCT = 0.5
RISK = START * RISK_PCT / 100                                        # €50
PIP = 0.0001
LIVE = dict(lat=1, sl=5, be=5, trail=5, tp=None, hold=900, only_bls=True)
SHOW = [("Снайперът: новините на BLS (NFP, CPI, PPI), вход 1 сек, стоп 5 пипа, трейлинг 5 пипа", LIVE),
        ("Същото, но всички червени новини за долара", dict(LIVE, only_bls=False)),
        ("Фиксирана цел 10 пипа вместо трейлинг, изход до 60 сек", dict(LIVE, be=None, trail=None, tp=10, hold=60)),
        ("Вход 2 сек след новината", dict(LIVE, lat=2)),
        ("Вход 5 сек след новината", dict(LIVE, lat=5))]

INV = ("Unemployment Rate", "Unemployment Claims")                   # по-високо = по-слаб долар
HEAVY = ("Non-Farm Employment Change", "CPI m/m", "Core CPI m/m", "Federal Funds Rate", "Core PCE")
BLS = {"Non-Farm Employment Change": ("CES0000000001", "chg"),
       "Unemployment Rate": ("LNS14000000", "lvl"),
       "Average Hourly Earnings m/m": ("CES0500000003", "mm"),
       "CPI m/m": ("CUSR0000SA0", "mm"),
       "Core CPI m/m": ("CUSR0000SA0L1E", "mm"),
       "CPI y/y": ("CUUR0000SA0", "yy"),
       "Core CPI y/y": ("CUUR0000SA0L1E", "yy"),
       "PPI m/m": ("WPSFD4", "mm"),
       "Core PPI m/m": ("WPSFD49104", "mm")}
BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
DUKA = "https://datafeed.dukascopy.com/datafeed/EURUSD/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}


# ------------------------------------------------------------------ новините
def num(s):
    if not s:
        return None
    m = re.match(r"^\s*([<>]?)(-?[\d.]+)\s*([%KMBT]?)", s.replace(",", ""))
    if not m:
        return None
    return float(m.group(2)) * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(m.group(3), 1)


def is_bls(group):
    return any(e["name"] in BLS for e in group)


def surprise(group):
    """Посока на долара: +1 по-силен от прогнозата, -1 по-слаб, 0 няма изненада."""
    sc, used = 0, []
    for e in group:
        a, f = num(e.get("actual")), num(e.get("forecast"))
        if a is None or f is None or a == f:
            continue
        s = 1 if a > f else -1
        if any(k in e["name"] for k in INV):
            s = -s
        sc += s * (2 if e["name"] in HEAVY else 1)
        used.append({"name": e["name"], "actual": e["actual"], "forecast": e["forecast"], "usd": s})
    return (1 if sc > 0 else -1 if sc < 0 else 0), used


def groups(events, only_bls=True):
    g = {}
    for e in events:
        if e["cur"] == "USD" and e["impact"] == "high":
            g.setdefault(e["t"], []).append(e)
    return {t: v for t, v in g.items() if not only_bls or is_bls(v)}


def bls_actuals(group, t):
    """Фактът от официалното API на BLS. Връща {име: "0.3%"} или None, ако BLS още няма новия месец."""
    names = [e["name"] for e in group if e["name"] in BLS]
    if not names:
        return {}
    y = time.gmtime(t).tm_year
    body = json.dumps({"seriesid": sorted({BLS[n][0] for n in names}), "startyear": str(y - 2), "endyear": str(y)}).encode()
    req = urllib.request.Request(BLS_URL, data=body, headers=dict(UA, **{"Content-Type": "application/json"}))
    d = json.loads(urllib.request.urlopen(req, timeout=30).read())
    ser = {s["seriesID"]: s["data"] for s in d.get("Results", {}).get("series", [])}
    g = time.gmtime(t)
    ref = (g.tm_year, g.tm_mon - 1) if g.tm_mon > 1 else (g.tm_year - 1, 12)     # новината е за предишния месец
    out = {}
    for n in names:
        sid, kind = BLS[n]
        rows = [x for x in ser.get(sid, []) if x["period"].startswith("M") and x["period"] != "M13"]
        val = {(int(x["year"]), int(x["period"][1:])): float(x["value"]) for x in rows if x["value"] not in ("-", "")}
        if ref not in val:
            return None
        cur = val[ref]
        prev = val.get((ref[0], ref[1] - 1) if ref[1] > 1 else (ref[0] - 1, 12))
        yago = val.get((ref[0] - 1, ref[1]))
        if kind == "lvl":
            out[n] = f"{cur:.1f}%"
        elif kind == "chg" and prev is not None:
            out[n] = f"{round(cur - prev):d}K"
        elif kind == "mm" and prev:
            out[n] = f"{round(100 * (cur / prev - 1), 1):.1f}%"
        elif kind == "yy" and yago:
            out[n] = f"{round(100 * (cur / yago - 1), 1):.1f}%"
    return out


# ------------------------------------------------------------------ тиковете
def duka_hour(h0):
    g = time.gmtime(h0)
    url = DUKA.format(y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday, h=g.tm_hour)
    try:
        raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40).read()
    except Exception as e:
        if "404" in str(e):
            return []
        raise
    if not raw:
        return []
    r = lzma.decompress(raw)
    return [(h0 * 1000 + ms, ask / 1e5, bid / 1e5) for ms, ask, bid, _, _ in
            (struct.unpack(">3i2f", r[i * 20:i * 20 + 20]) for i in range(len(r) // 20))]


def seconds(ticks, a, b):
    """1-сек свещи: [s, първи ask, първи bid, мин bid, макс bid, мин ask, макс ask, последен bid, последен ask]"""
    sec, cur = [], None
    for ms, ask, bid in ticks:
        s = ms // 1000
        if s < a or s >= b:
            continue
        if cur is None or cur[0] != s:
            if cur:
                sec.append(cur)
            cur = [s, ask, bid, bid, bid, ask, ask, bid, ask]
        cur[3] = min(cur[3], bid); cur[4] = max(cur[4], bid); cur[5] = min(cur[5], ask); cur[6] = max(cur[6], ask)
        cur[7] = bid; cur[8] = ask
    if cur:
        sec.append(cur)
    return sec


def window(t):
    ticks = []
    for h0 in sorted({(t - 600) // 3600 * 3600, t // 3600 * 3600, (t + 1200) // 3600 * 3600}):
        ticks += duka_hour(h0)
    return seconds(ticks, t - 600, t + 1200)


# ------------------------------------------------------------------ сделката
def trade(sec, T, side, P):
    """Вход P['lat'] сек след новината (ask при покупка, bid при продажба). Стоп, стоп на входа,
    трейлинг и изход по време. Ако в една секунда има и стоп, и нов връх, се брои стопът."""
    S0 = [x[0] for x in sec]
    i = bisect.bisect_left(S0, T + P["lat"])
    if i >= len(sec) or sec[i][0] > T + P["lat"] + 30:
        return None
    sl, be = P["sl"] * PIP, (P["be"] * PIP if P["be"] else None)
    tr, tp = (P["trail"] * PIP if P["trail"] else None), (P["tp"] * PIP if P["tp"] else None)
    e = sec[i][1] if side > 0 else sec[i][2]
    stop, best, ex, why, mfe = e - sl * side, e, None, None, 0.0
    for x in sec[i:]:
        lo, hi = (x[3], x[4]) if side > 0 else (x[5], x[6])
        adverse, fav = (lo, hi) if side > 0 else (hi, lo)
        if (adverse - stop) * side <= 0:
            ex, why = stop, ("стоп" if (stop - e) * side < 0 else "трейлинг стоп" if (stop - e) * side > 1e-9 else "стоп на входа")
            break
        if tp is not None and (fav - e) * side >= tp:
            ex, why = e + tp * side, "цел"
            break
        if (fav - best) * side > 0:
            best = fav
        gain = (best - e) * side
        mfe = max(mfe, gain)
        if be is not None and gain >= be:
            stop = max(stop, e) if side > 0 else min(stop, e)
        if tr is not None and gain >= tr:
            ns = best - tr * side
            stop = max(stop, ns) if side > 0 else min(stop, ns)
        if x[0] >= T + P["lat"] + P["hold"]:
            ex, why = (x[7] if side > 0 else x[8]), "време"
            break
    if ex is None:
        return None
    r = (ex - e) * side / sl
    return {"t": T, "entry_t": sec[i][0], "exit_t": x[0], "side": "BUY" if side > 0 else "SELL",
            "entry": round(e, 5), "exit": round(ex, 5), "sl0": round(e - sl * side, 5), "pips": round((ex - e) * side / PIP, 1),
            "best_pips": round(mfe / PIP, 1), "reason": why, "r": round(r, 2), "pnl": round(r * RISK, 2),
            "lots": round(RISK * 1.16 / sl / 1e5, 2), "spread": round((sec[i][1] - sec[i][2]) / PIP, 1)}


def path(sec, T):
    """Средната цена по секунди около новината (за графиката): -60 сек до +15 мин."""
    out, last = [], None
    for x in sec:
        if T - 60 <= x[0] <= T + 900:
            m = round((x[7] + x[8]) / 2, 5)
            if x[0] - (last or 0) >= (1 if x[0] < T + 120 else 5):
                out.append([x[0], m])
                last = x[0]
    return out


# ------------------------------------------------------------------ бектест
def backtest(events):
    with gzip.open(TICKS, "rt") as f:
        D = {int(k): v for k, v in json.load(f).items() if v}
    var = []
    for name, P in SHOW:
        G = groups(events, P["only_bls"])
        tr = []
        for T in sorted(D):
            if T not in G:
                continue
            d, used = surprise(G[T])
            if not d:
                continue
            x = trade(D[T], T, -d, P)
            if x:
                x["news"] = [u["name"] for u in used]
                tr.append(x)
        st = gb.stats(tr, START)
        var.append({"name": name, "params": P, "stats": st, "trades": tr if P is LIVE else []})
    last = var[0]["trades"][-1] if var[0]["trades"] else None
    return {"from": min(D), "to": max(D), "events": len(D), "variants": var,
            "last": {"trade": last, "path": path(D[last["t"]], last["t"])} if last else None}


# ------------------------------------------------------------------ демо на живо
def yahoo_eurusd():
    d = gb.http_json(gb.YF_URL.format(sym="EURUSD=X", rng="5d", iv="5m"))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(d["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        out.append([t, round(o, 5), round(h, 5), round(l, 5), round(c, 5)])
    return out


def run_step(cfg=gb.CFG, px=None, fx=None):
    now = int(time.time())
    st = {"started": now, "done": {}}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    cal = ff_news.refresh()
    G = groups(cal["events"], True)
    changed = not os.path.exists(STATE)
    for T in sorted(G):
        k = str(T)
        if T < st["started"] or now < T + 1260 or (k in st["done"] and st["done"][k].get("final")):
            continue
        rec = st["done"].get(k, {"t": T, "tries": 0})
        rec["tries"] = rec.get("tries", 0) + 1
        try:
            group = [dict(e) for e in G[T]]
            if not all(e.get("actual") for e in group if e["name"] in BLS):
                act = rec.get("act")                       # пазим факта, за да не питаме BLS отново (лимит 25/ден)
                if act is None:
                    act = bls_actuals(group, T)
                if act is None:
                    rec["note"] = "BLS още няма новите данни"
                    raise RuntimeError("no BLS data yet")
                rec["act"] = act
                for e in group:
                    if e["name"] in act and not e.get("actual"):
                        e["actual"], e["src"] = act[e["name"]], "BLS"
            rec["news"] = [{"name": e["name"], "actual": e.get("actual", ""), "forecast": e.get("forecast", ""),
                            "previous": e.get("previous", ""), "src": e.get("src", "Forex Factory")} for e in group]
            d, used = surprise(group)
            rec["usd"] = d
            if not d:
                rec.update(final=True, note="няма изненада спрямо прогнозата, не влиза")
            else:
                sec = window(T)
                if not sec or sec[-1][0] < T + 900:
                    rec["note"] = "чака тиковете от Dukascopy (идват след края на часа)"
                    raise RuntimeError("no ticks yet")
                x = trade(sec, T, -d, LIVE)
                rec["path"] = path(sec, T)
                if x:
                    rec.update(final=True, trade=x, note="")
                else:
                    rec.update(final=True, note="няма цена в първите 30 сек")
        except Exception as e:
            print("EUR/USD снайпер:", time.strftime("%d.%m %H:%M", time.gmtime(T)), e)
            if now - T > 3 * 86400:
                rec.update(final=True, note=rec.get("note") or f"няма данни ({str(e)[:60]})")
        st["done"][k] = rec
        changed = True
    if changed:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
    trades = [r["trade"] for r in st["done"].values() if r.get("trade")]
    bars = []
    try:
        bars = yahoo_eurusd()
    except Exception as e:
        print("EUR/USD цена: грешка", e)
    upcoming = [{"t": T, "news": [{"name": e["name"], "forecast": e.get("forecast", ""), "previous": e.get("previous", "")} for e in G[T]]}
                for T in sorted(G) if T > now - 1260 and T <= now + 14 * 86400]
    bt = None
    try:
        bt = backtest(cal["events"])
    except Exception as e:
        print("EUR/USD бектест: грешка", e)
    hist = sorted(st["done"].values(), key=lambda r: -r["t"])
    return {"params": LIVE, "risk_eur": RISK, "risk_pct": RISK_PCT, "start_balance": START, "started": st["started"],
            "trades": trades, "stats": gb.stats(trades, START), "balance": round(START + sum(t["pnl"] for t in trades), 2),
            "history": hist[:30], "upcoming": upcoming, "bt": bt, "bars": bars[-400:],
            "px": bars[-1][4] if bars else None, "ff_updated": cal.get("updated")}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    r = run_step()
    print(r["balance"], len(r["trades"]), r["upcoming"][:2])
    for v in (r["bt"] or {}).get("variants", []):
        print(v["name"][:60], v["stats"])
