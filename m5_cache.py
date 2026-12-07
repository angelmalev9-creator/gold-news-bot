#!/usr/bin/env python3
"""Склад с 5-минутни бари на златото (XAUUSD, Dukascopy 1-мин свещи -> 5 мин), за бектестове
на интрадей стратегии. Пази се в репото: data/m5/ГГГГ-ММ.json.gz = {"ГГГГ-ММ-ДД": [[t, o, h, l, c], ...]}.

  python m5_cache.py chunk A B part.json.gz   # дни A..B назад от днес, само липсващите (GitHub Actions)
  python m5_cache.py merge part1 part2 ...     # слива в месечните файлове
  python m5_cache.py stats                     # покритие по месеци
"""
import glob
import gzip
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import gold_bot as gb

DIR = os.path.join(gb.DATA, "m5")


def _read(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def have_days():
    out = set()
    for p in glob.glob(os.path.join(DIR, "*.json.gz")):
        out |= {d for d, v in _read(p).items() if v is not None}
    return out


def load(start_t=0, end_t=None):
    """Всички 5-мин бари като [{"t","o","h","l","c"}] по време."""
    bars = []
    for p in sorted(glob.glob(os.path.join(DIR, "*.json.gz"))):
        for d, rows in sorted(_read(p).items()):
            for t, o, h, l, c in rows or []:
                if t >= start_t and (end_t is None or t < end_t):
                    bars.append({"t": t, "o": o, "h": h, "l": l, "c": c})
    bars.sort(key=lambda b: b["t"])
    return bars


def chunk(a, b, out):
    import sb_history as sh
    sh.DEADLINE[0] = time.time() + 40 * 60
    today = datetime.now(timezone.utc).date()
    have = have_days()
    ds = [today - timedelta(days=i) for i in range(a, b)]
    ds = [d for d in ds if d.weekday() != 5 and d.isoformat() not in have]   # събота: пазарът е затворен
    res = {}
    with ThreadPoolExecutor(3) as ex:
        for d, bars in zip(ds, ex.map(sh.day_5m, ds)):
            if bars is not None:
                res[d.isoformat()] = [[x["t"], round(x["o"], 3), round(x["h"], 3), round(x["l"], 3), round(x["c"], 3)] for x in bars]
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump(res, f, separators=(",", ":"))
    print(f"дни {a}..{b}: нужни {len(ds)}, свалени {len(res)}, неуспешни {len(ds) - len(res)}")


def merge(files):
    os.makedirs(DIR, exist_ok=True)
    new = {}
    for p in files:
        try:
            new.update(_read(p))
        except Exception as e:
            print("пропускам", p, e)
    by_month = {}
    for d, rows in new.items():
        by_month.setdefault(d[:7], {})[d] = rows
    for m, days in by_month.items():
        p = os.path.join(DIR, f"{m}.json.gz")
        cur = _read(p) if os.path.exists(p) else {}
        cur.update(days)
        with gzip.open(p, "wt", encoding="utf-8") as f:
            json.dump(dict(sorted(cur.items())), f, separators=(",", ":"))
    print(f"слети {len(new)} нови дни в {len(by_month)} месеца")
    stats()


def stats():
    tot = 0
    for p in sorted(glob.glob(os.path.join(DIR, "*.json.gz"))):
        m = os.path.basename(p)[:7]
        days = _read(p)
        y, mo = int(m[:4]), int(m[5:])
        first = date(y, mo, 1)
        nxt = date(y + (mo == 12), mo % 12 + 1, 1)
        want = sum(1 for i in range((nxt - first).days) if (first + timedelta(i)).weekday() != 5)
        n = sum(1 for v in days.values() if v)
        tot += n
        print(f"{m}: {n}/{want} дни")
    print("общо дни:", tot)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "chunk":
        chunk(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
    elif cmd == "merge":
        merge(sys.argv[2:])
    else:
        stats()
