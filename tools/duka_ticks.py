#!/usr/bin/env python3
"""Тикове (bid и ask) от Dukascopy за теста на сделки през секунди.
  python tools/duka_ticks.py SYMBOL SHARD NSHARDS  -> ticks_SYMBOL_SHARD.npz  (ms, bid, ask)
Дните са всеки пети делничен ден от 2026-06-01 до 2026-12-18, от 7:00 до 20:00 UTC."""
import calendar, lzma, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
URL = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
SCALE = {"XAUUSD": 1e3, "USATECHIDXUSD": 1e3, "EURUSD": 1e5}
sym, sh, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
END = time.time() + 20 * 60
a = calendar.timegm((2026, 6, 1, 0, 0, 0)); b = calendar.timegm((2026, 12, 19, 0, 0, 0))
days = [d for d in range(a, b, 86400) if time.gmtime(d).tm_wday < 5][::5]
hours = [d + h * 3600 for d in days for h in range(7, 20)][sh::n]
def get(t):
    g = time.gmtime(t)
    for k in range(8):
        if time.time() > END: return None
        try:
            raw = urllib.request.urlopen(urllib.request.Request(URL.format(s=sym, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday, h=g.tm_hour), headers=UA), timeout=25).read(); break
        except Exception as e:
            if "404" in str(e): return np.empty((0, 3))
            time.sleep(min(40, 3 * 1.7 ** k))
    else: return None
    if not raw: return np.empty((0, 3))
    r = np.frombuffer(lzma.decompress(raw), dtype=[("ms", ">i4"), ("ask", ">i4"), ("bid", ">i4"), ("av", ">f4"), ("bv", ">f4")])
    return np.c_[t * 1000.0 + r["ms"], r["bid"] / SCALE[sym], r["ask"] / SCALE[sym]]
with ThreadPoolExecutor(3) as ex: R = list(ex.map(get, hours))
ok = [x for x in R if x is not None and len(x)]
x = np.concatenate(ok) if ok else np.empty((0, 3)); x = x[np.argsort(x[:, 0], kind="stable")]
np.savez_compressed(f"ticks_{sym}_{sh}.npz", ms=x[:, 0].astype("int64"), bid=x[:, 1].astype("float64"), ask=x[:, 2].astype("float64"))
print(sym, sh, "hours", len(hours), "missing", sum(r is None for r in R), "ticks", len(x))
