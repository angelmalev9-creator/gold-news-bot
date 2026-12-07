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
  Добави --contrarian, за да търгува ОБРАТНО на новината.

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
    "contrarian": False,     # True = търгува ОБРАТНО на новината
    # индикатори (на часовите бари, само затворени бари преди новината)
    "filters": [],           # "rsi", "rsi_mr", "trend", "bb" - сделката се прави само ако всички потвърждават
    "atr_stops": False,      # True = стоп/тейк от ATR вместо фиксирани %
    "atr_mult": 1.5,         # стоп = atr_mult * ATR(14), тейк = 1.5 * стопа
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
    """(стоп, тейк, разстояние до стопа)."""
    if cfg.get("atr_stops") and v and v.get("atr"):
        dist = cfg["atr_mult"] * v["atr"]
        return entry - side * dist, entry + side * 1.5 * dist, dist
    dist = entry * cfg["stop_pct"] / 100
    return entry - side * dist, entry * (1 + side * cfg["take_pct"] / 100), dist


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


def run_backtest(cfg, bars=None, fx=None, quiet=False):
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

    trades, busy_until = [], []          # busy_until: индекс на изходния бар за всяка отворена позиция
    for n, s, why, i in sigs:
        busy_until = [k for k in busy_until if k >= i]
        if len(busy_until) >= cfg["max_open"]:
            continue
        side = 1 if s > 0 else -1
        entry = bars[i]["o"]
        v = ind_snapshot(ind, i)
        _, note = confirm(side, v, cfg)
        sl, tp, dist = stops_for(cfg, side, entry, v)
        oz = size_oz(cfg, entry, fx, dist)
        # по време, не по брой бари: в петък вечер не държи през уикенда
        last = max(i, bisect.bisect_left(starts, bars[i]["t"] + cfg["hold_hours"] * 3600) - 1)
        exit_px, reason, k = bars[last]["c"], "време", last
        for kk in range(i, last + 1):
            b = bars[kk]
            if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
                exit_px, reason, k = sl, "стоп", kk
                break
            if (b["h"] >= tp) if side > 0 else (b["l"] <= tp):
                exit_px, reason, k = tp, "тейк", kk
                break
        exit_t = bars[k]["t"] + 3600 if reason == "време" else bars[k]["t"] + 1800
        trades.append(make_trade(n, s, why, side, bars[i]["t"], entry, exit_t, exit_px, reason, oz, cfg, fx, note))
        busy_until.append(k)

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
def write_dashboard(cfg, bars, bt, paper_state=None, paper_trades=None, live_px=None, out=None):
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
    if paper_state is not None:
        pt = paper_trades or []
        data["paper"] = {"trades": pt, "stats": stats(pt, cfg["start_balance"]),
                         "open": paper_state.get("positions", []), "balance": paper_state.get("balance"),
                         "started": paper_state.get("started")}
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
            for p in st["positions"]:
                side = 1 if p["side"] == "BUY" else -1
                reason = None
                if (side > 0 and px <= p["sl"]) or (side < 0 and px >= p["sl"]):
                    reason = "стоп"
                elif (side > 0 and px >= p["tp"]) or (side < 0 and px <= p["tp"]):
                    reason = "тейк"
                elif now - p["entry_t"] >= cfg["hold_hours"] * 3600:
                    reason = "време"
                if not reason:
                    keep.append(p)
                    continue
                n = {"published": p["news_t"], "title": p["title"], "url": p["url"], "source": p["source"]}
                t = make_trade(n, p["score"], [p["why"]] if p["why"] else [], side, p["entry_t"], p["entry"],
                               now, px, reason, p["oz"], cfg, fx, p.get("ind", ""))
                st["balance"] = round(st["balance"] + t["pnl"], 2)
                log_trade(t)
                print(f"\n[{ts(now)}] ЗАТВОРЕНА {p['side']} @ {px:.2f} ({reason}) €{t['pnl']:+.2f} "
                      f"| баланс €{st['balance']:,.2f}")
            st["positions"] = keep
            # 2) нови новини -> нови сделки
            for n, s, why in signals_from(new, cfg):
                if len(st["positions"]) >= cfg["max_open"]:
                    print(f"\n[{ts(n['published'])}] сигнал {s:+.1f}, но вече има {cfg['max_open']} позиции: {n['title'][:60]}")
                    continue
                side = 1 if s > 0 else -1
                v = ind_snapshot(indicators(bars), len(bars))
                ok, note = confirm(side, v, cfg)
                if not ok:
                    print(f"\n[{ts(now)}] филтрирана ({note}): {n['title'][:60]}")
                    continue
                sl, tp, dist = stops_for(cfg, side, px, v)
                oz = size_oz(cfg, px, fx, dist)
                p = {"side": "BUY" if side > 0 else "SELL", "entry": px, "entry_t": now, "oz": oz, "ind": note,
                     "sl": round(sl, 2), "tp": round(tp, 2),
                     "news_t": n["published"], "title": n["title"], "url": n.get("url", ""),
                     "source": n.get("source", ""), "score": s, "why": ", ".join(why)}
                st["positions"].append(p)
                print(f"\n[{ts(now)}] ОТВОРЕНА {p['side']} {oz} oz @ {px:.2f} SL {p['sl']} TP {p['tp']} "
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
def scan_exit(p, m5, cfg, now):
    """Търси изход по 5-минутните бари след входа. Връща (t, цена, причина) или None."""
    side = 1 if p["side"] == "BUY" else -1
    limit = p["entry_t"] + cfg["hold_hours"] * 3600
    for b in m5:
        if b["t"] < p["entry_t"]:
            continue
        if b["t"] >= limit:
            return b["t"], b["o"], "време"
        if (b["l"] <= p["sl"]) if side > 0 else (b["h"] >= p["sl"]):
            return b["t"] + 300, p["sl"], "стоп"
        if (b["h"] >= p["tp"]) if side > 0 else (b["l"] <= p["tp"]):
            return b["t"] + 300, p["tp"], "тейк"
    if now >= limit and m5:
        return now, m5[-1]["c"], "време"
    return None


def run_step(cfg, out):
    """Една проверка: нови новини -> сделки, изходи по 5-мин бари, обновен dashboard.
    Входът е на отварянето на първия 5-мин бар след новината, затова закъснение на
    пускането не променя цената на входа."""
    os.makedirs(DATA, exist_ok=True)
    first = not os.path.exists(PAPER_STATE)
    st = load_state()
    new = fetch_news(verbose=True)
    now = int(time.time())
    fx = eurusd()
    m5 = fetch_prices("5d", "5m")
    px = m5[-1]["c"] if m5 else last_price()
    starts = [b["t"] for b in m5]
    fresh = [n for n in new if now - n["published"] <= 90 * 60] if not first else []
    bars = fetch_prices("3mo", "60m")
    ind = indicators(bars)
    hstarts = [b["t"] for b in bars]

    def close_done(positions):
        keep = []
        for p in positions:
            ex = scan_exit(p, m5, cfg, now)
            if not ex:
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
    for n, s, why in signals_from(fresh, cfg):
        if len(st["positions"]) >= cfg["max_open"]:
            print(f"пропусната (вече {cfg['max_open']} позиции): {n['title'][:60]}")
            continue
        side = 1 if s > 0 else -1
        v = ind_snapshot(ind, bisect.bisect_right(hstarts, n["published"]))
        ok, note = confirm(side, v, cfg)
        if not ok:
            print(f"филтрирана от индикаторите ({note}): {n['title'][:60]}")
            continue
        i = bisect.bisect_right(starts, n["published"])
        entry_t, entry = (m5[i]["t"], m5[i]["o"]) if i < len(m5) else (now, px)
        sl, tp, dist = stops_for(cfg, side, entry, v)
        p = {"side": "BUY" if side > 0 else "SELL", "entry": round(entry, 2), "entry_t": entry_t,
             "oz": size_oz(cfg, entry, fx, dist), "ind": note,
             "sl": round(sl, 2), "tp": round(tp, 2),
             "news_t": n["published"], "title": n["title"], "url": n.get("url", ""),
             "source": n.get("source", ""), "score": s, "why": ", ".join(why)}
        st["positions"].append(p)
        print(f"ОТВОРЕНА {p['side']} {p['oz']} oz @ {entry:.2f} <- {n['title'][:60]}")
    st["positions"] = close_done(st["positions"])      # новите може вече да са ударили стоп/тейк
    for p in st["positions"]:
        side = 1 if p["side"] == "BUY" else -1
        p["float"] = round(((px - p["entry"]) * side * p["oz"] - cfg["cost_per_oz"] * p["oz"]) / fx, 2)
    save_state(st)
    bt = run_backtest(cfg, bars, fx, quiet=True)
    write_dashboard(cfg, bars, bt, st, load_paper_trades(), px, out)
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
    ap.add_argument("--contrarian", action="store_true", help="търгувай обратно на новината")
    ap.add_argument("--filters", help="индикатори, напр. rsi,trend,bb,rsi_mr")
    ap.add_argument("--atr-stops", action="store_true", help="стоп/тейк от ATR")
    ap.add_argument("--every", type=int, default=60, help="секунди между проверките (paper)")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    CFG["contrarian"] = a.contrarian
    if a.filters:
        CFG["filters"] = [f.strip() for f in a.filters.split(",") if f.strip()]
    if a.atr_stops:
        CFG["atr_stops"] = True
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
        bars, fx = fetch_prices("3mo", "60m"), eurusd()
        print("Сравнение на индикаторите (риск €%.0f/сделка, праг %s)" % (cfg["risk_eur"], cfg["threshold"]))
        print(f"{'режим':9} {'филтри':16} {'стопове':8} {'сделки':>6} {'/ден':>5} {'win%':>5} {'P&L €':>9} {'просадка':>9} {'PF':>5}")
        for contra in (False, True):
            CFG["contrarian"] = contra
            for flt in ([], ["rsi"], ["rsi_mr"], ["trend"], ["bb"], ["rsi", "bb"], ["rsi", "trend"]):
                for atr_st in (False, True):
                    c = dict(cfg, contrarian=contra, filters=flt, atr_stops=atr_st)
                    r = run_backtest(c, bars, fx, quiet=True)
                    s = stats(r["trades"], cfg["start_balance"])
                    print(f"{'обратно' if contra else 'по нов.':9} {'+'.join(flt) or '-':16} {'ATR' if atr_st else '%':8} "
                          f"{s['n']:>6} {s['per_day']:>5} {s['winrate']:>5} {s['pnl']:>+9.0f} {s['dd']:>9.0f} {str(s['pf']):>5}")
    elif a.cmd == "step":
        run_step(cfg, a.out or os.path.join(BASE, "docs", "index.html"))
    elif a.cmd == "paper":
        try:
            run_paper(cfg, a.every, not a.no_browser)
        except KeyboardInterrupt:
            print("\nСпрян. Състоянието е запазено в data/.")


if __name__ == "__main__":
    main()
