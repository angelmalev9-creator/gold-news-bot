#!/usr/bin/env python3
"""
EUR/USD снайпер на новини (демо, без истински пари).

Правила:
  - търгува силните новини на BLS за долара: заплатите (NFP, безработица, почасово заплащане),
    инфлацията (CPI) и цените на производител (PPI), плюс седмичните молби за помощ при безработица
    (Unemployment Claims, в четвъртък), когато излизат сами. Тестът на 219 новини за USD и EUR показа,
    че другите новини дават много сделки, но почти без печалба;
  - на AUD/USD: инфлацията (CPI) и работните места на Австралия, фактът от официалното API на ABS.
    От новините на Англия, Канада, Австралия и Нова Зеландия само тези печелеха ясно в теста;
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
import calendar
import glob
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
AU_TICKS = os.path.join(gb.DATA, "snipe", "audusd_news.json.gz")
US_TICKS = os.path.join(gb.DATA, "snipe", "us")                   # USD/JPY, злато и S&P 500 около същите новини
US_MK = ("USDJPY", "XAUUSD", "USA500IDXUSD", "USATECHIDXUSD")
STOCKS = ("USA500IDXUSD", "USATECHIDXUSD")                          # S&P 500 и Nasdaq делят един риск (по половина)
# "Пипът" на всеки пазар е мащабиран по обичайния ход в първите 5 мин след новините (медианата спрямо EUR/USD за 12.2025-12.2026):
# USD/JPY 1.34 пъти, златото $1.32, S&P 500 1.05 пункта, Nasdaq 4.57 пункта. Така стоп 5 и трейлинг 3 са еднакво големи на всички пазари.
UNIT = {"EURUSD": 0.0001, "AUDUSD": 0.0001, "USDJPY": 0.0134, "XAUUSD": 1.32, "USA500IDXUSD": 1.05, "USATECHIDXUSD": 4.57}
SCALE = {"USDJPY": 1e3, "XAUUSD": 1e3, "USA500IDXUSD": 1e3, "USATECHIDXUSD": 1e3}             # делителят на цените в тиковете на Dukascopy
SIGN = {"USDJPY": 1, "XAUUSD": -1, "USA500IDXUSD": -1, "USATECHIDXUSD": -1}               # силни данни за САЩ: доларът нагоре, златото и акциите надолу
LIVE = dict(lat=1, sl=5, be=5, trail=3, tp=None, hold=300, news="live", au=True, us=True, nq=True, cl_fx=True)
# cl_fx: молбите (Unemployment Claims) само на EUR/USD и USD/JPY. На златото, S&P 500 и Nasdaq те дават 73 сделки за +€504
# (52-60% печеливши), а са половината от загубите. Без тях: 47 губещи вместо 79, печалбата -2%.
SHOW = [("Снайперът: EUR/USD, USD/JPY, злато, S&P 500 + Nasdaq (по €50) и AUD/USD, вход 1 сек, стоп 5, трейлинг 3, до 5 мин", LIVE),
        ("Молбите и на златото, S&P 500 и Nasdaq (както до 08.12, 14:30)", dict(LIVE, cl_fx=False)),
        ("Без Nasdaq: S&P 500 с цели €100 (както до 08.12, 14:00)", dict(LIVE, nq=False, cl_fx=False)),
        ("Без USD/JPY, златото, S&P 500 и Nasdaq (както до 08.12 сутринта)", dict(LIVE, us=False, nq=False)),
        ("Само EUR/USD (бекъпът v1)", dict(LIVE, au=False, us=False)),
        ("Само новините на BLS, само EUR/USD", dict(LIVE, news="bls", au=False, us=False)),
        ("Старите настройки: трейлинг 5 пипа, до 15 мин", dict(LIVE, trail=5, hold=900)),
        ("Всички новини за USD и EUR (червени и средни), само EUR/USD", dict(LIVE, news="all", au=False, us=False)),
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
          ("Снайперът на EUR/USD без филтри (всичките 52 сделки)", 52, 81, 9116, None),
          ("+ посоката на лихвите: 2-годишна лихва на САЩ минус еврозоната, последните 5 дни", 21, 81, 3068, None),
          ("+ посоката на лихвите за последните 20 дни", 21, 86, 2696, None),
          ("+ спекулантите (отчетът COT) трупат позиции в посоката на сделката", 30, 80, 5218, None),
          ("+ спекулантите (COT) не са претоварени в посоката на сделката", 36, 83, 6496, None),
          ("Размер на изненадата: малка (до 0.5 пъти обичайната), EUR/USD и AUD/USD", 18, 78, 674, None),
          ("Размер на изненадата: средна (0.5 до 1.4 пъти обичайната)", 18, 72, 2480, None),
          ("Размер на изненадата: голяма (над 1.4 пъти обичайната)", 19, 95, 4962, None),
          ("ICT/SMC 5 мин без новини: sweep + смяна на структурата + order block", 182, 26, -1168, 3437),
          ("ICT/SMC 5 мин без новини: breaker block", 186, 24, -3288, 5672),
          ("ICT Silver Bullet: sweep + FVG между 10 и 11 ч. Ню Йорк", 21, 19, -1411, 1411),
          # Популярни стратегии от GitHub (freqtrade-strategies, je-suis-tm/quant-trading): правилата са пренаписани
          # наново, чуждият код не е пускан. 1 ч и 3 ч: Yahoo 1ч, 02.2024-12.2026 (3 години); 5 мин: Dukascopy, 12.2024-12.2026.
          ("GitHub: Parabolic SAR (quant-trading, 1 ч), 3 години; губи 12.2024-11.2025", 1143, 35, 2933, 5515),
          ("GitHub: Bollinger + RSI (freqtrade BbandRsi, 1 ч), 3 години; губи 12.2024-11.2025", 303, 27, 1763, 1665),
          ("GitHub: Volatility System (freqtrade, 3 ч), 3 години; губи през 2024", 108, 35, 1130, 1914),
          ("GitHub: MACD (quant-trading, 1 ч), 3 години; губи през 2024", 1233, 34, 438, 3227),
          ("GitHub: Supertrend x3 (freqtrade, 1 ч), 3 години; губи 12.2024-11.2025", 479, 34, 373, 2060),
          ("GitHub: ADX Momentum (freqtrade, 1 ч), 3 години; губи и в трите", 343, 28, -4712, 5435),
          ("GitHub: Dual Thrust (quant-trading, 5 мин), 2 години", 99, 44, 396, 244),
          ("GitHub: London Breakout (quant-trading, 5 мин), 2 години", 230, 52, -87, 2059),
          ("GitHub: ClucMay72018 (freqtrade, 5 мин), 2 години", 2802, 59, -7591, 11388),
          ("GitHub: EMA20 тренд (freqtrade TrendFollowing, 5 мин), 2 години", 13768, 19, -108769, 109266),
          ("Превключвател по ситуация (тренд/странично x волатилност): избран по 2024, проверен на 2025-2026", 468, 34, -1029, 3704),
          ("Класически превключвател: MACD в тренд + Bollinger/RSI странично, 3 години; губи 12.2024-11.2025", 559, 36, 936, 2671),
          # Дневна търговия след новината на EUR/USD (1-мин цени, 12.2025-12.2026): посоката на новината задържана до 20:00 UTC
          ("Дневна сделка след новината: вход след 5 мин в посоката ѝ, стоп 15 пипа, до 20:00 UTC", 44, 43, 846, 509),
          ("Дневна сделка след новината: същото с трейлинг 10 пипа", 44, 66, 205, 582),
          ("Дневна сделка след новината: само ако първите 5 мин са в посоката, трейлинг 10", 32, 62, -71, 493),
          ("Дневна сделка след новината: от 1-вата минута до 20:00 UTC, стоп 20", 44, 41, 144, 565),
          # Разпределение на риска в снайпера (4-те пазара + AUD/USD, 12.2025-12.2026); сега: 234 сд., 74%, +24 665, DD 338
          ("Риск по размера на изненадата: x0.5 при малка, x1.25 при голяма (същият общ риск); помага само във 2-рата половина", 234, 74, 27755, 362),
          ("€50 при малка изненада, иначе €100 (рискът пада с 12%)", 234, 74, 23547, 338),
          ("Пропуска, ако в първата секунда цената вече е тръгнала срещу посоката", 221, 73, 21030, 338),
          ("Сребро (XAG/USD) на същите новини, същите правила; губи и в двете половини", 50, 38, -1126, 1162)]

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
DUKA = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
AU = ("CPI m/m", "CPI y/y", "Trimmed Mean CPI m/m", "Employment Change", "Unemployment Rate")
AU_HEAVY = ("Employment Change", "CPI m/m", "CPI y/y")
ABS_CPI = "https://data.api.abs.gov.au/rest/data/ABS,CPI,2.0.0/all?startPeriod={p}&format=csvfilewithlabels"
ABS_LF = "https://data.api.abs.gov.au/rest/data/ABS,LF,1.0.0/M3+M13.3.1599.20.AUS.M?startPeriod={p}&format=csvfilewithlabels"
PAIR = {"EURUSD": "EUR/USD", "AUDUSD": "AUD/USD", "USDJPY": "USD/JPY", "XAUUSD": "Злато", "USA500IDXUSD": "S&P 500", "USATECHIDXUSD": "Nasdaq 100"}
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


def au_groups(events):
    g = {}
    for e in events:
        if e["cur"] == "AUD" and e["name"] in AU and e["impact"] in ("high", "medium"):
            g.setdefault(e["t"], []).append(e)
    return g


def au_surprise(group):
    """Посока на австралийския долар: +1 по-силен от прогнозата (купува AUD/USD), -1 по-слаб."""
    sc, used = 0, []
    for e in group:
        a, f = num(e.get("actual")), num(e.get("forecast"))
        if a is None or f is None or a == f:
            continue
        s = -1 if "Unemployment" in e["name"] else 1
        s *= 1 if a > f else -1
        sc += s * (2 if e["name"] in AU_HEAVY else 1)
        used.append({"name": e["name"], "actual": e["actual"], "forecast": e["forecast"], "aud": s})
    return (1 if sc > 0 else -1 if sc < 0 else 0), used


def markets(events, P):
    """[(двойка, час на новината, новините)] за варианта P."""
    out = [("EURUSD", T, v) for T, v in groups(events, P["news"]).items()]
    if P.get("us"):
        out += [(m, T, v) for T, v in groups(events, P["news"]).items() for m in US_MK
                if (m != "USATECHIDXUSD" or P.get("nq")) and not (P.get("cl_fx") and m != "USDJPY" and all(e["name"] == CLAIMS for e in v))]
    if P.get("au"):
        out += [("AUDUSD", T, v) for T, v in au_groups(events).items()]
    return sorted(out, key=lambda x: x[1])


def side_of(pair, group):
    if pair == "AUDUSD":
        return au_surprise(group)
    d, used = surprise(group)
    return d * SIGN.get(pair, -1), used


def abs_actuals(group, t):
    """Фактът от официалното API на ABS (Австралия). Месецът на данните: последният месец, свършил поне 8 дни преди новината."""
    import csv, io
    g = time.gmtime(t)
    y, m = g.tm_year, g.tm_mon
    while True:
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        end = calendar.timegm((y + (m == 12), m % 12 + 1, 1, 0, 0, 0, 0, 0, 0))
        if t - end >= 8 * 86400:
            break
    ref = f"{y}-{m:02d}"
    py, pm = (y, m - 2) if m > 2 else (y - 1, m + 10)
    start = f"{py}-{pm:02d}"
    names = {e["name"] for e in group}
    out = {}

    def rows(url):
        raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode()
        return list(csv.DictReader(io.StringIO(raw)))
    if names & {"CPI m/m", "CPI y/y", "Trimmed Mean CPI m/m"}:
        v = {(r["MEASURE"], r["INDEX"], r["TSEST"]): float(r["OBS_VALUE"]) for r in rows(ABS_CPI.format(p=start))
             if r.get("REGION") == "50" and r.get("FREQ") == "M" and r.get("TIME_PERIOD") == ref and r.get("OBS_VALUE")}
        for n, k in (("CPI m/m", ("2", "10001", "10")), ("CPI y/y", ("3", "10001", "10")), ("Trimmed Mean CPI m/m", ("2", "999902", "20"))):
            if n in names:
                if k not in v:
                    return None
                out[n] = f"{v[k]:.1f}%"
    if names & {"Employment Change", "Unemployment Rate"}:
        v = {(r["MEASURE"], r["TIME_PERIOD"]): float(r["OBS_VALUE"]) for r in rows(ABS_LF.format(p=start)) if r.get("OBS_VALUE")}
        prev = f"{y}-{m - 1:02d}" if m > 1 else f"{y - 1}-12"
        if ("M3", ref) not in v or ("M13", ref) not in v:
            return None
        if "Unemployment Rate" in names:
            out["Unemployment Rate"] = f"{v[('M13', ref)]:.1f}%"
        if "Employment Change" in names and ("M3", prev) in v:
            out["Employment Change"] = f"{v[('M3', ref)] - v[('M3', prev)]:.1f}K"
    return out


# ------------------------------------------------------------------ тиковете
def duka_hour(h0, sym="EURUSD"):
    g = time.gmtime(h0)
    url = DUKA.format(s=sym, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday, h=g.tm_hour)
    try:
        raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40).read()
    except Exception as e:
        if "404" in str(e):
            return []
        raise
    if not raw:
        return []
    r = lzma.decompress(raw)
    k = SCALE.get(sym, 1e5)
    return [(h0 * 1000 + ms, ask / k, bid / k) for ms, ask, bid, _, _ in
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


def window(t, sym="EURUSD"):
    ticks = []
    for h0 in sorted({(t - 600) // 3600 * 3600, t // 3600 * 3600, (t + 1200) // 3600 * 3600}):
        ticks += duka_hour(h0, sym)
    return seconds(ticks, t - 600, t + 1200)


# ------------------------------------------------------------------ сделката
def trade(sec, T, side, P, pair="EURUSD"):
    """Вход P['lat'] сек след новината (ask при покупка, bid при продажба). Стоп, стоп на входа,
    трейлинг и изход по време. Ако в една секунда има и стоп, и нов връх, се брои стопът."""
    S0 = [x[0] for x in sec]
    i = bisect.bisect_left(S0, T + P["lat"])
    if i >= len(sec) or sec[i][0] > T + P["lat"] + 30:
        return None
    pip = UNIT.get(pair, PIP)
    sl, be = P["sl"] * pip, (P["be"] * pip if P["be"] else None)
    tr, tp = (P["trail"] * pip if P["trail"] else None), (P["tp"] * pip if P["tp"] else None)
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
    w = 0.5 if (P.get("nq") and pair in STOCKS) else 1.0           # S&P 500 и Nasdaq делят риска
    return {"t": T, "entry_t": sec[i][0], "exit_t": x[0], "side": "BUY" if side > 0 else "SELL",
            "entry": round(e, 5), "exit": round(ex, 5), "sl0": round(e - sl * side, 5), "pips": round((ex - e) * side / pip, 1),
            "best_pips": round(mfe / pip, 1), "reason": why, "r": round(r, 2), "pnl": round(r * RISK * w, 2), "w": w,
            "lots": round(RISK * 1.16 / sl / 1e5, 2), "size": size(pair, e, sl, w), "spread": round((sec[i][1] - sec[i][2]) / pip, 1)}


def size(pair, e, sl, w=1.0):
    """Колко се купува за риска на сделката при този стоп (за таблицата)."""
    usd = RISK * 1.16 * w
    if pair == "USDJPY":
        return f"{usd * e / sl / 1e5:.2f} лота"
    if pair == "XAUUSD":
        return f"{usd / sl:.0f} унции"
    if pair in STOCKS:
        return f"{usd / sl:.0f} CFD по $1 на пункт"
    return f"{usd / sl / 1e5:.2f} лота"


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
    DD = {}
    for pair, fn in (("EURUSD", TICKS), ("AUDUSD", AU_TICKS)):
        with gzip.open(fn, "rt") as f:
            DD[pair] = {int(k): v for k, v in json.load(f).items() if v}
    for pair in US_MK:
        DD[pair] = {}
        for fn in sorted(glob.glob(os.path.join(US_TICKS, pair + "_*.json.gz"))):
            with gzip.open(fn, "rt") as f:
                DD[pair].update({int(k): v for k, v in json.load(f).items() if v})
    var = []
    for name, P in SHOW:
        tr = []
        for pair, T, group in markets(events, P):
            if T not in DD[pair]:
                continue
            side, used = side_of(pair, group)
            if not side:
                continue
            x = trade(DD[pair][T], T, side, P, pair)
            if x:
                x["news"] = [u["name"] for u in used]
                x["pair"] = pair
                tr.append(x)
        st = gb.stats(tr, START)
        var.append({"name": name, "params": P, "stats": st, "trades": tr if P is LIVE else [], "rp": [rp(x) for x in tr]})
    last = var[0]["trades"][-1] if var[0]["trades"] else None
    D = DD["EURUSD"]
    return {"from": min(D), "to": max(D), "events": len(D), "events_au": len(DD["AUDUSD"]), "variants": var,
            "markets": {PAIR[k]: len(v) for k, v in DD.items()},
            "paths": {pkey(x): rpath(DD[x["pair"]][x["t"]], x) for x in var[0]["trades"]},
            "last": {"trade": last, "path": path(DD[last["pair"]][last["t"]], last["t"])} if last else None}


def pkey(x):
    return str(x["t"]) if x.get("pair", "EURUSD") == "EURUSD" else f'{x["pair"]}:{x["t"]}'


def rp(x):
    """Сделката накратко за реплея в таблото (резултатът е в R, таблото го смята за избрания депозит и риск)."""
    return {"t": x["t"], "e": x["entry_t"], "x": x["exit_t"], "s": 1 if x["side"] == "BUY" else -1, "r": x["r"], "p": x["pips"],
            "why": x["reason"], "en": x["entry"], "ex": x["exit"], "sp": x["spread"], "n": ", ".join(x.get("news", [])),
            "pa": PAIR.get(x.get("pair", "EURUSD")), "pk": pkey(x), "w": x.get("w", 1)}


def rpath(sec, x):
    """Цената около сделката за анимацията на реплея: [секунди от новината, пипове от входа], от -30 сек до изхода + 60 сек."""
    out, last = [], None
    for s in sec:
        if x["t"] - 30 <= s[0] <= x["exit_t"] + 60:
            if s[0] - (last or 0) >= (1 if s[0] < x["t"] + 120 else 5):
                out.append([s[0] - x["t"], round(((s[7] + s[8]) / 2 - x["entry"]) / UNIT.get(x.get("pair"), PIP), 1)])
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
    MK = markets(cal["events"], LIVE)
    changed = not os.path.exists(STATE)
    for pair, T, grp in MK:
        k = str(T) if pair == "EURUSD" else f"{pair}:{T}"
        if T < st["started"] or now < T + 1260 or (k in st["done"] and st["done"][k].get("final")):
            continue
        rec = st["done"].get(k, {"t": T, "tries": 0})
        rec["tries"] = rec.get("tries", 0) + 1
        rec["pair"] = pair
        try:
            group = [dict(e) for e in grp]
            if not all(e.get("actual") for e in group):
                act = rec.get("act")                       # пазим факта, за да не питаме BLS отново (лимит 25/ден)
                if act is None and pair in US_MK:          # USD/JPY, златото и S&P 500 ползват факта, взет за EUR/USD
                    act = st["done"].get(str(T), {}).get("act")
                if act is None and pair == "AUDUSD":
                    act = abs_actuals(group, T)
                elif act is None:
                    act = bls_actuals(group, T) if is_bls(group) else {}
                    if act is not None and any(e["name"] == CLAIMS for e in group):
                        c = fred_claims(T)
                        act = None if c is None else dict(act, **{CLAIMS: c})
                if act is None:
                    rec["note"] = "още няма новите данни (" + ("ABS" if pair == "AUDUSD" else "BLS/FRED") + ")"
                    raise RuntimeError("no actual yet")
                rec["act"] = act
                for e in group:
                    if e["name"] in act and not e.get("actual"):
                        e["actual"], e["src"] = act[e["name"]], ("ABS" if pair == "AUDUSD" else "FRED" if e["name"] == CLAIMS else "BLS")
            rec["news"] = [{"name": e["name"], "actual": e.get("actual", ""), "forecast": e.get("forecast", ""),
                            "previous": e.get("previous", ""), "src": e.get("src", "Forex Factory")} for e in group]
            d, used = side_of(pair, group)
            rec["side"] = d
            if not d:
                rec.update(final=True, note="няма изненада спрямо прогнозата, не влиза")
            else:
                sec = window(T, pair)
                if not sec or sec[-1][0] < T + 900:
                    rec["note"] = "чака тиковете от Dukascopy (идват след края на часа)"
                    raise RuntimeError("no ticks yet")
                x = trade(sec, T, d, LIVE, pair)
                rec["path"] = path(sec, T)
                if x:
                    x["news"], x["pair"] = [u["name"] for u in used], pair
                    rec.update(final=True, trade=x, note="")
                else:
                    rec.update(final=True, note="няма цена в първите 30 сек")
        except Exception as e:
            print("снайпер", pair, time.strftime("%d.%m %H:%M", time.gmtime(T)), e)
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
    up = {}
    for pair, T, grp in MK:                                    # една новина = един ред, с пазарите, на които стреля
        if now - 1260 < T <= now + 14 * 86400:
            u = up.setdefault((T, tuple(e["name"] for e in grp)), {"t": T, "pair": [], "news": [
                {"name": e["name"], "forecast": e.get("forecast", ""), "previous": e.get("previous", "")} for e in grp]})
            u["pair"].append(PAIR[pair])
    upcoming = [dict(u, pair=" · ".join(u["pair"])) for u in sorted(up.values(), key=lambda u: u["t"])]
    bt = None
    try:
        bt = backtest(cal["events"])
    except Exception as e:
        print("EUR/USD бектест: грешка", e)
    hist = sorted(st["done"].values(), key=lambda r: -r["t"])
    return {"params": LIVE, "risk_eur": RISK, "risk_pct": RISK_PCT, "start_balance": START, "started": st["started"],
            "trades": trades, "stats": gb.stats(trades, START), "balance": round(START + sum(t["pnl"] for t in trades), 2),
            "history": hist[:60], "upcoming": upcoming, "bt": bt, "bars": bars[-400:], "tested": TESTED,
            "px": bars[-1][4] if bars else None, "ff_updated": cal.get("updated")}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    r = run_step()
    print(r["balance"], len(r["trades"]), r["upcoming"][:2])
    for v in (r["bt"] or {}).get("variants", []):
        print(v["name"][:60], v["stats"])
