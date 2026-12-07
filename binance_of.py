#!/usr/bin/env python3
"""
Истински order flow за златото: сделките на фючърса XAUUSDT в Binance (публичен архив data.binance.vision).
Всяка сделка е маркирана кой е ударил пазара: купувач (взима от ask) или продавач (продава в bid).
От тях се сглобяват 5-мин свещи с обем, delta и footprint (обем на купувачи и продавачи по цени).

  python binance_of.py month 2026-11 OUT_DIR    # месечен архив -> OUT_DIR/of_2026-11.json.gz
  python binance_of.py day 2026-12-06 OUT_DIR   # дневен архив

Свещ: {"t","o","h","l","c","v","d" (delta = купувачи - продавачи), "fp": [първо ниво, [[продавачи, купувачи], ...]]}
Нивата на footprint са през STEP долара.
"""
import csv
import gzip
import io
import json
import os
import sys
import time
import urllib.request
import zipfile

STEP = 0.5
BASE = "https://data.binance.vision/data/futures/um/{kind}/aggTrades/XAUUSDT/XAUUSDT-aggTrades-{key}.zip"


def bars_from_rows(rows):
    """rows: (време в ms, цена, количество, продавачът е агресор). Връща 5-мин свещи с footprint."""
    out, cur, fp = [], None, None
    for ms, p, q, sell in rows:
        t = ms // 1000
        k = t - t % 300
        if cur is None or cur["t"] != k:
            if cur is not None:
                out.append(close(cur, fp))
            cur = {"t": k, "o": p, "h": p, "l": p, "c": p, "v": 0.0, "d": 0.0}
            fp = {}
        if p > cur["h"]:
            cur["h"] = p
        if p < cur["l"]:
            cur["l"] = p
        cur["c"] = p
        cur["v"] += q
        b = int(p / STEP)
        x = fp.get(b)
        if x is None:
            x = fp[b] = [0.0, 0.0]
        if sell:
            cur["d"] -= q
            x[0] += q
        else:
            cur["d"] += q
            x[1] += q
    if cur is not None:
        out.append(close(cur, fp))
    return out


def close(cur, fp):
    lo, hi = min(fp), max(fp)
    cur["fp"] = [lo, [[round(fp.get(i, (0, 0))[0], 3), round(fp.get(i, (0, 0))[1], 3)] for i in range(lo, hi + 1)]]
    cur["v"], cur["d"] = round(cur["v"], 3), round(cur["d"], 3)
    return cur


def rows_from_zip(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    with z.open(z.namelist()[0]) as f:
        r = csv.reader(io.TextIOWrapper(f, encoding="ascii"))
        for row in r:
            if not row or not row[0][0].isdigit():
                continue
            # agg_trade_id, price, quantity, first_trade_id, last_trade_id, transact_time, is_buyer_maker
            yield int(row[5]), float(row[1]), float(row[2]), row[6] in ("true", "True")


def download(kind, key, tries=5):
    url = BASE.format(kind=kind, key=key)
    for a in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "gold-bot"}), timeout=120).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(3 * (a + 1))
        except Exception:
            time.sleep(3 * (a + 1))
    return None


def get(kind, key):
    raw = download(kind, key)
    if raw is None:
        return None
    return bars_from_rows(rows_from_zip(raw))


def save(bars, path):
    with gzip.open(path, "wt") as f:
        json.dump(bars, f, separators=(",", ":"))


def load(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


if __name__ == "__main__":
    kind, key, out = sys.argv[1], sys.argv[2], sys.argv[3]
    t0 = time.time()
    b = get("monthly" if kind == "month" else "daily", key)
    if b is None:
        print(key, "няма файл")
        sys.exit(1)
    os.makedirs(out, exist_ok=True)
    save(b, os.path.join(out, f"of_{key}.json.gz"))
    print(key, len(b), "свещи", round(time.time() - t0), "сек")
