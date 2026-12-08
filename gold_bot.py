#!/usr/bin/env python3
"""
Gold News Bot (DEMO) - чете новини от TradingView, оценява ги за златото
и търгува XAUUSD само на хартия (paper trading). Без брокер, без реални пари.

Команди:
  python gold_bot.py dashboard          # бектест + отваря dashboard.html в браузъра
  python gold_bot.py paper              # демо робот на живо, обновява dashboard.html (Ctrl+C = стоп)
  python gold_bot.py backtest           # бектест в конзолата
  python gold_bot.py score              # последните заглавия с оценка
  python gold_bot.py fetch              # само дърпа новите заглавия
  По подразбиране търгува ОБРАТНО на новината; --follow = по посоката на новината.

Само стандартна библиотека на Python 3.9+ - нищо не трябва да се инсталира.
Цени: Yahoo Finance GC=F (фючърс на злато, движи се почти 1:1 със спот XAUUSD).
"""
import argparse
import bisect
import csv
import json
import os
import re
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
NEWS_FILE = os.path.join(DATA, "news.jsonl")
PAPER_STATE = os.path.join(DATA, "paper_state.json")
PAPER_TRADES = os.path.join(DATA, "paper_trades.csv")
DASHBOARD = os.path.join(BASE, "dashboard.html")
UA = {"User-Agent": "Mozilla/5.0 (gold-news-demo-bot)"}

TV_SYMBOLS = ["OANDA:XAUUSD", "TVC:GOLD", "COMEX:GC1!"]
TV_URL = "https://news-headlines.tradingview.com/v2/headlines?client=web&lang=en&symbol={sym}"
YF_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={iv}"

# ---------------------------------------------------------------- настройки
CFG = {
    "risk_eur": 100.0,       # колко € губиш, ако удари стопа (размерът се смята от това)
    "threshold": 1.0,        # минимален |score| за сделка (по-ниско = повече сделки)
    "hold_hours": 4,         # максимално държане на позиция (часове)
    "stop_pct": 0.8,         # стоп-лос в % от входа
    "take_pct": 1.2,         # тейк-профит в % от входа
    "max_open": 3,           # до толкова позиции едновременно
    "cost_per_oz": 0.40,     # спред + комисионна в $ на унция (на сделка)
    "start_balance": 10000.0,  # демо сметка в €
    "contrarian": True,      # True = търгува ОБРАТНО на новината (--follow = по новината)
    # индикатори (на часовите бари, само затворени бари преди новината)
    "filters": ["rsi_mr"],   # "rsi", "rsi_mr", "trend", "bb" - сделката се прави само ако всички потвърждават
    "atr_stops": True,       # True = стоп/тейк от ATR вместо фиксирани %
    "atr_mult": 1.5,         # стоп = atr_mult * ATR(14), тейк = 1.5 * стопа
    "stop_min_pct": 0.5,     # стопът никога не е по-близо от 0.5% ...
    "stop_max_pct": 1.0,     # ... и никога по-далеч от 1% от входа
    "trail": True,           # трейлинг тейк вместо фиксиран тейк
    "trail_start_r": 1.0,    # трейлингът тръгва при печалба = 1 x разстоянието до стопа
    "trail_dist_r": 0.5,     # и следва цената на 0.5 x разстоянието до стопа
    "trail_max_hours": 24,   # след като трейлингът е тръгнал, държи до 24 ч (без лимита hold_hours)
    "entry_delay_min": 30,   # влиза N минути СЛЕД новината (изчаква реакцията на пазара)
}

FILTER_NAMES = {
    "rsi": "RSI(14): не купува при RSI>65, не продава при RSI<35",
    "rsi_mr": "RSI(14) връщане: BUY само при RSI<45, SELL само при RSI>55",
    "trend": "EMA(50) тренд: BUY само над EMA50, SELL само под EMA50",
    "bb": "Bollinger(20,2): BUY само под средната линия, SELL само над нея",
}
# ------------------------------------------------------- оценка на новини
GOLD_WORDS = re.compile(r"\b(gold|xau|bullion|precious metals?|yellow metal)\b", re.I)
MACRO_WORDS = re.compile(r"\b(fed|fomc|powell|dollar|greenback|dxy|treasury|yields?|inflation|cpi|pce|"
                         r"rate (cut|hike)s?|payrolls|jobs|geopolitic|war|tariff)", re.I)

