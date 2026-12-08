#!/usr/bin/env python3
"""1-минутни свещи на EUR/USD (bid) от Dukascopy, по един файл на ден. За FVG, ICT и нивата около новините.
  python tools/duka_m1.py SHARD NSHARDS -> data/snipe/m1/EURUSD_SHARD.json.gz  ([t, o, h, l, c] в 1e-5)"""
import gzip, json, lzma, os, struct, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
URL = "https://datafeed.dukascopy.com/datafeed/EURUSD/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}


def day(d0):
    g = time.gmtime(d0)
    url = URL.format(y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday)
    for k in range(4):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25).read()
            break
        except Exception as e:
            if "404" in str(e):
                return []
            time.sleep(3 * (k + 1))
    else:
        return None
    if not raw:
        return []
    r = lzma.decompress(raw)
    out = []
    for i in range(len(r) // 24):
        s, o, c, lo, hi, v = struct.unpack(">5if", r[i * 24:i * 24 + 24])
        if v > 0:
            out.append([d0 + s, o, hi, lo, c])
    return out


if __name__ == "__main__":
    shard, n = int(sys.argv[1]), int(sys.argv[2])
    start = 1764547200                                   # 01.12.2025
    end = int(time.time()) // 86400 * 86400
    sub = "m1"
    if len(sys.argv) > 4:                                # предишна година: START END (YYYY-MM-DD), отделна папка
        import calendar
        start, end = (calendar.timegm(time.strptime(a, "%Y-%m-%d")) for a in sys.argv[3:5])
        sub = "m1_prev"
    days = [d for d in range(start, end, 86400) if time.gmtime(d).tm_wday != 5][shard::n]
    res, t0 = {}, time.time()
    with ThreadPoolExecutor(6) as ex:
        for k, (d, rows) in enumerate(zip(days, ex.map(day, days))):
            if rows:
                res[str(d)] = rows
            if k % 10 == 0:
                print(k, "/", len(days), round(time.time() - t0), "s", flush=True)
    os.makedirs(f"data/snipe/{sub}", exist_ok=True)
    with gzip.open(f"data/snipe/{sub}/EURUSD_{shard}.json.gz", "wt") as f:
        json.dump(res, f, separators=(",", ":"))
    print("shard", shard, "days", len(res), "of", len(days), "minutes", sum(len(v) for v in res.values()))
