#!/usr/bin/env python3
"""5-минутни свещи (bid) от Dukascopy за FVG / day trading теста на много пазари.
  python tools/duka_m5.py SYM YEAR -> data/m5fx/SYM/YEAR.csv.gz  (t,o,h,l,c,v; t = UTC секунди)
Сваля 1-минутните дневни файлове и ги събира на 5 минути."""
import calendar, gzip, lzma, os, struct, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
URL = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
SYMS = {  # наше име: (име в Dukascopy, делител на цената, знаци след запетаята)
    "EURUSD": ("EURUSD", 1e5, 5), "GBPUSD": ("GBPUSD", 1e5, 5), "USDJPY": ("USDJPY", 1e3, 3),
    "AUDUSD": ("AUDUSD", 1e5, 5), "USDCAD": ("USDCAD", 1e5, 5), "XAUUSD": ("XAUUSD", 1e3, 3),
    "NAS100": ("USATECHIDXUSD", 1e3, 2), "SPX500": ("USA500IDXUSD", 1e3, 2), "GER40": ("DEUIDXEUR", 1e3, 2),
}


def day(sym, d0):
    s, sc, _ = SYMS[sym]
    g = time.gmtime(d0)
    url = URL.format(s=s, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday)
    for k in range(5):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()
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
        t, o, c, lo, hi, v = struct.unpack(">5if", r[i * 24:i * 24 + 24])
        if v > 0:
            out.append((d0 + t, o / sc, hi / sc, lo / sc, c / sc, v))
    return out


def to_m5(m1):
    bars = {}
    for t, o, h, l, c, v in m1:
        k = t - t % 300
        b = bars.get(k)
        if b is None:
            bars[k] = [k, o, h, l, c, v]
        else:
            b[2] = max(b[2], h); b[3] = min(b[3], l); b[4] = c; b[5] += v
    return [bars[k] for k in sorted(bars)]


if __name__ == "__main__":
    sym, y = sys.argv[1], int(sys.argv[2])
    d0 = calendar.timegm((y, 1, 1, 0, 0, 0))
    d1 = min(calendar.timegm((y + 1, 1, 1, 0, 0, 0)), int(time.time()) // 86400 * 86400)
    days = [d for d in range(d0, d1, 86400) if time.gmtime(d).tm_wday != 5]   # без събота
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda d: day(sym, d), days))
    miss = sum(1 for r in res if r is None)
    m1 = [x for r in res if r for x in r]
    rows = to_m5(m1)
    nd = SYMS[sym][2]
    os.makedirs(f"data/m5fx/{sym}", exist_ok=True)
    with gzip.open(f"data/m5fx/{sym}/{y}.csv.gz", "wt") as f:
        f.write("t,o,h,l,c,v\n")
        for t, o, h, l, c, v in rows:
            f.write(f"{t},{o:.{nd}f},{h:.{nd}f},{l:.{nd}f},{c:.{nd}f},{v:.1f}\n")
    print(sym, y, "bars", len(rows), "days", len(days), "failed", miss,
          "first", rows[0][1:5] if rows else None, "last", rows[-1][1:5] if rows else None)