# (регулярен израз, тегло) - положително = бичи за златото, отрицателно = мечи
RULES = [
    # директно движение на златото
    (r"\bgold\b[^.]{0,40}\b(rises?|rose|gains?|climbs?|jumps?|surges?|soars?|rall(y|ies)|rebounds?|advances?|"
     r"higher|up\b|extends? gains|edges? up|spikes?)", +2.0),
    (r"\bgold\b[^.]{0,40}\b(falls?|fell|drops?|slips?|slides?|declines?|tumbles?|crash(es)?|plunges?|sinks?|"
     r"lower|down\b|retreats?|eases?|loses?|extends? losses|edges? (down|lower)|slump)", -2.0),
    (r"\b(record high|all-time high|fresh high|new high|hits? high)", +1.5),
    (r"\b(weekly|monthly|third|second) (loss|decline|drop)", -1.0),
    (r"\b(weekly|monthly) gain", +1.0),
    (r"\bbuy the dip\b|\bbargain hunting\b|\bdip buying\b", +0.5),
    (r"\bprofit[- ]taking\b|\boutflows?\b|\bselloff\b|\bsell-off\b", -1.0),
    (r"\binflows?\b|\bcentral banks? (buy|buying|purchases?)", +1.0),
    (r"\bsafe[- ]haven\b", +1.0),
    # долар / доходности
    (r"\b(firm|firmer|strong|stronger|rising|higher) (us )?dollar\b|\bdollar (rises?|gains?|firms?|strengthens?|jumps?|climbs?)", -1.5),
    (r"\b(weak|weaker|softer|falling|lower) (us )?dollar\b|\bdollar (falls?|slips?|weakens?|drops?|slides?|eases?)", +1.5),
    (r"\byields? (rise|rises|jump|climb|surge|higher)|\bhigher yields\b", -1.0),
    (r"\byields? (fall|falls|drop|slip|ease|lower)|\blower yields\b", +1.0),
    # Фед / лихви
    (r"\brate cuts?\b|\bdovish\b|\beasing\b|\bcut rates\b", +1.0),
    (r"\brate hikes?\b|\bhawkish\b|\bhike rates\b|\bfewer (rate )?cuts\b|\bhigher for longer\b", -1.0),
    # риск
    (r"\b(geopolitic\w*|tensions?|war|conflict|escalat\w+|missile|sanctions?)\b", +0.5),
    (r"\b(recession|slowdown) (fears?|worries|risks?)\b", +0.5),
    (r"\b(ceasefire|peace deal|truce|de-escalat\w+)\b", -0.5),
    (r"\b(hot|strong|robust|upbeat) (jobs|payrolls|inflation|data)\b", -0.5),
    (r"\b(weak|soft|cool|cooling) (jobs|payrolls|inflation|data)\b", +0.5),
]
RULES = [(re.compile(p, re.I), w) for p, w in RULES]


def score_headline(title):
    """Връща (score, причини). Заглавия без злато и без макро -> 0."""
    t = title or ""
    gold = bool(GOLD_WORDS.search(t))
    macro = bool(MACRO_WORDS.search(t))
    if not gold and not macro:
        return 0.0, []
    s, why = 0.0, []
    for rx, w in RULES:
        m = rx.search(t)
        if m:
            s += w
            why.append(f"{m.group(0)!r}:{w:+g}")
    if not gold:          # само макро новина - половин тегло
        s *= 0.5
    if CFG.get("contrarian"):
        s = -s
    return round(s, 2), why


