#!/usr/bin/env python3
"""
Бектест по периоди (седмица, месец, 3 месеца, 1, 3 и 5 години) - ДНЕВНА версия на стратегията.

Защо дневна: TradingView пази новини само ~1 седмица. По-старите заглавия идват от Google News
(предимно Reuters и др.), а там има само ДАТА, без час. Затова:
  - новините от ден D се сумират в една оценка (същите правила за думи като в gold_bot.py);
  - вход на ОТВАРЯНЕТО на следващия търговски ден (без поглед в бъдещето);
  - RSI(14) филтър и ATR(14) по дневни бари до затварянето на ден D;
  - стоп 1.5 x ATR, ограничен между 0.5% и 1%; трейлинг тейк (старт 1R, следва 0.5R);
  - изход на затварянето на деня на входа, а ако трейлингът е тръгнал - до 3 дни;
  - риск €100 на сделка, $0.40/oz разходи.

Команди:
  python history.py fetch --years 5     # сваля заглавията (продължава, ако е прекъснато)
  python history.py report              # бектест по периоди -> data/history_report.json + таблица
"""
import argparse
import bisect
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import gold_bot as gb

HIST_NEWS = os.path.join(gb.DATA, "history_news.jsonl")
HIST_DONE = os.path.join(gb.DATA, "history_windows.json")
REPORT = os.path.join(gb.DATA, "history_report.json")
GN_URL = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
GN_QUERY = '"gold prices" OR "gold price" OR "gold falls" OR "gold rises" OR "gold futures" OR "spot gold" OR bullion'

DAILY = {
    "threshold": 2.0,        # минимален |сбор от оценките за деня|
    "rsi_buy_max": 45, "rsi_sell_min": 55,
    "atr_mult": 1.5, "stop_min_pct": 0.5, "stop_max_pct": 1.0,
    "trail_start_r": 1.0, "trail_dist_r": 0.5, "trail_max_days": 3,
}

PERIODS = [("Миналата седмица", 7), ("Миналия месец", 30), ("Последните 3 месеца", 91),
           ("Последната 1 година", 365), ("Последните 3 години", 3 * 365), ("Последните 5 години", 5 * 365)]


# ------------------------------------------------------------- новини
def norm(t):
    return re.sub(r"\W+", " ", t.lower()).strip()[:80]


def load_hist():
    out = {}
    if os.path.exists(HIST_NEWS):
        with open(HIST_NEWS, encoding="utf-8-sig") as f:
            for line in f:
                if line.strip():
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue                       # недописан ред (напр. при прекъсване)
                    out[norm(r["title"])] = r
    return out


