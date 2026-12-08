#!/usr/bin/env python3
"""
EUR/USD снайпер на новини (демо, без истински пари).

Правила:
  - търгува силните новини на BLS за долара: заплатите (NFP, безработица, почасово заплащане),
    инфлацията (CPI) и цените на производител (PPI), плюс седмичните молби за помощ при безработица
    (Unemployment Claims, в четвъртък), когато излизат сами. Тестът на 219 новини за USD и EUR показа,
    че другите новини дават много сделки, но почти без печалба;
  - посоката: фактът срещу прогнозата от Forex Factory. По-силен долар от очакваното -> продава EUR/USD,
    по-слаб -> купува (безработицата е наобратно: по-висока = по-слаб долар). NFP, CPI m/m и Core CPI m/m тежат двойно;
  - вход 1 секунда след новината на истинската цена на брокера (купува на ask, продава на bid);
  - стоп 5 пипа. При +3 пипа стопът се плъзга на 3 пипа зад най-добрата цена (трейлинг тейк профит,
    без фиксирана цел). Изход най-късно след 5 мин;
  - риск 1% от сметката на сделка (€100 от €10 000).

Как работи демото: GitHub пуска бота на всеки 5 мин, затова не може да влезе за 1 секунда. След всяка новина
ботът взима факта от официалното API на BLS (молбите - от FRED) и тиковете на EUR/USD (bid/ask) от Dukascopy и записва сделката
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
TICKS = os.path.join(gb.DATA, "snipe", "eurusd_news.json.gz")      # тиковете за бектеста (USD и EUR новини)
START = 10000.0
RISK_PCT = 1.0
RISK = START * RISK_PCT / 100                                        # €100
PIP = 0.0001
LIVE = dict(lat=1, sl=5, be=5, trail=3, tp=None, hold=300, news="live")
SHOW = [("Снайперът: BLS + молбите за помощ при безработица, вход 1 сек, стоп 5 пипа, трейлинг 3 пипа, до 5 мин", LIVE),
        ("Само новините на BLS (без молбите)", dict(LIVE, news="bls")),
        ("Старите настройки: трейлинг 5 пипа, до 15 мин", dict(LIVE, trail=5, hold=900)),
        ("Всички новини за USD и EUR (червени и средни)", dict(LIVE, news="all")),
        ("Вход 2 сек след новината", dict(LIVE, lat=2)),
        ("Вход 5 сек след новината", dict(LIVE, lat=5))]

# Идеи, тествани на 1-минутните цени на EUR/USD за годината (12.2025-12.2026, риск €100, вход 1 сек след новината).
# Филтрите гледат само цените преди новината. Никой не добави пари: вдигат процента печеливши, но режат печелившите сделки.
TESTED = [("Снайперът без филтри (сделките, за които има 1-мин цени)", 48, 81, 7860, None),
          ("+ FVG в посоката на сделката (неизпълнен гап на 5 мин, последните 6 ч)", 20, 90, 2742, None),
          ("+ тренд (цената над/под EMA20 на 1 час)", 26, 88, 3886, None),
          ("+ ICT premium/discount (купува под средата на вчерашния диапазон)", 24, 75, 4636, None),
          ("+ място до нивото (поне 10 пипа до вчерашния/днешния връх или дъно)", 35, 80, 6266, None),
          ("+ прибрана ликвидност (sweep) в последния час преди новината", 5, 100, 780, None),
          ("+ поне 3 от горните 5 потвърждения", 19, 89, 3092, None),
          ("ICT/SMC 5 мин без новини: sweep + смяна на структурата + order block", 182, 26, -1168, 3437),
          ("ICT/SMC 5 мин без новини: breaker block", 186, 24, -3288, 5672),
          ("ICT Silver Bullet: sweep + FVG между 10 и 11 ч. Ню Йорк", 21, 19, -1411, 1411)]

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
CLAIMS = "Unemployment Claims"
TRADE = set(BLS) | {CLAIMS}                                          # новините, на които стреля на живо
BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
FRED_CLAIMS = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=ICSA&cosd={d}"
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
        if e["cur"] == "EUR":                                        # по-силно евро = по-слаб долар спрямо него
            s = -s
        sc += s * (2 if e["name"] in HEAVY else 1)
        used.append({"name": e["name"], "actual": e["actual"], "forecast": e["forecast"], "usd": s})
    return (1 if sc > 0 else -1 if sc < 0 else 0), used


def groups(events, news="live"):
    """live: новините на BLS (само те от групата) + молбите, когато излизат сами; bls: само BLS;
    all: всички червени и средни за USD и EUR. В теста молбите заедно с друга новина губят, затова там не стреля."""
    g = {}
    for e in events:
        if (e["impact"] in ("high", "medium") or e["name"] == CLAIMS) and e["cur"] in (("USD", "EUR") if news == "all" else ("USD",)):
            g.setdefault(e["t"], []).append(e)
    if news == "all":
        return g
    out = {}
    for t, v in g.items():
        b = [e for e in v if e["name"] in BLS]
        if b:
            out[t] = b
        elif news == "live" and all(e["name"] == CLAIMS for e in v):
            out[t] = v
    return out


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


def fred_claims(t):
    """Молбите за помощ при безработица за седмицата, завършила в съботата преди новината. "181K" или None."""
    g = time.gmtime(t)
    sat = time.strftime("%Y-%m-%d", time.gmtime(t - ((g.tm_wday - 5) % 7) * 86400))
    req = urllib.request.Request(FRED_CLAIMS.format(d=time.strftime("%Y-%m-%d", time.gmtime(t - 40 * 86400))), headers=UA)
    rows = urllib.request.urlopen(req, timeout=30).read().decode().strip().splitlines()[1:]
    val = dict(r.split(",")[:2] for r in rows if "," in r)
    v = val.get(sat)
    return f"{round(float(v) / 1000):d}K" if v not in (None, "", ".") else None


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
        G = groups(events, P["news"])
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
        var.append({"name": name, "params": P, "stats": st, "trades": tr if P is LIVE else [], "rp": [rp(x) for x in tr]})
    last = var[0]["trades"][-1] if var[0]["trades"] else None
    return {"from": min(D), "to": max(D), "events": len(D), "variants": var,
            "paths": {str(x["t"]): rpath(D[x["t"]], x) for x in var[0]["trades"]},
            "last": {"trade": last, "path": path(D[last["t"]], last["t"])} if last else None}


def rp(x):
    """Сделката накратко за реплея в таблото (резултатът е в R, таблото го смята за избрания депозит и риск)."""
    return {"t": x["t"], "e": x["entry_t"], "x": x["exit_t"], "s": 1 if x["side"] == "BUY" else -1, "r": x["r"], "p": x["pips"],
            "why": x["reason"], "en": x["entry"], "ex": x["exit"], "sp": x["spread"], "n": ", ".join(x.get("news", []))}


def rpath(sec, x):
    """Цената около сделката за анимацията на реплея: [секунди от новината, пипове от входа], от -30 сек до изхода + 60 сек."""
    out, last = [], None
    for s in sec:
        if x["t"] - 30 <= s[0] <= x["exit_t"] + 60:
            if s[0] - (last or 0) >= (1 if s[0] < x["t"] + 120 else 5):
                out.append([s[0] - x["t"], round(((s[7] + s[8]) / 2 - x["entry"]) / PIP, 1)])
                last = s[0]
    return out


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
    G = groups(cal["events"], "live")
    changed = not os.path.exists(STATE)
    for T in sorted(G):
        k = str(T)
        if T < st["started"] or now < T + 1260 or (k in st["done"] and st["done"][k].get("final")):
            continue
        rec = st["done"].get(k, {"t": T, "tries": 0})
        rec["tries"] = rec.get("tries", 0) + 1
        try:
            group = [dict(e) for e in G[T]]
            if not all(e.get("actual") for e in group):
                act = rec.get("act")                       # пазим факта, за да не питаме BLS отново (лимит 25/ден)
                if act is None:
                    act = bls_actuals(group, T) if is_bls(group) else {}
                    if act is not None and any(e["name"] == CLAIMS for e in group):
                        c = fred_claims(T)
                        act = None if c is None else dict(act, **{CLAIMS: c})
                if act is None:
                    rec["note"] = "още няма новите данни (BLS/FRED)"
                    raise RuntimeError("no actual yet")
                rec["act"] = act
                for e in group:
                    if e["name"] in act and not e.get("actual"):
                        e["actual"], e["src"] = act[e["name"]], ("FRED" if e["name"] == CLAIMS else "BLS")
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
            "history": hist[:30], "upcoming": upcoming, "bt": bt, "bars": bars[-400:], "tested": TESTED,
            "px": bars[-1][4] if bars else None, "ff_updated": cal.get("updated")}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    r = run_step()
    print(r["balance"], len(r["trades"]), r["upcoming"][:2])
    for v in (r["bt"] or {}).get("variants", []):
        print(v["name"][:60], v["stats"])
