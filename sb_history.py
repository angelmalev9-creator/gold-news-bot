#!/usr/bin/env python3
"""Дълъг бектест на ICT Silver Bullet: 1-мин свещи XAUUSD от Dukascopy (публичен архив),
събрани в 5-мин бари. Пуска се в GitHub Actions (sb.yml). Пише data/sb_history.json."""
import json
import lzma
import os
import struct
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import gold_bot as gb
import silver_bullet as sb

URL = "https://datafeed.dukascopy.com/datafeed/XAUUSD/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
CACHE = os.path.join(gb.DATA, "duka_xau_5m.json")


DEADLINE = [None]


def day_5m(d):
    if DEADLINE[0] and time.time() > DEADLINE[0]:
        return None
    url = URL.format(y=d.year, m=d.month - 1, d=d.day)
    for a in range(7):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15).read()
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
    t0 = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    out = {}
    for i in range(len(r) // 24):
        s, o, c, l, h, v = struct.unpack(">5if", r[i * 24:i * 24 + 24])
        if v <= 0:
            continue
        t = t0 + s
        k = t - t % 300
        o, c, l, h = o / 1000, c / 1000, l / 1000, h / 1000
        b = out.get(k)
        if b is None:
            out[k] = {"t": k, "o": o, "h": h, "l": l, "c": c}
        else:
            b["h"], b["l"], b["c"] = max(b["h"], h), min(b["l"], l), c
    return [out[k] for k in sorted(out)]


def fetch(days):
    today = datetime.now(timezone.utc).date()
    ds = [today - timedelta(days=i) for i in range(1, days + 1)]
    ds = [d for d in ds if d.weekday() < 5]                       # събота/неделя: няма setup
    bars, miss = [], 0
    with ThreadPoolExecutor(3) as ex:
        for d, res in zip(ds, ex.map(day_5m, ds)):
            if res is None:
                miss += 1
            else:
                bars += res
    bars.sort(key=lambda b: b["t"])
    print(f"Dukascopy: {len(ds)} дни, {len(bars)} 5-мин бари, неуспешни {miss}")
    return bars


VARIANTS = {"video": ("10-11 NY (както във видеото)", ("08:30", "10:00"), ("10:00", "11:00")),
            "london": ("3-4 сутринта NY", ("00:00", "03:00"), ("03:00", "04:00")),
            "pm": ("14-15 NY", ("11:00", "14:00"), ("14:00", "15:00"))}


def chunk(a, b, out):
    """Сделките за дните между a и b дни назад (за паралелен бектест в GitHub matrix)."""
    DEADLINE[0] = time.time() + 40 * 60                 # след 40 мин спира и смята с каквото има
    fx = gb.eurusd()
    today = datetime.now(timezone.utc).date()
    ds = [today - timedelta(days=i) for i in range(a, b)]
    ds = [d for d in ds if d.weekday() < 5]
    bars, miss, ok_days = [], 0, []
    with ThreadPoolExecutor(3) as ex:
        for k, res in enumerate(ex.map(day_5m, ds)):
            if res is None:
                miss += 1
            else:
                bars += res
                ok_days.append(str(ds[k]))
            if k % 50 == 0:
                print(f"{k}/{len(ds)} дни", flush=True)
    bars.sort(key=lambda x: x["t"])
    print(f"дни {len(ds)}, бари {len(bars)}, неуспешни {miss}")
    res = {"days": len(ds), "miss": miss, "from": bars[0]["t"] if bars else None, "to": bars[-1]["t"] if bars else None, "trades": {}, "ok_days": ok_days}
    for key, (name, ref, win) in VARIANTS.items():
        for entry in ("mid", "edge"):
            res["trades"][f"{key}_{entry}"] = sb.backtest(bars, fx, dict(sb.P, ref=ref, window=win, entry=entry))
    with open(out, "w") as f:
        json.dump(res, f)


def merge(files):
    now = int(time.time())
    parts = [json.load(open(f)) for f in files]
    trades = {}
    for p in parts:
        for k, v in p["trades"].items():
            trades.setdefault(k, {}).update({t["entry_t"]: t for t in v})   # без дубли от няколко пускания
    trades = {k: list(v.values()) for k, v in trades.items()}
    rep = {"generated": now, "from": min(p["from"] for p in parts if p["from"]), "to": max(p["to"] for p in parts if p["to"]),
           "days_ok": len({d for p in parts for d in p.get("ok_days", [])}),
           "source": "Dukascopy XAUUSD 1m -> 5m", "variants": {}}
    for key, (name, ref, win) in VARIANTS.items():
        for entry in ("mid", "edge"):
            tr = sorted(trades[f"{key}_{entry}"], key=lambda t: t["entry_t"])
            per = {}
            for pname, days in (("1 месец", 30), ("3 месеца", 91), ("1 година", 365), ("3 години", 1095), ("5 години", 1826)):
                tt = [t for t in tr if t["entry_t"] >= now - days * 86400]
                s = gb.stats(tt, gb.CFG["start_balance"])
                s["per_month"] = round(len(tt) / (days / 30.4), 1)
                per[pname] = s
                print(f"{name:30} {entry:5} {pname:10} {s['n']:>4} {s['winrate']:>5} {s['pnl']:>+8.0f} {s['dd']:>8.0f} {str(s['pf']):>5}")
            yrs = {}
            for t in tr:
                y = gb.ts(t["entry_t"])[:4]
                yrs.setdefault(y, []).append(t)
            rep["variants"][f"{key}_{entry}"] = {"name": name, "entry": entry, "periods": per,
                                                 "years": {y: gb.stats(v, gb.CFG["start_balance"]) for y, v in sorted(yrs.items())},
                                                 "trades": tr[-150:] if key == "video" else []}
    with open(os.path.join(gb.DATA, "sb_history.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)
    print("свалени дни общо:", rep["days_ok"])


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "chunk":
        return chunk(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
    if len(sys.argv) > 1 and sys.argv[1] == "merge":
        return merge(sys.argv[2:])
    years = float(sys.argv[1]) if len(sys.argv) > 1 else 5
    fx = gb.eurusd()
    t0 = time.time()
    probe = day_5m(datetime.now(timezone.utc).date() - timedelta(days=3 if datetime.now(timezone.utc).weekday() == 0 else 1))
    print(f"проба Dukascopy: {'OK' if probe is not None else 'НЕДОСТЪПЕН'} за {time.time() - t0:.1f} с, {len(probe or [])} бара")
    if probe is None:
        sys.exit("Dukascopy не отговаря")
    bars = fetch(int(years * 365))
    if not bars:
        sys.exit("няма данни")
    now = int(time.time())
    variants = {"video": ("10-11 NY (както във видеото)", ("08:30", "10:00"), ("10:00", "11:00")),
                "london": ("3-4 сутринта NY", ("00:00", "03:00"), ("03:00", "04:00")),
                "pm": ("14-15 NY", ("11:00", "14:00"), ("14:00", "15:00"))}
    rep = {"generated": now, "from": bars[0]["t"], "to": bars[-1]["t"], "source": "Dukascopy XAUUSD 1m -> 5m", "variants": {}}
    print(f"{'вариант':30} {'вход':5} {'период':10} {'сд.':>4} {'win%':>5} {'P&L €':>8} {'просадка':>8} {'PF':>5}")
    for key, (name, ref, win) in variants.items():
        for entry in ("mid", "edge"):
            q = dict(sb.P, ref=ref, window=win, entry=entry)
            tr = sb.backtest(bars, fx, q)
            per = {}
            for pname, days in (("1 месец", 30), ("3 месеца", 91), ("1 година", 365), ("3 години", 1095), ("5 години", 1826)):
                tt = [t for t in tr if t["entry_t"] >= now - days * 86400]
                s = gb.stats(tt, gb.CFG["start_balance"])
                s["per_month"] = round(len(tt) / (days / 30.4), 1)
                per[pname] = s
                print(f"{name:30} {entry:5} {pname:10} {s['n']:>4} {s['winrate']:>5} {s['pnl']:>+8.0f} {s['dd']:>8.0f} {str(s['pf']):>5}")
            rep["variants"][f"{key}_{entry}"] = {"name": name, "entry": entry, "periods": per,
                                                 "trades": tr[-150:] if key == "video" else []}
    with open(os.path.join(gb.DATA, "sb_history.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