# ----------------------------------------------------------------- данни
def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def load_news():
    items = {}
    if os.path.exists(NEWS_FILE):
        with open(NEWS_FILE, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line:
                    it = json.loads(line)
                    items[it["id"]] = it
    return items


def fetch_news(verbose=True):
    """Дърпа заглавията от TradingView и добавя новите в news.jsonl. Връща списък с новите."""
    os.makedirs(DATA, exist_ok=True)
    known = load_news()
    new = []
    for sym in TV_SYMBOLS:
        try:
            data = http_json(TV_URL.format(sym=urllib.request.quote(sym, safe=":")))
        except Exception as e:
            print(f"[!] TradingView {sym}: {e}", file=sys.stderr)
            continue
        for it in data.get("items", []):
            if it["id"] in known:
                continue
            rec = {"id": it["id"], "published": int(it["published"]), "source": it.get("source", ""),
                   "title": it.get("title", ""), "url": "https://www.tradingview.com" + it.get("storyPath", "")}
            known[rec["id"]] = rec
            new.append(rec)
    if new:
        with open(NEWS_FILE, "a", encoding="utf-8") as f:
            for rec in sorted(new, key=lambda r: r["published"]):
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if verbose:
        print(f"Нови заглавия: {len(new)}  | общо в базата: {len(known)}")
    return sorted(new, key=lambda r: r["published"])


def fetch_prices(rng="3mo", interval="60m"):
    """Часови OHLC бари на GC=F: списък от dict(t, o, h, l, c), t = начало на бара (unix)."""
    d = http_json(YF_URL.format(sym="GC=F", rng=rng, iv=interval))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(d["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        bars.append({"t": t, "o": o, "h": h, "l": l, "c": c})
    return bars


def last_price():
    d = http_json(YF_URL.format(sym="GC=F", rng="1d", iv="1m"))["chart"]["result"][0]
    return float(d["meta"]["regularMarketPrice"])


def ts(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def eurusd():
    try:
        d = http_json(YF_URL.format(sym="EURUSD=X", rng="5d", iv="1d"))["chart"]["result"][0]
        return float(d["meta"]["regularMarketPrice"])
    except Exception:
        return 1.08


def size_oz(cfg, entry, fx, stop_dist=None):
    """Унции така, че загубата при стопа (вкл. разходи) да е risk_eur."""
    risk_usd = cfg["risk_eur"] * fx
    per_oz = (stop_dist if stop_dist else entry * cfg["stop_pct"] / 100) + cfg["cost_per_oz"]
    return round(risk_usd / per_oz, 2)


# ------------------------------------------------------------ индикатори
def indicators(bars):
    """EMA20, EMA50, RSI14 (Wilder), ATR14, Bollinger(20,2). Стойност j ползва само бари <= j."""
    n = len(bars)
    c = [b["c"] for b in bars]
    ema = lambda p: _ema(c, p)
    rsi, atr = [None] * n, [None] * n
    ag = al = None
    tr_avg = None
    for j in range(1, n):
        d = c[j] - c[j - 1]
        g, l = max(d, 0), max(-d, 0)
        tr = max(bars[j]["h"] - bars[j]["l"], abs(bars[j]["h"] - c[j - 1]), abs(bars[j]["l"] - c[j - 1]))
        if j <= 14:
            ag = (ag or 0) + g / 14
            al = (al or 0) + l / 14
            tr_avg = (tr_avg or 0) + tr / 14
        else:
            ag = (ag * 13 + g) / 14
            al = (al * 13 + l) / 14
            tr_avg = (tr_avg * 13 + tr) / 14
        if j >= 14:
            rsi[j] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
            atr[j] = tr_avg
    mid, up, lo = [None] * n, [None] * n, [None] * n
    for j in range(19, n):
        w = c[j - 19:j + 1]
        m = sum(w) / 20
        sd = (sum((x - m) ** 2 for x in w) / 20) ** 0.5
        mid[j], up[j], lo[j] = m, m + 2 * sd, m - 2 * sd
    return {"c": c, "ema20": ema(20), "ema50": ema(50), "rsi": rsi, "atr": atr, "bb_mid": mid, "bb_up": up, "bb_lo": lo}


def _ema(c, p):
    out, e, k = [None] * len(c), None, 2 / (p + 1)
    for j, x in enumerate(c):
        e = x if e is None else x * k + e * (1 - k)
        if j >= p - 1:
            out[j] = e
    return out


def ind_snapshot(ind, i):
    """Стойностите на последния ЗАТВОРЕН часов бар преди бар i."""
    j = i - 1
    if j < 0 or j >= len(ind["c"]) or ind["rsi"][j] is None or ind["ema50"][j] is None or ind["bb_mid"][j] is None:
        return None
    return {k: ind[k][j] for k in ind}


def confirm(side, v, cfg):
    """Връща (ok, текст). Ако няма данни за индикаторите, пуска сделката."""
    if not v:
        return True, ""
    note = f"RSI {v['rsi']:.0f} · {'над' if v['c'] > v['ema50'] else 'под'} EMA50 · ATR {v['atr']:.1f}"
    for f in cfg.get("filters", []):
        if f == "rsi" and ((side > 0 and v["rsi"] > 65) or (side < 0 and v["rsi"] < 35)):
            return False, note
        if f == "rsi_mr" and ((side > 0 and v["rsi"] >= 45) or (side < 0 and v["rsi"] <= 55)):
            return False, note
        if f == "trend" and ((side > 0 and v["c"] < v["ema50"]) or (side < 0 and v["c"] > v["ema50"])):
            return False, note
        if f == "bb" and ((side > 0 and v["c"] > v["bb_mid"]) or (side < 0 and v["c"] < v["bb_mid"])):
            return False, note
    return True, note


def stops_for(cfg, side, entry, v):
    """(стоп, тейк, разстояние до стопа). Стопът е ограничен между stop_min_pct и stop_max_pct."""
    if cfg.get("atr_stops") and v and v.get("atr"):
        dist = cfg["atr_mult"] * v["atr"]
    else:
        dist = entry * cfg["stop_pct"] / 100
    dist = min(max(dist, entry * cfg["stop_min_pct"] / 100), entry * cfg["stop_max_pct"] / 100)
    take = None if cfg.get("trail") else entry + side * 1.5 * dist
    return entry - side * dist, take, dist


def simulate(p, m5, cfg, now=None):
    """Води позицията по 5-мин бари от входа нататък (стоп, трейлинг, тейк, време).
    Връща (изход или None, текущ стоп, трейлингът активен ли е).
    Консервативно: в рамките на един бар първо се проверява стопът, после се мести трейлингът."""
    side = 1 if p["side"] == "BUY" else -1
    entry, dist = p["entry"], p["dist"]
    sl, tp = p["sl0"], p.get("tp")
    peak, active = entry, False
    for b in m5:
        if b["t"] < p["entry_t"]:
            continue
        limit = p["entry_t"] + (cfg["trail_max_hours"] if active else cfg["hold_hours"]) * 3600
        if b["t"] >= limit:
            return (b["t"], b["o"], "трейлинг/време" if active else "време"), sl, active
        if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
            px = min(sl, b["o"]) if side > 0 else max(sl, b["o"])      # гап през стопа = по-лоша цена
            why = "трейлинг" if active and (sl - entry) * side > 0 else ("стоп" if not active else "трейлинг (БЕ)")
            return (b["t"] + 300, px, why), sl, active
        if tp is not None and ((b["h"] >= tp) if side > 0 else (b["l"] <= tp)):
            return (b["t"] + 300, tp, "тейк"), sl, active
        if cfg.get("trail"):
            peak = max(peak, b["h"]) if side > 0 else min(peak, b["l"])
            if (peak - entry) * side >= cfg["trail_start_r"] * dist:
                active = True
            if active:
                new_sl = peak - side * cfg["trail_dist_r"] * dist
                sl = max(sl, new_sl) if side > 0 else min(sl, new_sl)
    if now is not None and m5:
        limit = p["entry_t"] + (cfg["trail_max_hours"] if active else cfg["hold_hours"]) * 3600
        if now >= limit:
            return (now, m5[-1]["c"], "трейлинг/време" if active else "време"), sl, active
    return None, sl, active


def open_position(n, s, why, side, entry_t, entry, v, note, cfg, fx):
    sl, tp, dist = stops_for(cfg, side, entry, v)
    return {"side": "BUY" if side > 0 else "SELL", "entry": round(entry, 2), "entry_t": entry_t,
            "oz": size_oz(cfg, entry, fx, dist), "ind": note, "dist": round(dist, 2),
            "sl0": round(sl, 2), "sl": round(sl, 2), "tp": round(tp, 2) if tp else None, "trail_on": False,
            "news_t": n["published"], "title": n["title"], "url": n.get("url", ""),
            "source": n.get("source", ""), "score": s, "why": ", ".join(why)}


def make_trade(n, s, why, side, entry_t, entry, exit_t, exit_px, reason, oz, cfg, fx, ind=""):
    pnl_usd = (exit_px - entry) * side * oz - cfg["cost_per_oz"] * oz
    return {"ind": ind, "news_t": n["published"], "title": n["title"], "url": n.get("url", ""), "source": n.get("source", ""),
            "score": s, "why": ", ".join(why), "side": "BUY" if side > 0 else "SELL",
            "entry_t": entry_t, "entry": round(entry, 2), "exit_t": exit_t, "exit": round(exit_px, 2),
            "reason": reason, "oz": oz, "pnl": round(pnl_usd / fx, 2)}


# -------------------------------------------------------------- бектест
def signals_from(news, cfg):
    """Новини със сигнал. Същото заглавие от няколко източника се брои веднъж."""
    out, seen = [], {}
    for n in news:
        s, why = score_headline(n["title"])
        if abs(s) < cfg["threshold"]:
            continue
        key = re.sub(r"\W+", " ", n["title"].lower()).strip()[:70]
        if key in seen and n["published"] - seen[key] < 6 * 3600:
            continue
        seen[key] = n["published"]
        out.append((n, s, why))
    return out


def run_backtest(cfg, bars=None, fx=None, quiet=False, m5=None):
    news = sorted(load_news().values(), key=lambda r: r["published"])
    if not news:
        print("Няма новини. Пусни първо: python gold_bot.py fetch")
        return None
    bars = bars or fetch_prices("3mo", "60m")
    fx = fx or eurusd()
    starts = [b["t"] for b in bars]
    ind = indicators(bars)
    sigs = []
    filtered = 0
    for n, s, why in signals_from(news, cfg):
        i = bisect.bisect_right(starts, n["published"])   # следващият бар СЛЕД новината
        if i < len(bars):
            ok, _ = confirm(1 if s > 0 else -1, ind_snapshot(ind, i), cfg)
            if ok:
                sigs.append((n, s, why, i))
            else:
                filtered += 1

    acc = {}
    for H in (1, 4, 24):
        hit = tot = 0
        for n, s, why, i in sigs:
            j = i + H - 1
            if j < len(bars) and bars[j]["c"] != bars[i]["o"]:
                tot += 1
                hit += (bars[j]["c"] > bars[i]["o"]) == (s > 0)
        acc[H] = (hit, tot)

    m5 = m5 or fetch_prices("1mo", "5m")
    s5 = [b["t"] for b in m5]
    trades, busy = [], []                 # busy: времена на изход на отворените позиции
    for n, s, why, i in sigs:
        j = bisect.bisect_right(s5, n["published"] + cfg["entry_delay_min"] * 60)   # първият 5-мин бар след новината (+ изчакване)
        if j >= len(m5):
            continue
        entry_t, entry = m5[j]["t"], m5[j]["o"]
        busy = [t for t in busy if t > entry_t]
        if len(busy) >= cfg["max_open"]:
            continue
        side = 1 if s > 0 else -1
        v = ind_snapshot(ind, i)
        _, note = confirm(side, v, cfg)
        p = open_position(n, s, why, side, entry_t, entry, v, note, cfg, fx)
        ex, _, _ = simulate(p, m5[j:], cfg, now=m5[-1]["t"] + 300)
        if not ex:
            continue                       # още отворена в края на данните
        trades.append(make_trade(n, s, why, side, entry_t, entry, ex[0], ex[1], ex[2], p["oz"], cfg, fx, note))
        busy.append(ex[0])

    res = {"news": news, "signals": sigs, "trades": trades, "acc": acc, "fx": fx, "filtered": filtered,
           "period": (news[0]["published"], news[-1]["published"])}
    if not quiet:
        print_report(cfg, res)
    return res


def stats(trades, start):
    if not trades:
        return {"n": 0, "wins": 0, "winrate": 0, "pnl": 0, "balance": start, "dd": 0, "pf": None, "per_day": 0}
    eq = peak = start
    dd = 0
    for t in sorted(trades, key=lambda t: t["exit_t"]):
        eq += t["pnl"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    wins = [t for t in trades if t["pnl"] > 0]
    gp = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in trades if t["pnl"] <= 0)
    days = max(1.0, (max(t["entry_t"] for t in trades) - min(t["entry_t"] for t in trades)) / 86400)
    return {"n": len(trades), "wins": len(wins), "winrate": round(100 * len(wins) / len(trades), 1),
            "pnl": round(eq - start, 2), "balance": round(eq, 2), "dd": round(dd, 2),
            "pf": round(gp / gl, 2) if gl else None, "per_day": round(len(trades) / days, 1)}


def print_report(cfg, r):
    st = stats(r["trades"], cfg["start_balance"])
    print("=" * 72)
    print(f"БЕКТЕСТ {ts(r['period'][0])} -> {ts(r['period'][1])} UTC | режим: "
          f"{'ОБРАТНО на новината' if cfg['contrarian'] else 'ПО новината'} | риск €{cfg['risk_eur']:.0f}/сделка")
    print(f"Новини: {len(r['news'])} | сигнали: {len(r['signals'])}")
    for H, (h, t) in r["acc"].items():
        if t:
            print(f"  посока познал след {H:>2} ч: {h}/{t} = {100*h/t:.0f}%")
    print(f"Сделки: {st['n']} (~{st['per_day']}/ден) | печеливши {st['winrate']}% | P&L €{st['pnl']:+,.2f} | "
          f"макс. просадка €{st['dd']:,.2f} | PF {st['pf']}")
    print("-" * 72)
    for t in r["trades"]:
        print(f"{ts(t['entry_t'])} {t['side']:4} {t['oz']:>5.2f}oz {t['entry']:>8.2f}->{t['exit']:>8.2f} "
              f"{t['reason']:5} €{t['pnl']:+8.2f}  {t['title'][:55]}")


# ------------------------------------------------------------- dashboard
def write_dashboard(cfg, bars, bt, paper_state=None, paper_trades=None, live_px=None, out=None, wsb=None, sb=None, extra=None):
    news = sorted(load_news().values(), key=lambda r: r["published"])[-60:]
    feed = []
    for n in reversed(news):
        s, why = score_headline(n["title"])
        act = "BUY" if s >= cfg["threshold"] else "SELL" if s <= -cfg["threshold"] else ""
        feed.append({"t": n["published"], "title": n["title"], "url": n.get("url", ""),
                     "source": n.get("source", ""), "score": s, "why": ", ".join(why), "act": act})
    cut = (bt["period"][0] - 86400) if bt else 0
    data = {
        "generated": int(time.time()),
        "cfg": cfg,
        "bars": [[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in bars if b["t"] >= cut],
        "bt": {"trades": bt["trades"] if bt else [], "stats": stats(bt["trades"] if bt else [], cfg["start_balance"]),
               "acc": {str(k): v for k, v in (bt["acc"] if bt else {}).items()},
               "period": bt["period"] if bt else None},
        "paper": None,
        "feed": feed,
        "live_px": live_px,
    }
    if bars:
        ri = indicators(bars)["rsi"]
        data["rsi"] = [[b["t"], round(r, 1)] for b, r in zip(bars, ri) if r is not None and b["t"] >= cut]
    if paper_state is not None:
        pt = paper_trades or []
        data["paper"] = {"trades": pt, "stats": stats(pt, cfg["start_balance"]),
                         "open": paper_state.get("positions", []), "balance": paper_state.get("balance"),
                         "started": paper_state.get("started"),
                         "signals": paper_state.get("signals", []), "pending": paper_state.get("pending", [])}
        v = ind_snapshot(indicators(bars), len(bars)) if bars else None
        data["now_ind"] = {k: round(v[k], 2) for k in ("c", "rsi", "ema50", "atr")} if v else None
    hp = os.path.join(DATA, "history_report.json")
    if os.path.exists(hp):
        with open(hp, encoding="utf-8") as f:
            h = json.load(f)
        for r in h.get("rows", []):
            r.pop("trades", None)
        data["history"] = h
    if wsb:
        data["wsb"] = wsb
    if sb:
        data["sb"] = sb
    for k, v in (extra or {}).items():
        if v:
            data[k] = v
    data["only"] = list(STRATEGIES)
    with open(os.path.join(BASE, "dashboard_template.html"), encoding="utf-8") as f:
        html = f.read()
    html = html.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False))
    out = out or DASHBOARD
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(html)
    os.replace(tmp, out)


# --------------------------------------------------------- paper trading
def load_state():
    if os.path.exists(PAPER_STATE):
        with open(PAPER_STATE, encoding="utf-8") as f:
            st = json.load(f)
        if "positions" not in st:                      # стар формат
            st["positions"] = [st["position"]] if st.get("position") else []
            st.pop("position", None)
        return st
    return {"balance": CFG["start_balance"], "positions": [], "started": int(time.time())}


def save_state(st):
    with open(PAPER_STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def load_paper_trades():
    if not os.path.exists(PAPER_TRADES):
        return []
    out = []
    with open(PAPER_TRADES, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                for k in ("news_t", "entry_t", "exit_t"):
                    r[k] = int(float(r[k]))
                for k in ("score", "entry", "exit", "oz", "pnl"):
                    r[k] = float(r[k])
                out.append(r)
            except (KeyError, ValueError):
                pass                                    # редове от стария формат
    return out


def log_trade(row):
    new = not os.path.exists(PAPER_TRADES)
    with open(PAPER_TRADES, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new:
            w.writeheader()
        w.writerow(row)


def run_paper(cfg, every, open_browser=True):
    os.makedirs(DATA, exist_ok=True)
    st = load_state()
    mode = "ОБРАТНО на новината" if cfg["contrarian"] else "ПО новината"
    print(f"ДЕМО робот ({mode}). Баланс €{st['balance']:,.2f}. Риск €{cfg['risk_eur']:.0f}/сделка. "
          f"Проверка на всеки {every} сек. Ctrl+C за стоп.")
    print(f"Dashboard: {DASHBOARD}  (обновява се сам)")
    print("Само на хартия - не се изпращат поръчки никъде.\n")
    fetch_news(verbose=False)                 # старите заглавия при пускане не се търгуват
    fx = eurusd()
    bars = fetch_prices("3mo", "60m")
    bt = run_backtest(cfg, bars, fx, quiet=True)
    bars_at = bt_at = time.time()
    opened_browser = False
    while True:
        try:
            now = int(time.time())
            if now - bars_at > 600:
                bars, bars_at = fetch_prices("3mo", "60m"), now
            if now - bt_at > 3600:
                fx = eurusd()
                bt, bt_at = run_backtest(cfg, bars, fx, quiet=True), now
            new = fetch_news(verbose=False)
            px = last_price()
            # 1) управление на отворените позиции
            keep = []
            m5 = fetch_prices("5d", "5m") if st["positions"] else []
            for p in st["positions"]:
                side = 1 if p["side"] == "BUY" else -1
                if "dist" not in p:
                    p["dist"], p["sl0"] = abs(p["entry"] - p["sl"]), p["sl"]
                ex, cur_sl, on = simulate(p, m5 + [{"t": now, "o": px, "h": px, "l": px, "c": px}], cfg, now)
                if not ex:
                    p["sl"], p["trail_on"] = round(cur_sl, 2), on
                    keep.append(p)
                    continue
                px_exit, reason = ex[1], ex[2]
                n = {"published": p["news_t"], "title": p["title"], "url": p["url"], "source": p["source"]}
                t = make_trade(n, p["score"], [p["why"]] if p["why"] else [], side, p["entry_t"], p["entry"],
                               ex[0], px_exit, reason, p["oz"], cfg, fx, p.get("ind", ""))
                st["balance"] = round(st["balance"] + t["pnl"], 2)
                log_trade(t)
                print(f"\n[{ts(now)}] ЗАТВОРЕНА {p['side']} @ {px_exit:.2f} ({reason}) €{t['pnl']:+.2f} "
                      f"| баланс €{st['balance']:,.2f}")
            st["positions"] = keep
            # 2) нови новини -> чакат entry_delay_min минути -> нови сделки
            pend = st.setdefault("pending", [])
            for n, s, why in signals_from(new, cfg):
                pend.append(n)
                print(f"\n[{ts(now)}] сигнал {s:+.1f}, влиза след {cfg['entry_delay_min']} мин: {n['title'][:60]}")
            due = [n for n in pend if now >= n["published"] + cfg["entry_delay_min"] * 60]
            st["pending"] = [n for n in pend if n not in due]
            for n in due:
                s, why = score_headline(n["title"])
                if len(st["positions"]) >= cfg["max_open"]:
                    print(f"\n[{ts(n['published'])}] сигнал {s:+.1f}, но вече има {cfg['max_open']} позиции: {n['title'][:60]}")
                    continue
                side = 1 if s > 0 else -1
                v = ind_snapshot(indicators(bars), len(bars))
                ok, note = confirm(side, v, cfg)
                if not ok:
                    print(f"\n[{ts(now)}] филтрирана ({note}): {n['title'][:60]}")
                    continue
                p = open_position(n, s, why, side, now, px, v, note, cfg, fx)
                st["positions"].append(p)
                print(f"\n[{ts(now)}] ОТВОРЕНА {p['side']} {p['oz']} oz @ {px:.2f} SL {p['sl']} TP {p['tp'] or 'трейлинг'} "
                      f"<- {n['source']}: {n['title'][:60]}")
            save_state(st)
            for p in st["positions"]:
                side = 1 if p["side"] == "BUY" else -1
                p["float"] = round(((px - p["entry"]) * side * p["oz"] - cfg["cost_per_oz"] * p["oz"]) / fx, 2)
            write_dashboard(cfg, bars, bt, st, load_paper_trades(), px)
            if open_browser and not opened_browser:
                webbrowser.open("file:///" + DASHBOARD.replace("\\", "/"))
                opened_browser = True
            fl = sum(p["float"] for p in st["positions"])
            print(f"[{ts(now)}] злато {px:.2f} | позиции {len(st['positions'])} (плаващо €{fl:+.2f}) "
                  f"| баланс €{st['balance']:,.2f}   ", end="\r")
        except KeyboardInterrupt:
            raise
        except Exception as e:
            print(f"\n[!] грешка: {e}")
        time.sleep(every)


# ------------------------------------------- една стъпка (за GitHub Actions)
# Кои стратегии се пускат и показват в таблото. "news" = търговията по новини (табовете „На живо“ и „Бектест“).
# Останалите: wsb, sb, mm, ro, tp, cz, pm. Потребителят поиска да остане само последната (PMax).
STRATEGIES = ("eu", "ht")          # EUR/USD снайпер на новини + HalfTrend на златото
EXTRA = (("mm", "million_moves"), ("ro", "reopen_scalp"), ("tp", "trend_portfolio"), ("cz", "sd_zones"), ("pm", "pmax"), ("ga", "gold_algo"), ("pa", "pa_choch"), ("oa", "of_auction"), ("ofb", "of_flow"), ("ht", "halftrend"), ("eu", "eu_sniper"))


def run_step(cfg, out):
    """Една проверка: нови новини -> сделки, изходи по 5-мин бари, обновен dashboard.
    Входът е на отварянето на първия 5-мин бар след новината, затова закъснение на
    пускането не променя цената на входа."""
    os.makedirs(DATA, exist_ok=True)
    if "news" not in STRATEGIES:
        fx = eurusd()
        extra = {}
        for key, mod in EXTRA:
            if key not in STRATEGIES:
                continue
            try:
                m = __import__(mod)
                extra[key] = m.run_step(CFG, fx) if key == "ro" else m.run_step(CFG, None, fx)
            except Exception as e:
                print(mod, "грешка", e)
        px = next((v.get("px") or v["bars"][-1][4] for v in extra.values() if v and v.get("bars")), None)
        write_dashboard(cfg, [], None, None, None, px, out, extra=extra)
        print(f"злато {px} | стратегии: {', '.join(extra)} | dashboard: {out or DASHBOARD}")
        return
    first = not os.path.exists(PAPER_STATE)
    st = load_state()
    new = fetch_news(verbose=True)
    now = int(time.time())
    fx = eurusd()
    m5 = fetch_prices("1mo", "5m")
    px = m5[-1]["c"] if m5 else last_price()
    starts = [b["t"] for b in m5]
    fresh = [n for n in new if now - n["published"] <= 90 * 60 + CFG["entry_delay_min"] * 60] if not first else []
    bars = fetch_prices("3mo", "60m")
    ind = indicators(bars)
    hstarts = [b["t"] for b in bars]

    def close_done(positions):
        keep = []
        for p in positions:
            if "dist" not in p:                       # позиция от стария формат
                p["dist"] = abs(p["entry"] - p["sl"])
                p["sl0"] = p["sl"]
            ex, cur_sl, on = simulate(p, m5, cfg, now)
            if not ex:
                p["sl"], p["trail_on"] = round(cur_sl, 2), on
                keep.append(p)
                continue
            side = 1 if p["side"] == "BUY" else -1
            n = {"published": p["news_t"], "title": p["title"], "url": p["url"], "source": p["source"]}
            t = make_trade(n, p["score"], [p["why"]] if p["why"] else [], side, p["entry_t"], p["entry"],
                           ex[0], ex[1], ex[2], p["oz"], cfg, fx, p.get("ind", ""))
            st["balance"] = round(st["balance"] + t["pnl"], 2)
            log_trade(t)
            print(f"ЗАТВОРЕНА {p['side']} @ {ex[1]:.2f} ({ex[2]}) EUR {t['pnl']:+.2f}")
        return keep

    st["positions"] = close_done(st["positions"])
    # Live сигнали: всеки сигнал се записва в st["signals"] със статус
    #   pending (чака entry_delay_min мин) -> entered / filtered / skipped
    log = st.setdefault("signals", [])
    by_id = {x["id"]: x for x in log}

    def sig_entry(n, sc):
        e = by_id.get(n["id"])
        if not e:
            e = {"id": n["id"], "news_t": n["published"], "title": n["title"], "url": n.get("url", ""),
                 "source": n.get("source", ""), "score": sc, "side": "BUY" if sc > 0 else "SELL",
                 "due": n["published"] + cfg["entry_delay_min"] * 60, "status": "pending", "note": "", "seen_t": now}
            log.append(e)
            by_id[n["id"]] = e
        return e

    pend = st.setdefault("pending", [])
    known_ids = {x["id"] for x in pend}
    for n in pend:                                   # чакащи от по-стари версии -> в лога
        sig_entry(n, score_headline(n["title"])[0])
    for n, sc, why in signals_from(fresh, cfg):
        if n["id"] in known_ids or n["id"] in by_id:
            continue
        e = sig_entry(n, sc)
        v = ind_snapshot(ind, bisect.bisect_right(hstarts, n["published"]))
        ok, note = confirm(1 if sc > 0 else -1, v, cfg)
        e["note"] = note
        if not ok:                                   # RSI се знае още сега -> отхвърля веднага
            e["status"] = "filtered"
            print(f"сигнал {sc:+.1f} ОТХВЪРЛЕН от RSI ({note}): {n['title'][:60]}")
            continue
        pend.append({"id": n["id"], "published": n["published"], "title": n["title"],
                     "url": n.get("url", ""), "source": n.get("source", "")})
        print(f"сигнал {sc:+.1f}, влиза след {cfg['entry_delay_min']} мин: {n['title'][:60]}")
    ready, still = [], []
    for n in pend:
        due = n["published"] + cfg["entry_delay_min"] * 60
        j = bisect.bisect_right(starts, due)
        if j < len(m5):
            ready.append((n, m5[j]["t"], m5[j]["o"]))
        elif now >= due + 15 * 60:
            ready.append((n, now, px))
        elif now < due + 3 * 3600:
            still.append(n)
        else:
            sig_entry(n, score_headline(n["title"])[0]).update(status="skipped", note="няма цена (пазарът е затворен)")
    st["pending"] = still
    for n, entry_t, entry in ready:
        s, why = score_headline(n["title"])
        if abs(s) < cfg["threshold"]:
            continue
        e = sig_entry(n, s)
        side = 1 if s > 0 else -1
        v = ind_snapshot(ind, bisect.bisect_right(hstarts, n["published"]))
        ok, note = confirm(side, v, cfg)
        if not ok:
            e.update(status="filtered", note=note)
            print(f"филтрирана от индикаторите ({note}): {n['title'][:60]}")
            continue
        if len(st["positions"]) >= cfg["max_open"]:
            e.update(status="skipped", note=f"вече има {cfg['max_open']} отворени позиции")
            print(f"пропусната (вече {cfg['max_open']} позиции): {n['title'][:60]}")
            continue
        p = open_position(n, s, why, side, entry_t, entry, v, note, cfg, fx)
        st["positions"].append(p)
        e.update(status="entered", note=note, entry=p["entry"], entry_t=entry_t, sl=p["sl"], oz=p["oz"])
        print(f"ОТВОРЕНА {p['side']} {p['oz']} oz @ {entry:.2f} <- {n['title'][:60]}")
    st["signals"] = sorted(log, key=lambda x: x["news_t"])[-60:]
    st["positions"] = close_done(st["positions"])      # новите може вече да са ударили стоп/тейк
    for p in st["positions"]:
        side = 1 if p["side"] == "BUY" else -1
        p["float"] = round(((px - p["entry"]) * side * p["oz"] - cfg["cost_per_oz"] * p["oz"]) / fx, 2)
    save_state(st)
    bt = run_backtest(cfg, bars, fx, quiet=True, m5=m5)
    wsb_data = None
    try:                                              # втора демо стратегия: Wick Sequence Breakout (1ч)
        import wsb
        wsb_data = wsb.run_step(CFG, px, fx)
    except Exception as e:
        print("WSB: грешка", e)
    sb_data = None
    try:                                              # трета демо стратегия: ICT Silver Bullet (5 мин)
        import silver_bullet
        sb_data = silver_bullet.run_step(CFG, px, fx)
    except Exception as e:
        print("Silver Bullet: грешка", e)
    extra = {}
    for key, mod in EXTRA:
        try:                                          # Million Moves (1ч), скалпинг на отварянето, тренд портфейл
            m = __import__(mod)
            extra[key] = m.run_step(CFG, fx) if key == "ro" else m.run_step(CFG, px, fx)
        except Exception as e:
            print(mod, "грешка", e)
    write_dashboard(cfg, bars, bt, st, load_paper_trades(), px, out, wsb=wsb_data, sb=sb_data, extra=extra)
    print(f"злато {px:.2f} | позиции {len(st['positions'])} | баланс EUR {st['balance']:,.2f} | dashboard: {out}")


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description="Gold News Bot - DEMO")
    ap.add_argument("cmd", choices=["fetch", "score", "backtest", "paper", "dashboard", "optimize", "step", "compare"])
    ap.add_argument("--out", help="къде да запише dashboard-а (за step)")
    ap.add_argument("--risk", type=float, help="€ риск на сделка (по подразбиране 100)")
    ap.add_argument("--threshold", type=float)
    ap.add_argument("--hold", type=int, help="часове държане")
    ap.add_argument("--stop", type=float, help="стоп в %%")
    ap.add_argument("--take", type=float, help="тейк в %%")
    ap.add_argument("--max-open", type=int, help="макс. позиции едновременно")
    ap.add_argument("--contrarian", action="store_true", help="търгувай обратно на новината (по подразбиране)")
    ap.add_argument("--follow", action="store_true", help="търгувай ПО посоката на новината")
    ap.add_argument("--filters", help="индикатори, напр. rsi,trend,bb,rsi_mr")
    ap.add_argument("--atr-stops", action="store_true", help="стоп/тейк от ATR")
    ap.add_argument("--no-trail", action="store_true", help="фиксиран тейк вместо трейлинг")
    ap.add_argument("--trail", help="старт,разстояние в R, напр. 1,1")
    ap.add_argument("--delay", type=int, help="минути изчакване след новината")
    ap.add_argument("--every", type=int, default=60, help="секунди между проверките (paper)")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    CFG["contrarian"] = False if a.follow else True
    if a.filters:
        CFG["filters"] = [f.strip() for f in a.filters.split(",") if f.strip()]
    if a.atr_stops:
        CFG["atr_stops"] = True
    if a.no_trail:
        CFG["trail"] = False
    if a.trail:
        CFG["trail_start_r"], CFG["trail_dist_r"] = [float(x) for x in a.trail.split(",")]
    if a.delay is not None:
        CFG["entry_delay_min"] = a.delay
    for k, v in (("risk_eur", a.risk), ("threshold", a.threshold), ("hold_hours", a.hold),
                 ("stop_pct", a.stop), ("take_pct", a.take), ("max_open", a.max_open)):
        if v is not None:
            CFG[k] = v
    cfg = dict(CFG)

    if a.cmd == "fetch":
        fetch_news()
    elif a.cmd == "score":
        fetch_news()
        for n in sorted(load_news().values(), key=lambda r: r["published"])[-40:]:
            s, why = score_headline(n["title"])
            print(f"{ts(n['published'])} {s:+5.1f}  {n['title'][:85]}")
    elif a.cmd == "backtest":
        fetch_news()
        run_backtest(cfg)
    elif a.cmd == "dashboard":
        fetch_news()
        bars = fetch_prices("3mo", "60m")
        bt = run_backtest(cfg, bars)
        st = load_state() if os.path.exists(PAPER_STATE) else None
        write_dashboard(cfg, bars, bt, st, load_paper_trades() if st else None)
        print(f"\nDashboard: {DASHBOARD}")
        if not a.no_browser:
            webbrowser.open("file:///" + DASHBOARD.replace("\\", "/"))
    elif a.cmd == "optimize":
        fetch_news()
        bars, fx = fetch_prices("3mo", "60m"), eurusd()
        print("ВНИМАНИЕ: нагласяне върху малко данни = overfitting\nhold thr  сделки/ден  win%      P&L €")
        for hold in (1, 2, 4, 8):
            for thr in (1.0, 1.5, 2.0, 3.0):
                r = run_backtest(dict(cfg, hold_hours=hold, threshold=thr), bars, fx, quiet=True)
                s = stats(r["trades"], cfg["start_balance"])
                print(f"{hold:>4} {thr:>3} {s['n']:>6} {s['per_day']:>5} {s['winrate']:>6} {s['pnl']:>+10.2f}")
    elif a.cmd == "compare":
        fetch_news()
        bars, fx, m5 = fetch_prices("3mo", "60m"), eurusd(), fetch_prices("1mo", "5m")
        print(f"Сравнение (5-мин бари, риск €{cfg['risk_eur']:.0f}, стоп {cfg['stop_min_pct']}-{cfg['stop_max_pct']}%, "
              f"режим {'обратно' if cfg['contrarian'] else 'по новината'}, филтри {'+'.join(cfg['filters']) or '-'})")
        print(f"{'изход':34} {'сделки':>6} {'win%':>5} {'P&L €':>8} {'просадка':>9} {'PF':>5} {'ср.печалба':>10} {'ср.загуба':>9}")
        variants = [("фиксиран тейк 1.5R", dict(trail=False))]
        for st_r in (0.5, 1.0):
            for d_r in (0.3, 0.5, 1.0):
                variants.append((f"трейлинг старт {st_r}R, следва {d_r}R", dict(trail=True, trail_start_r=st_r, trail_dist_r=d_r)))
        for name, over in variants:
            r = run_backtest(dict(cfg, **over), bars, fx, quiet=True, m5=m5)
            t = r["trades"]
            st_ = stats(t, cfg["start_balance"])
            w = [x["pnl"] for x in t if x["pnl"] > 0]
            l = [x["pnl"] for x in t if x["pnl"] <= 0]
            print(f"{name:34} {st_['n']:>6} {st_['winrate']:>5} {st_['pnl']:>+8.0f} {st_['dd']:>9.0f} {str(st_['pf']):>5} "
                  f"{(sum(w)/len(w) if w else 0):>10.0f} {(sum(l)/len(l) if l else 0):>9.0f}")
        print("\nИзчакване след новината (с текущите настройки за изход):")
        for d in (0, 15, 30, 45, 60):
            r = run_backtest(dict(cfg, entry_delay_min=d), bars, fx, quiet=True, m5=m5)
            st_ = stats(r["trades"], cfg["start_balance"])
            print(f"  {d:>3} мин: сделки {st_['n']:>3} | win {st_['winrate']:>5}% | P&L €{st_['pnl']:>+7.0f} | просадка €{st_['dd']:>5.0f} | PF {st_['pf']}")
    elif a.cmd == "step":
        run_step(cfg, a.out or os.path.join(BASE, "docs", "index.html"))
    elif a.cmd == "paper":
        try:
            run_paper(cfg, a.every, not a.no_browser)
        except KeyboardInterrupt:
            print("\nСпрян. Състоянието е запазено в data/.")


if __name__ == "__main__":
    main()