def fetch(years):
    os.makedirs(gb.DATA, exist_ok=True)
    done = set(json.load(open(HIST_DONE, encoding="utf-8"))) if os.path.exists(HIST_DONE) else set()
    known = load_hist()
    end = date.today()
    d = end - timedelta(days=int(years * 365.25) + 3)
    windows = []
    while d < end:
        windows.append(d)
        d += timedelta(days=2)
    todo = [w for w in windows if w.isoformat() not in done or w >= end - timedelta(days=4)]
    print(f"Прозорци по 2 дни: {len(windows)}, остават {len(todo)}. Вече има {len(known)} заглавия.")
    fails = 0
    for k, w in enumerate(todo):
        q = f"{GN_QUERY} after:{w.isoformat()} before:{(w + timedelta(days=2)).isoformat()}"
        url = GN_URL.format(q=urllib.parse.quote(q))
        try:
            req = urllib.request.Request(url, headers=gb.UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                root = ET.fromstring(r.read())
            fails = 0
        except Exception as e:
            fails += 1
            wait = min(300, 20 * fails)
            print(f"[!] {w}: {e} - чакам {wait} сек")
            time.sleep(wait)
            continue
        new = []
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            src = (it.findtext("source") or "").strip()
            if src and title.endswith(" - " + src):
                title = title[: -len(src) - 3]
            try:
                pub = parsedate_to_datetime(it.findtext("pubDate"))
            except Exception:
                continue
            dd = pub.astimezone(timezone.utc).date()
            if not (w <= dd < w + timedelta(days=2)):
                continue                       # Google понякога връща неща извън прозореца
            key = norm(title)
            if key in known:
                continue
            rec = {"date": dd.isoformat(), "title": title, "source": src}
            known[key] = rec
            new.append(rec)
        if new:
            with open(HIST_NEWS, "a", encoding="utf-8") as f:
                for rec in new:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        done.add(w.isoformat())
        if k % 20 == 0 or k == len(todo) - 1:
            with open(HIST_DONE, "w", encoding="utf-8") as f:
                json.dump(sorted(done), f)
            print(f"{k + 1}/{len(todo)}  {w}  +{len(new)}  общо {len(known)}")
        time.sleep(1.2)
    with open(HIST_DONE, "w", encoding="utf-8") as f:
        json.dump(sorted(done), f)
    print(f"Готово. Заглавия: {len(known)}")


# ------------------------------------------------------------- цени
def daily_bars():
    d = gb.http_json(gb.YF_URL.format(sym="GC=F", rng="10y", iv="1d"))["chart"]["result"][0]
    off = d["meta"].get("gmtoffset", 0)
    q = d["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(d["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        bars.append({"t": t, "d": datetime.fromtimestamp(t + off, tz=timezone.utc).date().isoformat(),
                     "o": o, "h": h, "l": l, "c": c})
    return bars


def eurusd_daily():
    try:
        d = gb.http_json(gb.YF_URL.format(sym="EURUSD=X", rng="10y", iv="1d"))["chart"]["result"][0]
        out = {}
        for t, c in zip(d["timestamp"], d["indicators"]["quote"][0]["close"]):
            if c:
                out[datetime.fromtimestamp(t, tz=timezone.utc).date().isoformat()] = c
        return out
    except Exception:
        return {}


# ------------------------------------------------------------- бектест
def day_scores(news):
    """{дата: (сбор, най-силното заглавие, брой)} - всяко заглавие се брои веднъж."""
    by = {}
    for r in news:
        s, _ = gb.score_headline(r["title"])
        if s == 0:
            continue
        tot, best, n = by.get(r["date"], (0.0, None, 0))
        if best is None or abs(s) > abs(best[0]):
            best = (s, r["title"], r.get("source", ""))
        by[r["date"]] = (tot + s, best, n + 1)
    return by


def backtest(bars, scores, fx_by_day, start_day, cfg=DAILY, follow=False):
    ind = gb.indicators(bars)
    days = [b["d"] for b in bars]
    trades, busy_until = [], -1
    for d in sorted(scores):
        if d < start_day:
            continue
        tot, best, cnt = scores[d]
        if follow:
            tot = -tot                                 # оценките вече са "обратни" (contrarian)
        if abs(tot) < cfg["threshold"]:
            continue
        i = bisect.bisect_right(days, d)               # първият търговски ден СЛЕД новините
        if i >= len(bars) or i <= busy_until:
            continue
        side = 1 if tot > 0 else -1
        j = i - 1                                      # индикатори до затварянето на ден D
        rsi, atr = ind["rsi"][j], ind["atr"][j]
        if rsi is None or atr is None:
            continue
        if (side > 0 and rsi >= cfg["rsi_buy_max"]) or (side < 0 and rsi <= cfg["rsi_sell_min"]):
            continue
        b0 = bars[i]
        entry = b0["o"]
        dist = min(max(cfg["atr_mult"] * atr, entry * cfg["stop_min_pct"] / 100), entry * cfg["stop_max_pct"] / 100)
        sl = entry - side * dist
        peak, active = entry, False
        exit_px, reason, k = None, None, i
        for k in range(i, min(i + cfg["trail_max_days"], len(bars))):
            b = bars[k]
            if k > i and not active:
                exit_px, reason, k = bars[k - 1]["c"], "време", k - 1
                break
            o = b["o"] if k > i else entry
            if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
                exit_px = min(sl, o) if side > 0 else max(sl, o)
                reason = "трейлинг" if active else "стоп"
                break
            peak = max(peak, b["h"]) if side > 0 else min(peak, b["l"])
            if (peak - entry) * side >= cfg["trail_start_r"] * dist:
                active = True
                new_sl = peak - side * cfg["trail_dist_r"] * dist
                sl = max(sl, new_sl) if side > 0 else min(sl, new_sl)
        if exit_px is None:
            exit_px, reason = bars[k]["c"], "трейлинг/време" if active else "време"
        fx = fx_by_day.get(b0["d"]) or 1.10
        oz = gb.CFG["risk_eur"] * fx / (dist + gb.CFG["cost_per_oz"])
        pnl = ((exit_px - entry) * side * oz - gb.CFG["cost_per_oz"] * oz) / fx
        trades.append({"news_day": d, "entry_day": b0["d"], "exit_day": bars[k]["d"], "side": "BUY" if side > 0 else "SELL",
                       "score": round(tot, 1), "news": cnt, "title": best[1], "source": best[2],
                       "entry": round(entry, 2), "exit": round(exit_px, 2), "reason": reason,
                       "oz": round(oz, 2), "rsi": round(rsi), "pnl": round(pnl, 2), "exit_t": bars[k]["t"],
                       "entry_t": b0["t"]})
        busy_until = k
    return trades


def summarize(trades, days):
    s = gb.stats(trades, gb.CFG["start_balance"])
    s["per_month"] = round(len(trades) / max(days / 30.4, 0.25), 1)
    return s


def report():
    news = list(load_hist().values())
    # заглавията от TradingView (с точен час) също влизат в дневната версия
    for r in gb.load_news().values():
        news.append({"date": datetime.fromtimestamp(r["published"], tz=timezone.utc).date().isoformat(),
                     "title": r["title"], "source": r.get("source", "")})
    seen, uniq = set(), []
    for r in news:
        k = norm(r["title"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    scores = day_scores(uniq)
    bars = daily_bars()
    fx = eurusd_daily()
    today = date.today()
    oldest_news = min((r["date"] for r in uniq), default=today.isoformat())
    rows = []
    print(f"Заглавия: {len(uniq)} | дни със сигнал: {len(scores)} | най-старо: {oldest_news}")
    print(f"{'период':22} {'новини':>7} {'сделки':>6} {'/мес':>5} {'win%':>5} {'P&L €':>9} {'просадка':>9} {'PF':>5} | {'по новината P&L':>15} | {'злато':>7}")
    for name, days in PERIODS:
        start = (today - timedelta(days=days)).isoformat()
        t_con = backtest(bars, scores, fx, start)
        t_fol = backtest(bars, scores, fx, start, follow=True)
        s_con, s_fol = summarize(t_con, days), summarize(t_fol, days)
        n_news = sum(1 for r in uniq if r["date"] >= start)
        pb = [b for b in bars if b["d"] >= start]
        gold = round(100 * (pb[-1]["c"] / pb[0]["o"] - 1), 1) if pb else 0
        rows.append({"name": name, "days": days, "start": start, "news": n_news, "contrarian": s_con, "follow": s_fol,
                     "gold_pct": gold, "trades": t_con[-300:]})
        print(f"{name:22} {n_news:>7} {s_con['n']:>6} {s_con['per_month']:>5} {s_con['winrate']:>5} {s_con['pnl']:>+9.0f} "
              f"{s_con['dd']:>9.0f} {str(s_con['pf']):>5} | {s_fol['pnl']:>+15.0f} | {gold:>+6.1f}%")
    out = {"generated": int(time.time()), "oldest_news": oldest_news, "cfg": DAILY, "rows": rows}
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print(f"\nЗаписано: {REPORT}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "report"])
    ap.add_argument("--years", type=float, default=5)
    a = ap.parse_args()
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if a.cmd == "fetch":
        fetch(a.years)
    else:
        report()


if __name__ == "__main__":
    main()
